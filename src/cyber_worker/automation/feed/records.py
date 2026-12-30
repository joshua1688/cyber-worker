"""从页面快照里认出一条条记录（data record extraction）。

浏览器常把一条评论的外框省掉，控件树几乎是平的，所以不靠「找重复的兄弟容器」，而是：
1. 整页的叶子（字、图、链接里的字、按钮）按阅读顺序排成一串，每片叶子算一个「样子」（种类、大小、像不像时间 / 数字）；
2. 挑一种反复出现的样子当每条的开头，在它出现的地方切开；
3. 一段段长得像（样子的集合相近）、又连成一片的那一截，就是列表；按「每条不同的字有多少 × 像不像 × 一条里有几样东西」打分，
   分最高的切法胜出。不认平台、不认关键词。
认出以后由 fields 分出名字、时间、正文，楼中楼按缩进挂到上面那条。"""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property

from cyber_worker.automation.feed import when
from cyber_worker.automation.feed.model import BUTTON, IMAGE, INPUT, LINK, TEXT, Node, Rect, Snapshot

HOLDERS = {LINK: "lnk", BUTTON: "btn", INPUT: "inp"}
SQUARE = (14, 130)  # 头像这种方形小图的边长范围（点）
AVATAR_MIN = 28  # 写着字的方形链接至少这么大才当头像
HUGE = 3000  # 比这还宽 / 高的框是藏起来的辅助文字（读屏用），不算
WIDE = 1000  # 记录宽度加分到这为止
OFFSCREEN = 0.1  # 屏幕外的字打分时的分量：要读的是眼前这一屏的列表
TOOLTIP = 2.5  # 字框高是宽的这么多倍：藏起来的提示
LEFT_SLACK = 40  # 比一条的开头再往左这么多点就出了这条
SIM = 0.45  # 相邻两段样子的相似度到这个才算同一个列表
SIM_BOX = 0.3  # 同一个容器里并排的几个框：页面自己分好的，相似度要求放低
LINE_MAX = 24  # 字的框比这高是折了行：按一行算大小
PREFIX = 3  # 开头这么多片依次一样最能说明是同一种记录
HEAD = 6  # 一条开头这么多片叶子用来比像不像
SHIFT_MAX = 6  # 切口最多挪这么多片叶子
MIN_RECORDS = 2
OWN_BOX_MIN = 3  # 开头所在的框至少这么多片叶子才当一条的外框（平铺的页面里一个链接不算）
TOKENS_MAX = 60  # 每一层最多试这么多种开头
STRIDES = (1, 2, 3)  # 一条里开头那种东西出现两三次（头像 + 挂件）：每隔几次切一刀
SEG_CHARS_MAX = 600  # 一条的字数打分封顶：一条特别长的不能独占
BIG_SEG = 3  # 一段的字数最多按一般一段的这么多倍算
WIDER = 1.6  # 两头那段比一般一段宽这么多倍：不是同一种
TIMELESS = 0.2  # 不带时间的列表（推荐、导航）打分时的分量：帖子、评论、聊天几乎都带时间
TEMPLATE_SHARE = 0.6  # 这么多条里都有的同一段字是模板（「回复」「有用」），不是内容
NUM = re.compile(r"^[+\-]?[\d,.]+\s*[万wWkK千亿+]?$|^[△▲▽▼↑↓]?\s*\d[\d,.]*$")


@dataclass
class Leaf:
    node: Node
    holder: Node | None  # 套着它的链接 / 按钮
    order: int  # 在整串里的位置
    kind: str  # txt / lnk / btn / inp / sq（方形小图）/ pic
    size: int  # 字的行高档 / 图的大小档
    shape: str  # time / num / short / long / img
    key: str = ""  # 规范化的字（比对用，算一次）
    seen: bool = True  # 在看得见的那块里

    @property
    def text(self) -> str:
        return self.node.text

    @property
    def rect(self) -> Rect:
        return self.node.rect or (0, 0, 0, 0)

    def tok(self, level: int, prev: Leaf | None = None) -> tuple:
        if level == 0:
            return (self.kind, self.shape)
        if level == 1:
            return (self.kind, self.size)
        if level == 2:
            return (self.kind, self.size, self.shape)
        return (self.kind, self.size, self.shape, prev.kind if prev else "")


