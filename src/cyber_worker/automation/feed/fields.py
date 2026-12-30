"""一条记录里分出名字、头像、时间、正文、回复谁；楼中楼按缩进挂到上面那条（wrapper induction 的槽位对齐）。

名字：头像的说明字对得上的那段；否则在所有条里投票选一个「槽」（同一种样子的第几个），
这个槽在多数条里都是短的、每条不同的、不是时间也不是数字的字，链接优先。"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from dataclasses import replace

from cyber_worker.automation.feed import when
from cyber_worker.automation.feed.model import Record
from cyber_worker.automation.feed.records import Leaf, Nest, Run, Segment, norm

WHO_MAX = 40
SAME_TEXT = 60  # 比这么多个字（开头），一样就可能是同一条
SAME_PLACE = 0.6  # 两条的框重叠小的那个的这么多：在同一个地方
INDENT = 12  # 比上一层往里缩这么多点才算楼中楼
AVATAR_WORDS = re.compile(r"('s)?\s*(user\s*)?(avatar|profile( picture| image)?)$|的?(头像|个人资料|个人主页|主页)$|^@", re.I)
REPLY = re.compile(r"^\s*回复\s*@?\s*([^\s:：]+?)\s*[:：]|^\s*@(\S+?)[\s:：]")
META = re.compile(r"^(来自|发布于|编辑于|IP ?属地|已编辑|edited|via )|^(来自|发布于)\s", re.I)  # 来源、编辑过：不是正文
SEP = re.compile(r"^[|·•–—\-:：,，/]+$")


def _clean_label(text: str) -> str:
    t = AVATAR_WORDS.sub("", (text or "").strip())
    t = re.sub(r"^@", "", t).strip(" ：:")
    return t


def _slot_keys(seg: Segment) -> dict[int, tuple]:
    seen: Counter = Counter()
    out = {}
    for lf in seg.leaves:
        t = lf.tok(2)
        out[lf.order] = (*t, seen[t])
        seen[t] += 1
    return out


def _name_like(lf: Leaf, template: set[str]) -> bool:
    t = lf.text.strip()
    return (0 < len(t) <= WHO_MAX and lf.shape in ("short", "long") and norm(t) not in template
            and not SEP.match(t) and lf.kind in ("lnk", "txt", "btn"))


def _avatar(seg: Segment) -> Leaf | None:
    return next((lf for lf in seg.leaves[:4] if lf.kind == "sq"), None)


def _who_by_avatar(seg: Segment) -> Leaf | None:
    av = _avatar(seg)
    if av is None:
        return None
    label = _clean_label(av.text or (av.holder.text if av.holder is not None else ""))
    if not label:
        return None
    n = norm(label)
    for lf in seg.leaves:
        if lf is not av and lf.text and lf.kind != "sq" and (norm(lf.text) == n or (len(n) >= 3 and n in norm(lf.text))):
            return lf
    return av  # 名字只写在头像的说明里（豆瓣、知乎）


PROFILE = re.compile(r"('s)?\s*(user\s*)?(avatar|profile( picture| image)?)$|的?(头像|个人资料|个人主页|主页)$", re.I)


def _who_by_label(seg: Segment) -> Leaf | None:
    """没有方形头像，但有写着「某某的个人资料 / 某某's avatar」的链接：第一个就是发的人。"""
    return next((lf for lf in seg.leaves if lf.kind in ("lnk", "btn", "sq") and PROFILE.search(lf.text.strip())
                 and _clean_label(lf.text)), None)


BYLINE = re.compile(r"(^|\s)(by|via)$|^(作者|发布者|楼主|来自)[:：]?$", re.I)


def _who_by_byline(seg: Segment) -> Leaf | None:
    """「by / via / 作者」后面紧跟的那个链接（署名行）。"""
    for a, b in zip(seg.leaves, seg.leaves[1:]):
        if BYLINE.search(a.text.strip()) and b.kind in ("lnk", "txt") and 0 < len(b.text.strip()) <= WHO_MAX:
            return b
    return None


COUNT = re.compile(r"^\d[\d,.]*\s*[万千亿kKwW+]?\s*\S{0,12}$")  # 「12 comments」「3 个回答」：数量，不是名字
LINKS_SHARE = 0.7  # 找到的名字这么多是链接：这个网站名字都是链接，不是链接的（「视频」「文章」）不算名字
AFTER = 3  # 时间后面也看这么多片（用户卡片：「回答于 …」底下才是名字）
AFTER_COST = 12  # 在时间后面的多算这么远：一样近时要前面的
BACK = 4  # 从时间往前最多看这么多片找名字
ANCHOR_SHARE = 0.4  # 这么多条都在时间前面找得到像名字的，才按时间找名字


EDITED = re.compile(r"^(edited|modified|updated|last edited|编辑于|修改于|最后编辑)", re.I)