@dataclass
class Segment:
    leaves: list[Leaf]
    sig: frozenset = frozenset()
    head_sig: frozenset = frozenset()

    @cached_property
    def box(self) -> Rect:
        rs = [lf.rect for lf in self.leaves if lf.rect[2] > 0 and not _tall(lf)]
        if not rs:
            return (0, 0, 0, 0)
        x0, y0 = min(r[0] for r in rs), min(r[1] for r in rs)
        x1, y1 = max(r[0] + r[2] for r in rs), max(r[1] + r[3] for r in rs)
        return (x0, y0, x1 - x0, y1 - y0)


@dataclass
class Run:
    segments: list[Segment]
    score: float
    template: set[str] = field(default_factory=set)
    head: tuple = ()
    why: dict = field(default_factory=dict)  # 分是怎么算出来的（调试用）


def _shape(text: str) -> str:
    t = text.strip()
    if when.parse(t) is not None:
        return "time"
    if NUM.match(t):
        return "num"
    return "short" if len(t) <= 16 else "long"


def leaves_of(snap: Snapshot) -> list[Leaf]:
    """叶子：有字的字 / 输入框、图片、没有字孩子的链接 / 按钮。阅读顺序 = 快照顺序（控件树先序）。"""
    kids = snap.children()
    by = {n.id: n for n in snap.nodes}
    out: list[Leaf] = []

    def holder_of(n: Node) -> Node | None:
        at, steps = n.parent, 0
        while at >= 0 and steps < 3:
            p = by[at]
            if p.kind in HOLDERS:
                return p
            at, steps = p.parent, steps + 1
        return None

    def has_content_kid(n: Node) -> bool:
        stack = list(kids.get(n.id, []))
        while stack:
            c = by[stack.pop()]
            if (c.kind == TEXT and c.text) or c.kind == IMAGE:
                return True
            stack.extend(kids.get(c.id, []))
        return False

    for n in snap.nodes:
        r = n.rect
        if r is None or r[2] <= 1 or r[3] <= 1 or r[2] > HUGE or r[3] > HUGE:
            continue
        if n.kind == TEXT and n.text.strip():
            if r[3] > TOOLTIP * r[2] and r[3] > 60:
                continue  # 又窄又高的字框：藏起来的提示（悬停才显示），不是页面上的字
            h = holder_of(n)
            kind = HOLDERS[h.kind] if h is not None else "txt"
            out.append(Leaf(n, h, 0, kind, round(min(r[3], LINE_MAX) / 6), _shape(n.text)))
        elif n.kind == IMAGE:
            sq = SQUARE[0] <= r[2] <= SQUARE[1] and 0.8 <= r[3] / r[2] <= 1.25
            out.append(Leaf(n, holder_of(n), 0, "sq" if sq else "pic", round(r[2] / 20), "img"))
        elif n.kind in (LINK, BUTTON) and n.text.strip() and not has_content_kid(n):
            # 写着名字的方形链接是头像（豆瓣、知乎把名字写在头像的说明里）；方形按钮是「回复」这类图标按钮
            sq = n.kind == LINK and AVATAR_MIN <= r[2] <= SQUARE[1] and 0.8 <= r[3] / r[2] <= 1.25
            kind = "sq" if sq else HOLDERS[n.kind]
            out.append(Leaf(n, n, 0, kind, round(min(r[3], LINE_MAX) / 6), "img" if sq else _shape(n.text)))
    pics = [lf.rect for lf in out if lf.kind == "pic"]
    for i, lf in enumerate(out):
        lf.order = i
        lf.key = norm(lf.text)
        if lf.shape == "time" and any(_inside(lf.rect, p) for p in pics):
            lf.shape = "num"  # 叠在图上的「03:28」是视频时长，不是发布时间
    return out


def _follows(a: Segment, b: Segment) -> bool:
    """b 的开头在 a 的开头下面一行以后、又在 a 第一屏的范围里（折叠起来的正文把 a 的框撑大了）。"""
    ha, hb = a.leaves[0].rect, b.leaves[0].rect
    return hb[1] > ha[1] + ha[3] and abs(hb[0] - ha[0]) < LEFT_SLACK


def _overlap(a: Rect, b: Rect) -> float:
    """两个框重叠的面积占小的那个的多少。"""
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    small = min(a[2] * a[3], b[2] * b[3])
    return w * h / small if small > 0 else 0.0


def _inside(r: Rect, box: Rect) -> bool:
    cx, cy = r[0] + r[2] / 2, r[1] + r[3] / 2
    return box[0] <= cx <= box[0] + box[2] and box[1] <= cy <= box[1] + box[3]


def _sig(leaves: list[Leaf]) -> frozenset:
    c = Counter(lf.tok(0) for lf in leaves)
    return frozenset(list(c) + [(*t, "+") for t, k in c.items() if k >= 2])


def _jaccard(a: frozenset, b: frozenset) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


def norm(t: str) -> str:
    return re.sub(r"\s+", "", t.casefold())


def _bounds(leaves: list[Leaf], starts: list[int], ups: list[list[int]] | None = None) -> list[tuple[int, int]]:
    """每段从自己的开头到下一段开头；套着开头的容器在那之前就完了（一条评论的框），切在框的末尾。"""
    gaps = [b - a for a, b in itertools.pairwise(starts)]
    tail = sorted(gaps)[len(gaps) // 2] if gaps else 8
    out = []
    for a, b in zip(starts, [*starts[1:], min(len(leaves), starts[-1] + tail)]):
        if ups is not None:
            ends = [hi for hi in ups[a] if hi < b - 1]
            if ends and max(ends) - a + 1 >= max(OWN_BOX_MIN, tail / 2):
                b = max(ends) + 1
        out.append((a, b))
    return out


def _tall(lf: Leaf) -> bool:
    """又窄又高的框（按钮、提示的框比看得见的样子高出几倍）：算位置时不要它。"""
    r = lf.rect
    return lf.kind != "pic" and r[3] > 60 and r[3] > TOOLTIP * r[2]


def _until_left(part: list[Leaf]) -> list[Leaf]:
    """最后一条没有下一条开头当边界：跑到这条左边去、或往上跳了的地方就是列表外面了。"""
    if not part:
        return part
    left = part[0].rect[0] - LEFT_SLACK
    for i in range(1, len(part)):
        a, b = part[i - 1].rect, part[i].rect
        if b[0] < left or (b[1] + b[3] < a[1] - LEFT_SLACK and not _tall(part[i - 1])):
            return part[:i]
    return part


def _segments(leaves: list[Leaf], bounds: list[tuple[int, int]]) -> list[Segment]:
    """按 bounds 切开；只有一片没字的段并进前一段（「回复」按钮落在下一条开头前面）。"""
    segs: list[Segment] = []
    for k, (a, b) in enumerate(bounds):
        part = leaves[a:b]
        if k == len(bounds) - 1:
            part = _until_left(part)
        if not part:
            continue
        if segs and (len(part) < 2 and not any(lf.shape in ("long",) for lf in part)):
            segs[-1].leaves.extend(part)
            continue
        segs.append(Segment(list(part)))
    for s in segs:
        s.sig = _sig(s.leaves)
        s.head_sig = _sig(s.leaves[:HEAD])
    return segs


def _similar(a: Segment, b: Segment) -> float:
    """一条的开头（头像、名字、时间）各条几乎一样，后面的正文长短、带不带图各不相同：开头占大头。"""
    pa, pb = [lf.tok(0) for lf in a.leaves[:PREFIX]], [lf.tok(0) for lf in b.leaves[:PREFIX]]
    prefix = sum(1 for x, y in zip(pa, pb) if x == y) / PREFIX
    return 0.4 * prefix + 0.35 * _jaccard(a.head_sig, b.head_sig) + 0.25 * _jaccard(a.sig, b.sig)


def _boundary(prev: Leaf, start: Leaf) -> float:
    """在 prev 和 start 之间切开好不好：同一行中间切最差；往上跳（换了一列 / 一张卡片）最好；否则空得越开越好。"""
    a, b = prev.rect, start.rect
    line = max(8.0, min(a[3], b[3]))
    overlap = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if overlap > 0.4 * min(a[3], b[3]) and abs(a[1] - b[1]) < line:  # 顶边齐：同一行
        return -2.0
    if b[1] + b[3] <= a[1]:  # 往上跳
        return 1.5 if abs(b[0] - a[0]) > 40 else -1.0
    if a[1] + a[3] > b[1]:  # 前一片是个高框盖到这一行（藏起来的提示字）：说不清
        return 0.0
    return min(2.0, (b[1] - a[1] - a[3]) / line)


def align(leaves: list[Leaf], starts: list[int]) -> list[int]:
    """同一个周期从哪片叶子切都一样像：挑切口落在两条之间（不在一行中间、空得最开）的那种错位。"""
    if len(starts) < 2:
        return starts
    gaps = sorted(b - a for a, b in itertools.pairwise(starts))
    span = gaps[len(gaps) // 2]
    best, best_d = None, 0
    for d in range(-span + 1, span):
        moved = [i + d for i in starts if 0 < i + d < len(leaves)]
        if len(moved) < 2:
            continue
        sc = sum(_boundary(leaves[i - 1], leaves[i]) for i in moved) / len(moved)
        sc -= 0.05 * abs(d)
        if best is None or sc > best:
            best, best_d = sc, d
    return [i + best_d for i in starts if 0 <= i + best_d < len(leaves)]


def _template(segs: list[Segment]) -> set[str]:
    if len(segs) < 3:
        return set()
    c: Counter = Counter()
    for s in segs:
        c.update({lf.key for lf in s.leaves if lf.key})
    return {t for t, k in c.items() if k >= TEMPLATE_SHARE * len(segs) and t}


def _varying(s: Segment, template: set[str], view: Rect | None = None) -> float:
    """这一段里每条不同的字有多少；给了 view 就按看得见的算（看不见的只算一点）。"""
    total = 0.0
    for lf in s.leaves:
        if lf.key and lf.shape != "num" and lf.key not in template:
            total += len(lf.text) * (1.0 if lf.seen else OFFSCREEN)
    return min(SEG_CHARS_MAX, total)


def _trim(part: list[Segment]) -> list[Segment]:
    """列表两头和一般一段大小差太多的（导航、把一整块吞进来的那段）修掉。"""
    if len(part) < 3:
        return part
    sizes = sorted(len(s.leaves) for s in part)
    typical = sizes[len(sizes) // 2]
    widths = sorted(s.box[2] for s in part)
    wide = widths[len(widths) // 2]

    def odd(s: Segment) -> bool:
        return (len(s.leaves) > typical * BIG_SEG + 2 or len(s.leaves) * BIG_SEG + 2 < typical
                or (s.box[2] > wide * WIDER and len(s.leaves) > typical * 1.5))

    a, b = 0, len(part)
    while a < b and odd(part[a]):
        a += 1
    while b > a and odd(part[b - 1]):
        b -= 1
    return part[a:b]


def _runs(segs: list[Segment], head: tuple, wraps: frozenset[tuple[int, int]] | set[tuple[int, int]] = frozenset(),
          view: Rect | None = None, sim_min: float = SIM) -> list[Run]:
    out: list[Run] = []
    i = 0
    while i < len(segs):
        j = i + 1
        sims: list[float] = []
        while j < len(segs):
            sim = _similar(segs[j - 1], segs[j])
            if sim >= sim_min:
                sims.append(sim)
                j += 1
                continue
            # 中间夹了一条不一样的（广告、置顶）：后面那条又对得上就接着算
            if j + 1 < len(segs) and (sim2 := _similar(segs[j - 1], segs[j + 1])) >= sim_min:
                sims.append(sim2)
                j += 2
                continue
            break
        part = _trim(segs[i:j])
        if len(part) >= MIN_RECORDS:
            tpl = _template(part)
            each = [_varying(s, tpl) for s in part]
            # 一般一条什么样按看得见的几条算：只读了眼前一屏时，屏外那些段几乎是空的，会把「一般」拉得很小
            shown = [k for k, s in enumerate(part) if any(lf.seen for lf in s.leaves)]
            import os
            base = shown if len(shown) >= MIN_RECORDS and os.environ.get('VM', 'typ') != 'off' else list(range(len(part)))
            typical = sorted(each[k] for k in base)[len(base) // 2]
            # 各条长短差不多：一段特别大（把一整块吞进来了）只按一般一段的几倍算
            chars = round(sum(min(c, max(typical, 20) * BIG_SEG) for c in each))
            kinds = sum(min(3, len({lf.kind for lf in s.leaves})) / 3 for s in part) / len(part)
            times = [sum(1 for lf in s.leaves if lf.shape == "time") for s in part]
            timed = sum(1 for t in times if t) / len(part)
            # 一条只有一个发布时间：一段里有两个以上，是把几条并成了一段
            pure = sum(1 for t in times if t <= 1) / len(part) if timed >= 0.5 else 1.0
            width = min(WIDE, sum(s.box[2] for s in part) / len(part))
            # 同一个列表里各条在页面上不重叠：框叠在一起的切法是把整页切成了几大块
            apart = 1.0 - sum(1 for a, b in itertools.pairwise(part) if _overlap(a.box, b.box) > 0.3
                              and not _follows(a, b)) / max(1, len(part) - 1)
            edge = sum(_boundary(leaves_prev, s.leaves[0]) for leaves_prev, s in
                       ((p.leaves[-1], q) for p, q in itertools.pairwise(part))) / max(1, len(part) - 1)
            clean = 0.5 + 0.25 * max(-2.0, min(2.0, edge))
            # 每一段正好是树里一个完整的分枝（一条一个外框）：页面自己就是这么分的
            wrapped = sum(1 for s in part if (s.leaves[0].order, s.leaves[-1].order) in wraps) / len(part)
            sim = sum(sims) / len(sims)
            bare = ((1 + 0.5 * wrapped) * apart ** 2 * len(part) ** 0.5 * clean * chars * sim * kinds
                    * (TIMELESS + timed ** 2) * math.sqrt(max(width, 1) / 800))
            score = bare * pure
            why = {"bare": bare, "chars": chars, "sim": round(sim, 2), "kinds": round(kinds, 2), "timed": round(timed, 2),
                   "pure": round(pure, 2), "width": round(width), "apart": round(apart, 2), "clean": round(clean, 2),
                   "wrapped": round(wrapped, 2), "n": len(part)}
            out.append(Run(part, score, tpl, head, why))
        i = j
    return out


def _visible(run: Run, view: Rect | None) -> float:
    if view is None:
        return 1.0
    inside = sum(1 for s in run.segments for lf in s.leaves[:1]
                 if view[1] - 4 <= lf.rect[1] <= view[1] + view[3] and view[0] - 4 <= lf.rect[0] <= view[0] + view[2])
    return 0.15 + 0.85 * inside / len(run.segments)


@dataclass
class Page:
    leaves: list[Leaf]
    wraps: set[tuple[int, int]]  # 每个容器底下的叶子从第几片到第几片
    groups: list[list[tuple[int, int]]]  # 有两个以上孩子的容器：各孩子的叶子范围（一条一个外框的候选）
    view: Rect | None = None
    ups: list[list[int]] | None = None


def page_of(snap: Snapshot) -> Page:
    leaves = leaves_of(snap)
    if snap.view is not None:
        for lf in leaves:
            lf.seen = _inside(lf.rect, snap.view)
    at = {lf.node.id: lf.order for lf in leaves}
    kids = snap.children()
    span: dict[int, tuple[int, int]] = {}
    for n in reversed(snap.nodes):  # 先序的倒序：孩子先算完
        lo = hi = at.get(n.id)
        for k in kids.get(n.id, []):
            if k in span:
                a, b = span[k]
                lo = a if lo is None else min(lo, a)
                hi = b if hi is None else max(hi, b)
        if lo is not None and hi is not None:
            span[n.id] = (lo, hi)
    wraps = set(span.values())
    by = {n.id: n for n in snap.nodes}
    ups: list[list[int]] = []  # 每片叶子外面各层容器到第几片叶子为止
    for lf in leaves:
        his, at_id = [], lf.node.parent
        while at_id >= 0:
            if at_id in span:
                his.append(span[at_id][1])
            at_id = by[at_id].parent
        ups.append(his)
    groups = []
    for n in snap.nodes:
        parts = [span[k] for k in kids.get(n.id, []) if k in span]
        if len(parts) >= MIN_RECORDS and len(parts) <= len(leaves) / 2:
            groups.append([(a, b + 1) for a, b in parts])
    return Page(leaves, wraps, groups, snap.view, ups)


def find_runs(page: Page) -> list[Run]:
    """所有切法里各自连成一片的列表，分高的在前。"""
    leaves = page.leaves
    runs: list[Run] = []
    tried: set[tuple] = set()

    def attempt(bounds: list[tuple[int, int]], head: tuple, sim_min: float = SIM) -> None:
        key = tuple(bounds)
        if key in tried:
            return
        tried.add(key)
        runs.extend(_runs(_segments(leaves, bounds), head, page.wraps, page.view, sim_min))

    for g in page.groups:  # 一条一个外框：页面自己分好的，长相可以差得多一点
        attempt(g, ("box",), SIM_BOX)
    for level in (0, 1, 2, 3):
        toks = [lf.tok(level, leaves[i - 1] if i else None) for i, lf in enumerate(leaves)]
        count = Counter(toks)
        for tok, k in count.most_common(TOKENS_MAX):
            if k < MIN_RECORDS or k > len(leaves) / 2:
                continue
            every = [i for i, t in enumerate(toks) if t == tok]
            for step in STRIDES:  # 一条里开头那种东西出现两三次（头像 + 挂件）：每隔几次切一刀
                for phase in range(step):
                    starts = every[phase::step]
                    if len(starts) < MIN_RECORDS:
                        continue
                    head = (level,) + tok + ((step, phase) if step > 1 else ())
                    attempt(_bounds(leaves, starts), head)
                    attempt(_bounds(leaves, starts, page.ups), (*head, "own"))
                    moved = align(leaves, starts)
                    if moved != starts:
                        attempt(_bounds(leaves, moved), (*head, "moved"))
                        attempt(_bounds(leaves, moved, page.ups), (*head, "moved", "own"))
    runs.sort(key=lambda r: -r.score)
    return runs


def best_run(page: Page) -> Run | None:
    runs = find_runs(page)
    return runs[0] if runs else None


NEST_SHARE = 0.2  # 套在里面 / 外面的那一层至少要有主列表这么多分
NEST_COVER = 0.9  # 里层几条合起来盖住外层一条的这么多以上：是同一条，不是套着的


@dataclass
class Nest:
    """主列表 + 套在各条里面的一层（帖子底下的评论）；inner 为 None 就是只有一层。"""
    outer: Run
    inner: Run | None = None


def _span(s: Segment) -> tuple[int, int]:
    return s.leaves[0].order, s.leaves[-1].order


def _inside_of(inner: Run, outer: Run) -> bool:
    spans = [_span(s) for s in outer.segments]
    hit: dict[int, int] = {}
    for s in inner.segments:
        a, b = _span(s)
        k = next((i for i, (lo, hi) in enumerate(spans) if lo <= a and b <= hi), None)
        if k is None:
            return False
        hit[k] = hit.get(k, 0) + len(s.leaves)
    return all(n < NEST_COVER * len(outer.segments[k].leaves) for k, n in hit.items())


def _hosts(outer: Run, inner: Run) -> bool:
    """外层装着里层的那几条，去掉里层以后自己也带时间（是帖子，不是一大块页面）。"""
    covered = {lf.order for s in inner.segments for lf in s.leaves}
    hosting = [s for s in outer.segments if any(lf.order in covered for lf in s.leaves)]
    timed = sum(1 for s in hosting if any(lf.shape == "time" and lf.order not in covered for lf in s.leaves))
    return bool(hosting) and timed >= 0.5 * len(hosting)


def _own_purity(outer: Run, inner: Run) -> float:
    """外层去掉里层以后，每条只剩一个自己的时间：一条一个帖子，没把两个帖子并成一条。"""
    covered = {lf.order for s in inner.segments for lf in s.leaves}
    own = [sum(1 for lf in s.leaves if lf.shape == "time" and lf.order not in covered) for s in outer.segments]
    return sum(1 for t in own if t <= 1) / len(own)


def nest(runs: list[Run]) -> Nest | None:
    """最好的列表，再看它里面（或外面）有没有带时间的另一层。"""
    if not runs:
        return None
    top = runs[0]
    floor = NEST_SHARE * top.score
    for r in runs[1:]:
        if r.score >= floor and r.why.get("timed", 0) >= 0.5 and top.why.get("timed", 0) >= 0.4 \
                and _inside_of(r, top) and _hosts(top, r):
            return Nest(top, r)
    # 外层一条里本来就有好几个时间（帖子 + 底下的评论），按「一条一个时间」打的分要去掉这一项再比
    outers = [r for r in runs[1:] if r.why.get("bare", 0) >= floor and r.why.get("timed", 0) >= 0.4
              and _inside_of(top, r) and _hosts(r, top)]
    if top.why.get("timed", 0) >= 0.5 and outers:
        return Nest(max(outers, key=lambda r: r.why["bare"] * _own_purity(r, top) ** 2), top)
    return Nest(top)


def pick(page: Page) -> Nest | None:
    return nest(find_runs(page))