def _time_at(seg: Segment) -> int | None:
    """这条发出来的时间：有「编辑于」和发帖时间两个时，要发帖的那个。"""
    times = [i for i, lf in enumerate(seg.leaves) if lf.shape == "time"]
    first = next((i for i in times if not EDITED.match(seg.leaves[i].text.strip())), None)
    return first if first is not None else (times[0] if times else None)


def _gap(a, b) -> float:
    """两个框边到边的距离（重叠为 0）。"""
    dx = max(0.0, max(a[0], b[0]) - min(a[0] + a[2], b[0] + b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[1] + a[3], b[1] + b[3]))
    return dx + dy


def _before_time(seg: Segment, template: set[str], links_only: bool = False) -> Leaf | None:
    """贴着时间的那个像名字的（「某某 · 3 小时前」，或时间底下的用户卡片）：时间前后各 BACK 片里，
    跳过数量、图、带一串数字的（「声望 11913」）；有链接先要链接，再按离时间多近（页面上的距离）。"""
    t = _time_at(seg)
    if t is None:
        return None
    here = seg.leaves[t].rect
    near = []
    for k in range(max(0, t - BACK), min(len(seg.leaves), t + AFTER + 1)):
        lf = seg.leaves[k]
        text = lf.text.strip()
        if k == t or lf.kind in ("sq", "pic") or COUNT.match(text) or sum(c.isdigit() for c in text) >= 3:
            continue
        if _name_like(lf, template) and len(text) <= WHO_MAX // 2:
            near.append((_gap(lf.rect, here) + (AFTER_COST if k > t else 0), lf))
    near.sort(key=lambda x: x[0])
    links = [lf for _, lf in near if lf.kind == "lnk"]
    return links[0] if links else (None if links_only or not near else near[0][1])


def _anchored(run: Run) -> tuple[bool, bool]:
    """(名字是不是跟着时间走, 是不是都写成链接)。"""
    found = [lf for seg in run.segments if (lf := _before_time(seg, run.template)) is not None]
    names = [lf.text for lf in found]
    ok = len(names) >= ANCHOR_SHARE * len(run.segments) and len(set(names)) >= 0.5 * max(1, len(names))
    return ok, sum(1 for lf in found if lf.kind == "lnk") >= LINKS_SHARE * max(1, len(found))


def _who_slot(run: Run) -> tuple | None:
    votes: dict[tuple, float] = {}
    for seg in run.segments:
        keys = _slot_keys(seg)
        for rank, lf in enumerate(seg.leaves[:8]):
            if not _name_like(lf, run.template):
                continue
            w = 1.0 + (1.0 if lf.kind == "lnk" else 0) + (0.5 if len(lf.text) <= 20 else 0) - 0.1 * rank
            votes[keys[lf.order]] = votes.get(keys[lf.order], 0.0) + w
    if not votes:
        return None
    # 每条都不一样的才是名字
    best = None
    for key, v in sorted(votes.items(), key=lambda kv: -kv[1])[:6]:
        vals = [lf.text for seg in run.segments for lf in seg.leaves if _slot_keys(seg).get(lf.order) == key]
        distinct = len(set(vals)) / max(1, len(vals))
        score = v * (0.3 + distinct)
        if best is None or score > best[0]:
            best = (score, key)
    return best[1] if best else None


def from_nest(n: Nest) -> list[Record]:
    """两层的：外层一条去掉里层盖住的部分当帖子，里层各条挂在它下面，按页面顺序排。"""
    return _unique(_merged(n))


def _unique(recs: list[Record]) -> list[Record]:
    """字和位置都一样的是同一条（有的页面控件树里同一块出现两遍）：留第一条，楼中楼的上级跟着改号。"""
    keep: list[int] = []
    first: dict[tuple, list[int]] = {}
    new_at: dict[int, int] = {}
    for i, r in enumerate(recs):
        key = (r.who, r.text[:SAME_TEXT])
        twin = next((j for j in first.get(key, []) if _same_place(recs[j].box, r.box)), None)
        if twin is not None:
            new_at[i] = new_at[twin]
            continue
        first.setdefault(key, []).append(i)
        new_at[i] = len(keep)
        keep.append(i)
    out = [recs[i] for i in keep]
    for r in out:
        if r.parent is not None:
            r.parent = new_at.get(r.parent)
    return out


def _same_place(a, b) -> bool:
    if a is None or b is None:
        return a is b
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    small = min(a[2] * a[3], b[2] * b[3])
    return w > 0 and h > 0 and small > 0 and w * h >= SAME_PLACE * small


def _merged(n: Nest) -> list[Record]:
    if n.inner is None:
        return to_records(n.outer)
    covered = {lf.order for s in n.inner.segments for lf in s.leaves}
    outer_segs = []
    for s in n.outer.segments:
        rest = [lf for lf in s.leaves if lf.order not in covered]
        if rest:
            outer_segs.append(Segment(rest, s.sig, s.head_sig))
    outer = to_records(Run(outer_segs, n.outer.score, n.outer.template, n.outer.head, n.outer.why))
    inner = to_records(n.inner)
    spans = [(s.leaves[0].order, s.leaves[-1].order) for s in n.outer.segments]
    firsts = [s.leaves[0].order for s in outer_segs]
    items = [(firsts[i], 0, i, r) for i, r in enumerate(outer)]
    items += [(s.leaves[0].order, 1, i, r) for i, (s, r) in enumerate(zip(n.inner.segments, inner))]
    items.sort(key=lambda t: (t[0], t[1]))
    where = {(side, i): k for k, (_, side, i, _) in enumerate(items)}
    out = [r for *_, r in items]
    for _k, (first, side, _i, r) in enumerate(items):
        if side == 0:
            r.parent = where[(0, r.parent)] if r.parent is not None else None
            continue
        if r.parent is not None:
            r.parent = where[(1, r.parent)]
            continue
        home = next((j for j, (lo, hi) in enumerate(spans) if lo <= first <= hi), None)
        own = next((j for j, f in enumerate(firsts) if home is not None and spans[home][0] <= f <= spans[home][1]), None)
        r.parent = where[(0, own)] if own is not None else None
    return out



def _after_input(seg):
    """时间前面有输入框的：输入框和它前面的是别的东西（看不见的上一条被裁掉以后，贴着的固定评论栏），从它后面算起。
    时间后面的输入框（这条下面打开的回复框）不动。"""
    at = _time_at(seg)
    cut = max((i for i, lf in enumerate(seg.leaves) if lf.kind == "inp" and (at is None or i < at)), default=None)
    if cut is None or cut + 1 >= len(seg.leaves) or at is None:
        return seg
    return replace(seg, leaves=seg.leaves[cut + 1:])


def to_records(run: Run) -> list[Record]:
    slot = _who_slot(run)
    anchored, links_only = _anchored(run)
    out: list[Record] = []
    for seg in run.segments:
        seg = _after_input(seg)
        av = _avatar(seg)
        who_leaf = _who_by_avatar(seg) or _who_by_label(seg) or _who_by_byline(seg)
        if who_leaf is None and anchored:  # 名字跟着时间走：这条时间前面没有就是没写名字，不再按位置猜
            who_leaf = _before_time(seg, run.template, links_only)
        elif who_leaf is None and slot is not None:
            keys = _slot_keys(seg)
            who_leaf = next((lf for lf in seg.leaves if keys[lf.order] == slot), None)
        who = _clean_label(who_leaf.text if who_leaf.kind != "sq" else
                           (who_leaf.text or (who_leaf.holder.text if who_leaf.holder else ""))) if who_leaf else ""
        at = _time_at(seg)
        time_leaf = seg.leaves[at] if at is not None else None
        if time_leaf is None:  # 「发布于 2024-01-02」这类写在链接上的
            time_leaf = next((lf for lf in seg.leaves if lf.holder is not None and when.parse(lf.holder.text)), None)
        body = []
        for lf in seg.leaves:
            if lf is who_leaf or lf is time_leaf or lf is av or lf.kind in ("sq", "pic", "btn", "inp"):
                continue
            t = lf.text.strip()
            if not t or lf.shape == "num" or norm(t) in run.template or SEP.match(t) or META.match(t):
                continue
            body.append(t)
        text = " ".join(body)
        rec = Record(who=who, text=text, time=time_leaf.text if time_leaf else "",
                     at=when.iso(when.parse(time_leaf.text)) if time_leaf else "",
                     avatar=av.rect if av else None, box=seg.box,
                     media=[lf.rect for lf in seg.leaves if lf.kind == "pic"],
                     nodes=[lf.node.id for lf in seg.leaves])
        if m := REPLY.match(text):
            rec.reply_to = m.group(1) or m.group(2) or ""
        out.append(rec)
    _thread(out, run)
    return out


def _thread(recs: list[Record], run: Run) -> None:
    """楼中楼：往里缩进、又在上面那条正下方的，挂到最近一条比它靠左的下面。并排的卡片（网格）不算。"""
    heads = [seg.leaves[0].rect[0] for seg in run.segments]
    boxes = [r.box or (0, 0, 0, 0) for r in recs]
    stacked = sum(1 for a, b in itertools.pairwise(boxes) if b[1] >= a[1] + a[3] * 0.5) >= 0.8 * max(1, len(boxes) - 1)
    if not stacked:
        return
    base = min(heads)
    for i in range(len(recs)):
        if heads[i] < base + INDENT:
            continue
        for j in range(i - 1, -1, -1):
            if heads[j] <= heads[i] - INDENT:
                recs[i].parent = j
                break
