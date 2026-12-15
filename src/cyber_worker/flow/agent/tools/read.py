"""读：读全部、按范围读、截长图拼接、按意思摘、格子地图和走路、剪贴板"""

from __future__ import annotations

import itertools
import queue
import re
import threading
import time
from contextlib import suppress
from pathlib import Path

import numpy as np

from cyber_worker.engine import planner
from cyber_worker.flow import kit
from cyber_worker.flow import walk as walking
from cyber_worker.flow.agent.base import (
    Driver,
    LiveError,
    Recorded,
    Rect,
)
from cyber_worker.flow.agent.common import (
    ATTACH_HINT,
    FIND_INLINE,
    FIND_SHOW,
    left,
)
from cyber_worker.flow.agent.registry import Turn, tool
from cyber_worker.flow.agent.state import (
    Run,
    Step,
)
from cyber_worker.flow.agent.tools.feed_pics import feed_items, pics_note, save_pics, with_pics
from cyber_worker.flow.agent.tools.places import program_of, view_of
from cyber_worker.flow.vision.longshot import Long

_FOLD = re.compile(r"展开|点击查看|查看更多|更多回复|条回复|加载更多|下一页")


_NOT_FOLD = re.compile(r"收起|上一页")


READ_ALL_MAX = 120  # 读全部最多做多少下（点开 + 滚动）


_LOADING = re.compile(r"正在加载|加载中|loading", re.I)  # 内容还在出来（往上翻聊天记录、无限滚动）：等它，不算到头


_CHROME_LINE = re.compile(r"^(上滑|下拉|向上滑动|点击)?加载更(多|早)|^没有更(多|早)|^正在加载|^加载中")  # 加载提示：不算内容


LOAD_WAIT = 4.0  # 秒：滚到头以后等「加载更多」最多等这么久


_DAY_WORD = {"前天": -2, "昨天": -1, "今天": 0}


_DATE = re.compile(r"(?:(\d{4})[年/.-])?(\d{1,2})[月/.-](\d{1,2})日?")


_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)")


LONG_MAX = 40  # 截长图最多滚多少屏：再长的先交出读到的，告诉模型没读完


SAME_SCREEN = 1.0  # 前后两屏的平均像素差不到这么多：画面没动（翻到头了）


SHARE = 0.8  # 截长图每下滚看得见的这么多：留两成重叠好拼
FIRST_SHARE = 0.6  # 第一下还不知道顶上、底下有多少不动的栏：滚少一点，保证接得上


def next_distance(dist: float, shift: int | None, body: int, height: float) -> float:
    """下一下滚多远（点）：这一下滚了 dist 点，拼图量出内容走了 shift 像素，滚动的那块高 body 像素。
    让下一下走 SHARE 个 body；没接上（滚过头了）就少滚一些；一直在 [一成, 整块] 之间。"""
    low, high = height * 0.1, height
    if shift is None:
        return max(low, dist * 0.6)
    if shift <= 0 or body <= 0:
        return dist
    return max(low, min(high, dist * SHARE * body / shift))


LONG_STILL = 1.5  # 滚完最多等这么久让画面停下来（图片、评论还在加载）


EDGE_CHARS = 160  # 读完告诉模型最上面、最下面各是什么，各给这么多字


BLIND_CHARS = 30  # 控件里读到的字不到这么多，就是读不到控件的程序（微信这类）：改成截长图认字


WAIT_POLL = 0.3


END_MARK = "到头了"  # 滚不动时告诉模型的话；planner 认这个字


COUNT_NOTE = "一共读到 {n} 段（同一条的字算一段，标题、按钮也算）"


KEY_GAP = 0.05  # 连按时两下之间：给程序一点时间处理，不等画面


SETTLE_POLL = 0.1


READ_TICK = 0.4  # 画面在划时多久看一次划到哪了（卡片上的「已读」）


ETA_FROM = 0.05  # 做完这么多以后才估「还要多久」：太早估得乱跳


def estimate(done: int, total: int, since: float, now: float | None = None) -> float | None:
    """按到现在的速度估还要几秒（做完 ETA_FROM 以后才估）；算不出给 None。"""
    if total <= 0 or done <= 0 or done >= total or done / total < ETA_FROM:
        return None
    spent = (time.monotonic() if now is None else now) - since
    return spent * (total - done) / done if spent > 0 else None


def card_progress(main: str, *, done: int | None = None, total: int | None = None, eta=None, side: str = "",
                  pct: int | None = None) -> dict:
    """任务卡片的进度行（progress）：左边做到哪，中间灰字还要多久，右边绿字（找到几条、最高几分），下面细进度条。
    卡片不认工具，各工具自己报这几样；数字都是程序算的。"""
    if pct is None and done is not None and total:
        pct = max(0, min(100, done * 100 // total))
    return {"main": main, "pct": pct, "eta": left(eta), "side": side}


def read_progress(items: int, frac: float | None, since: float, now: float | None = None) -> dict:
    """从头读到尾的进度：读了几条；滚动条在哪就有进度条、按已读的比例估一共多少条和还要多久。"""
    if frac is None or frac <= 0:
        return card_progress(f"已读 {items} 条")
    pct = max(0, min(100, round(frac * 100)))
    guess = f" / 约 {max(items, round(items / frac))}" if frac >= ETA_FROM and frac < 1 else ""
    eta = estimate(round(frac * 1000), 1000, since, now) if frac < 1 else None
    return card_progress(f"已读 {items}{guess} 条", eta=eta, pct=pct)


CLIPBOARD_MAX = 4000  # 剪贴板最多读多少字给模型


EXTRACT_LABEL = 20  # 「从这一页里挑：…」步骤名最多带几个字


def _head_after(m: walking.Map, keys: list[str]) -> int | None:
    """按完这串转向 / 前进键以后面朝哪。"""
    head = m.head
    if head is None:
        return None
    for k in keys:
        head = (head + walking.TURNS.get(k.casefold(), 0)) % 4
    return head


def entries(seen: dict, groups: dict) -> list[tuple[str, str]]:
    """同一条的字连成一行（「3楼 甲一 LV3 | 东西用两天就坏了 | 赞 26」）：翻走以后也分得清哪句是谁说的。"""
    out: list[tuple[str, list[str]]] = []
    last = object()
    for ref, text in seen.items():
        g = groups.get(ref)
        if g is None or g != last or not out:
            out.append((ref, []))
        if not out[-1][1] or out[-1][1][-1] != text:  # 链接和它里面的字各读到一遍（「首页 | 首页」）：只留一个
            out[-1][1].append(text)
        last = g
    return [(ref, " | ".join(texts)) for ref, texts in out]


def day_of(text: str, today=None) -> int | None:
    """一段字里写的是哪天（相对今天：-1 = 昨天）：昨天 / 前天 / 今天、11月25日、2026/11/25。没写日子是 None。"""
    import datetime as dt
    for word, n in _DAY_WORD.items():
        if word in text:
            return n
    m = _DATE.search(text)
    if not m:
        return None
    today = today or dt.date.today()
    try:
        day = dt.date(int(m.group(1) or today.year), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return day.toordinal() - today.toordinal()


def time_order(lines: list[str]) -> int:
    """从上往下时间是越来越新（1，聊天记录）还是越来越旧（-1，动态、新闻），看不出是 0。先看日子，再看钟点。"""
    days = [d for d in (day_of(t) for t in lines) if d is not None]
    steps = [b - a for a, b in itertools.pairwise(days) if b != a]
    if not steps:
        clocks = [int(m.group(1)) * 60 + int(m.group(2)) for t in lines if (m := _CLOCK.search(t))]
        steps = [b - a for a, b in itertools.pairwise(clocks) if b != a]
    up, down = sum(x > 0 for x in steps), sum(x < 0 for x in steps)
    return 1 if up > 2 * down else -1 if down > 2 * up else 0


def content_lines(screen: list[str]) -> list[str]:
    """一屏的内容：去掉「加载更多 / 正在加载」这类提示（它们会变，拼接时对不上）。"""
    return [t.strip() for t in screen if t.strip() and not _CHROME_LINE.search(t.strip()) and not _FOLD.search(t)]


def merge_screen(acc: list[str], screen: list[str]) -> bool:
    """把新的一屏接到已读的后面（都按读的方向排），像拼长截图：在已读的最后一段里找和这一屏重合最长的一串
    （两屏边上那条常只露出一半，读出来不一样，所以不要求从头对齐），重合之后的换成这一屏的（边上露一半的那条
    换成完整的）。同样的话（十条「好的」）按位置算，不会合成一条。返回是不是接得上（没有重合 = 中间可能漏了）。"""
    if not acc:
        acc.extend(screen)
        return True
    if not screen:
        return True
    from difflib import SequenceMatcher
    tail = max(0, len(acc) - 2 * len(screen))
    m = SequenceMatcher(None, acc[tail:], screen, autojunk=False).find_longest_match(0, len(acc) - tail, 0, len(screen))
    if m.size >= min(2, len(screen)) and tail + m.a + m.size >= len(acc) - 2:  # 重合的那串就在已读的结尾
        del acc[tail + m.a + m.size:]
        acc.extend(screen[m.b + m.size:])
        return True
    acc.extend(screen)
    return False


def between(lines: list[str], start: re.Pattern | None, stop: re.Pattern | None) -> tuple[list[str], bool, bool]:
    """按页面顺序取两个标记中间的（不含标记那一行）：(内容, 看到了开头标记, 看到了结尾标记)。"""
    lo, hi, a_ok, b_ok = bounds(lines, start, stop)
    part = [t for t in lines[lo:hi] if not (start and start.search(t))]  # 这一段里同一天的其他时间标签不算内容
    return part, a_ok, b_ok


def bounds(lines: list[str], start: re.Pattern | None, stop: re.Pattern | None) -> tuple[int, int, bool, bool]:
    """两个标记中间是第几行到第几行（lines[lo:hi]）、两头的标记看没看到。
    每条算在它上面最近的那个时间标签里（QQ、微信隔一阵才标一个时间）：开头标记之后、第一个结尾标记之前的都算，
    中间又出现的开头那种标签（「昨天 23:10」）不算内容。结尾标记只在开头之后找；开头后面没有、上面有的
    （新的在上面的列表）两头对调。没写的那头就是这一头的尽头。"""
    hits = [i for i, t in enumerate(lines) if start and start.search(t)]
    a = (hits[-1] if getattr(start, "last", False) else hits[0]) if hits else None  # 按时间的开头：最后一条旧的之后才是要的
    b = next((i for i, t in enumerate(lines) if stop and stop.search(t) and (a is None or i > a)), None)
    if a is not None and b is None:  # 开头后面没有结尾标记：结尾在开头上面（新的在上面的列表）就两头对调
        before = [i for i, t in enumerate(lines[:a]) if stop and stop.search(t)]
        if before:
            a, b = before[-1], a
    lo = a + 1 if a is not None else 0
    hi = b if b is not None else len(lines)
    if b is not None and a is None and start is not None:
        lo = hi  # 写了开头却没看到：不算读到了
    return lo, hi, a is not None, b is not None


def range_report(part: list[str], start, stop, start_ok: bool, end_ok: bool, gaps: int) -> str:
    """按范围读的结果：读了几条、从哪条到哪条、两头的边界看没看到（读没读全）。"""
    what = "、".join(f"「{m.pattern}」" for m in (start, stop) if m is not None)
    head = f"按范围读（{what}）：读了 {len(part)} 条（同一条的字算一条）"
    if not part:
        return head + "，这一段里什么都没有。" + ("" if start_ok and end_ok else "边界没看全，可能标记写错了")
    ends = f"，第一条「{part[0][:EDGE_CHARS // 2]}」，最后一条「{part[-1][:EDGE_CHARS // 2]}」"
    lacks = ([] if start_ok else ["开头那头没看到边界（翻到头了还在这一段里，前面可能还有但看不到）"]) + (
        [] if end_ok else ["结尾那头没看到边界（没读到结尾标记，也没到底）"]) + (
        [f"有 {gaps} 处前后两屏没接上，那里可能漏了"] if gaps else [])
    tail = ("。两头的边界都看到了，读全了：条数和头尾就是这些，直接照它回答，不用再滚回去确认" if not lacks
            else "。没读全：" + "；".join(lacks))
    return head + ends + tail + "。读到的按页面顺序在「这件事里看过的内容」里，照着回答，照实说读没读全"


def blind(screen) -> bool:
    """控件里几乎读不到字：这个程序的内容要靠看画面。"""
    return sum(len(text.strip()) for _, text in screen) < BLIND_CHARS


def from_picture(driver) -> bool:
    """当前画面是从截图上认出来的（程序读不到控件，微信这类）：每屏都要整窗认字，慢又对不齐，改截长图。"""
    check = getattr(driver, "from_picture", None)
    try:
        return bool(check()) if callable(check) else False
    except LiveError:
        return False


def keep_in_order(viewed: dict[str, None], lines) -> None:
    """一口气读完的长内容，按它在页面上从上到下的顺序记（从下往上翻着读的也一样）：不然最早的反而排在最后，
    问「第一条」「最后一条」时模型分不清哪头是哪头。"""
    for text in lines:
        text = text.strip()
        if len(text) >= 2:
            viewed.pop(text, None)
            viewed[text] = None


def both_ends(lines) -> str:
    """读到的内容最上面和最下面各是什么：直接告诉模型，不用它自己从一长串里找头尾。"""
    text = [x.strip() for x in lines if len(x.strip()) >= 2]
    if not text:
        return ""
    top, bottom = " / ".join(text[:3])[:EDGE_CHARS], " / ".join(text[-3:])[-EDGE_CHARS:]
    return f"。最上面是：「{top}」；最下面是：「{bottom}」"


class ReadTools:
    """LiveRunner 的一部分（mixin）：读：读全部、按范围读、截长图拼接、按意思摘、格子地图和走路、剪贴板"""

    def _extract(self, run: Run, d, driver, screen: Rect | None = None) -> str:
        """抽取内容：整页文字交给模型，按一句要求挑出要的（要看懂意思才挑得出的事）。"""
        query = str(d.args.get("query", ""))
        self._begin(run, f"从这一页里挑：{query[:EXTRACT_LABEL]}", d.think)
        reader = getattr(driver, "page_text", None)
        if self.extract is None or reader is None:
            return "extract 失败：这里用不了，用 find 或滚着读"
        try:
            text = reader()
        except LiveError as e:
            return f"extract 失败：{e}"
        if not text.strip():
            return "extract 失败：这一页读不到字，用 read 认画面上的字"
        began, picked = time.monotonic(), []
        total = len(text.splitlines())
        reading = {"read": 0, "of": total}
        self._progress(run, card_progress(f"已读 0 / {total} 行", done=0, total=total, side="找到 0 条"))
        follow = getattr(driver, "scroll_to", None)
        if follow is not None:
            with suppress(LiveError):
                follow("down", 0.0)

        # 卡片跟着画面走：「已读」= 画面划到这一页的哪里（滚动条位置折算成行数，划一点涨一点），
        # 「找到」= 画面上已经标出来的；后台分析跑在前面，不显示在卡片上
        shown = {"read": 0, "at": None}
        where = getattr(driver, "scroll_fraction", None)

        def report() -> None:
            of = reading["of"]
            if where is not None:
                with suppress(LiveError):
                    frac = where("down")
                    if frac is not None:
                        shown["read"] = max(shown["read"], round(frac * of))
            read = min(shown["read"], reading["read"]) if where is not None else reading["read"]
            if read and shown["at"] is None:
                shown["at"] = time.monotonic()
            self._progress(run, card_progress(f"已读 {read} / {of} 行", done=read, total=of,
                                              eta=estimate(read, of, shown["at"] or began), side=f"找到 {len(picked)} 条"))

        def on_read(read: int, of: int) -> None:
            reading.update(read=read, of=of)

        # 两条线：模型几段一起挑，跑在前面；挑出来的按页面顺序排队，标注线在后面一条条滚过去标，
        # 每条只停读完要的时间，不用等分析
        marks: queue.Queue = queue.Queue()

        def marker() -> None:
            while (item := marks.get()) is not None:
                upto, of, picks = item
                if follow is not None and of and not picks:  # 这一段没挑中：画面往下走到这里
                    self._clear_marks()
                    with suppress(LiveError):
                        follow("down", upto / of)
                self._spotlight(run, picks, driver, screen, picked, report)

        def on_part(upto: int, of: int, picks: list[dict]) -> None:
            if upto > reading["read"]:  # 不单独报分析进度的：按顺序报到哪就算读到哪
                on_read(upto, of)
            marks.put((upto, of, picks))

        def watch() -> None:  # 画面一边划，卡片上的「已读」一边涨
            while follower.is_alive():
                report()
                time.sleep(READ_TICK)
            reading["read"] = reading["of"]
            shown["read"] = reading["of"]
            report()

        follower = threading.Thread(target=self._bound(self._w, self._quietly, marker), daemon=True, name="callouts")
        follower.start()
        threading.Thread(target=self._bound(self._w, self._quietly, watch), daemon=True, name="read-progress").start()
        run.marker = follower
        try:
            try:
                answer, whole = self.extract(text, query, on_part=on_part, on_read=on_read)
            except TypeError:  # 不报分析进度的（测试里的替身）
                try:
                    answer, whole = self.extract(text, query, on_part=on_part)
                except TypeError:
                    answer, whole = self.extract(text, query)
        finally:
            marks.put(None)  # 标注线不等：模型这就去写回答，标注在画面上接着走（下一步动手前等它标完，_await_marks）
        report()
        self._touch()
        if not answer:
            return f"从这一页里挑「{query}」：没有挑到"
        rest = "" if whole else "（页面太长，只看了前面一大半）"
        return f"从这一页里挑「{query}」{rest}：\n" + planner.as_data(answer)

    def _clipboard(self, run: Run, d) -> str:
        """剪贴板：读用户复制的字；放字进去时先记下用户原来的，做完放回去。"""
        if self.clipboard is None:
            return f"{d.tool} 失败：这台电脑上用不了剪贴板"
        clipboard_read, clipboard_write = self.clipboard
        if d.tool == "read_clipboard":
            self._begin(run, "看剪贴板", d.think)
            text = clipboard_read()
            return f"剪贴板里：{planner.as_data(text[:CLIPBOARD_MAX])}" if text.strip() else "剪贴板里没有字"
        text = str(d.args.get("text", ""))
        self._begin(run, "放进剪贴板", d.think)
        if run.clipboard is None:
            run.clipboard = clipboard_read()
        clipboard_write(text)
        return f"放进剪贴板了（{len(text)} 个字），按 cmd+v 粘贴"

    def _kit(self, run: Run, d, driver: Driver, viewed: dict, rec) -> str:
        """程序替模型做的事：一口气做完，只回几个字。"""
        a = d.args
        if d.tool in ("grid", "route"):
            grid = kit.parse_grid(t for _, t in driver.elements())
            if not grid:
                return f"{d.tool} 失败：画面上没有格子地图（「第 N 行：…」，或者一行行一样长的字符）"
            if d.tool == "grid":
                found = {str(x): kit.find(grid, str(x)) for x in (a.get("find") or [])}
                where = "；".join(f"{k} 在 {'、'.join(f'第{r}行第{c}列' for r, c in v) or '没有'}" for k, v in found.items())
                return f"地图 {len(grid)} 行：{where}"
            me, to = str(a.get("me") or "头"), str(a.get("to") or "")
            mine = kit.find(grid, me)
            if len(mine) != 1:  # route 是让「一个」角色走过去；合成数字这类整盘一起动的游戏用不上
                return (f"route 失败：画面上「{me}」有 {len(mine)} 个，route 只能让唯一的一个角色走到目标。"
                        "整盘一起移动的游戏（方块一起滑）不能用 route，自己看局面决定按哪个方向")
            keys = kit.route(grid, me, to, [str(x) for x in a.get("avoid") or []])
            if keys is None:
                return f"route 失败：从「{me}」走不到「{to}」（被挡住了，或者画面上没有）"
            step = self._begin(run, f"走到「{to}」（{len(keys)} 步）", d.think, "key")
            for i, key in enumerate(keys):
                self._check()
                if i + 1 < len(keys):
                    driver.tap(key)
                    self._keyed(step, key)
                    self._sleep(KEY_GAP)
                else:
                    driver.press_key(key)
                    self._keyed(step, key)
            self._touch()
            if rec is not None:
                shot = rec.steps[-1].shot if rec.steps else rec.before(driver)
                if shot is not None:
                    rec.steps.extend(Recorded(f"按 {k}", shot, key=k.casefold()) for k in keys)
            return (f"走到「{to}」：按了 {' '.join(keys)}（{len(keys)} 步）。"
                    "还要去地图上别的地方，接着用 route 就行，不用自己数格子按方向键")
        if d.tool == "walk":
            return self._walk(run, d, driver, rec)
        if d.tool == "wait_for":  # 和 Playwright 的 wait_for 一样：等出现（visible）、等消失（hidden）、等加载完（load）
            text, left = str(a.get("text", "")), min(float(a.get("seconds") or 30), 60.0)
            state = str(a.get("state") or "visible")
            loading = getattr(driver, "loading", None)
            if state == "load" and loading is None:
                return "wait_for 失败：这里看不出网页加载完没有，等画面上的某段字"
            want = {"visible": f"等「{text}」出现", "hidden": f"等「{text}」消失", "load": "等网页加载完"}.get(state)
            if want is None:
                return "wait_for 失败：state 只能是 visible / hidden / load"
            self._begin(run, want, d.think)
            began = time.monotonic()
            while time.monotonic() - began < left:
                self._check()
                if state == "load":
                    ok = not loading()
                else:
                    shown = any(text in t for _, t in driver.elements())
                    ok = shown if state == "visible" else not shown
                if ok:
                    return f"{want.removeprefix('等')}了（{time.monotonic() - began:.0f} 秒）"
                self._sleep(WAIT_POLL)
            return f"{want}，等了 {left:.0f} 秒还没等到"
        return self._read_all(run, d, driver, viewed)

    def _walk(self, run: Run, d, driver: Driver, rec) -> str:
        """一直往一个方向走，或沿走过的路回到某一格：每按一下看一眼，到了该做决定的地方就停，不问模型。"""
        a, m = d.args, self._map
        texts = [t for _, t in driver.elements()]
        if m is not None and not m.on:
            m.look(texts)
        to = str(a.get("to") or "").replace("(", "").replace(")", "").replace("，", ",").strip()
        way = str(a.get("dir") or "").strip()[:1]
        if (to or way) and (m is None or not m.on):
            if kit.parse_grid(texts):  # 整张地图就在画面上：该用的是寻路，别让它自己数格子按方向键
                return ("walk 失败：walk 是给看不到全图、只知道面朝哪边的迷宫用的。这张地图整张都在画面上："
                        "用 grid 看清各自在哪，再用 route 一次走到目标")
            return "walk 失败：画面上没有朝向（面朝东这类字），程序记不了地图，to / dir 用不了；用 key、turn 走"
        if way and way not in walking.HEADS:
            return f"walk 失败：dir 只能是 东 / 南 / 西 / 北，实际是「{a.get('dir')}」"
        back: list[str] = []
        if to and not re.fullmatch(r"-?\d+\s*,\s*-?\d+", to):  # 写的是看到过的东西：走到它跟前进去
            got = walking.keys_to_thing(m, to)
            if got is None:
                return f"walk 失败：地图上没记着「{to}」在哪，或者沿走过的路到不了它跟前"
            back, way, to = got[0], "", f"{got[1][0]},{got[1][1]}"
        elif to:
            try:
                goal = tuple(int(x) for x in to.split(","))
            except ValueError:
                return f"walk 失败：to 要写格子，如 \"2,3\"，实际是「{to}」"
            keys = walking.keys_to(m, goal) if len(goal) == 2 else None
            if keys is None:
                return f"walk 失败：沿走过的路到不了 ({to})；只能回到去过的格子"
            back = keys
        head = m.head if m is not None else None
        if back and m is not None:  # 走回去以后的朝向：最后一段路的方向
            head = _head_after(m, back)
        turn = walking.turn_keys(head, walking.HEADS.index(way)) if way and head is not None else (
            [str(a["turn"])] if a.get("turn") else [])
        times = max(1, min(int(a.get("max") or walking.MAX_WALK), walking.MAX_WALK))
        if to and not way:
            planned_keys, label = back, f"走回 ({to})"
        else:
            key = str(a.get("key") or "Up")
            planned_keys = back + turn + [key] * times
            label = (f"走回 ({to}) 再" if to else "") + (f"往{way}走" if way else f"往前走（{key}）")
        turning = len(back) + len(turn)
        step = self._begin(run, label, d.think, "key")
        pressed, why = [], ""
        if not planned_keys:
            return f"walk：已经在 ({to}) 了，不用走；接着用 dir 写要往哪个方向走"
        for i, k in enumerate(planned_keys):
            self._check()
            before = texts
            driver.press_key(k)
            self._keyed(step, k)
            seen = dict(driver.elements())
            self._settled(driver, dict(zip(range(len(before)), before)) if False else seen)
            texts = [t for _, t in driver.elements()]
            if m is not None:
                m.pressed(k, before, texts)
            pressed.append(k)
            if i < turning:  # 先转向、或沿着走过的路回去：中途不停
                if list(texts) == list(before) and k.casefold() in walking.FORWARD:
                    why = "画面没有变化，走不动了"
                    break
                continue
            why = walking.worth_stopping(before, texts)
            if why:
                break
        self._touch()
        if rec is not None:
            shot = rec.steps[-1].shot if rec.steps else rec.before(driver)
            if shot is not None:
                rec.steps.extend(Recorded(f"按 {k}", shot, key=k.casefold()) for k in pressed)
        ahead = sum(1 for k in pressed if k.casefold() in walking.FORWARD)
        step.name = f"{label}：按了 {len(pressed)} 下"
        where = f"；现在 {m.summary().split('：', 1)[1].split('；')[0]}" if m is not None and m.on else ""
        return (f"walk：按了 {' '.join(pressed)}（前进 {ahead} 下）"
                + (f"，停下：{why}" if why else ("，到了" if to else "，按满了还没遇到岔路")) + where)

    def _seek(self, run: Run, driver: Driver, start: re.Pattern | None, target: str | None) -> str:
        """翻到范围的开头：看到开头标记就停（found）；没写开头就翻到最上面（top）。往哪边翻看日期顺序
        （要的比画面上的早：聊天往上、新的在上面的往下），看不出先往上，到头没有再往下；都没有是 lost。"""
        seen = dict(driver.elements())
        if start is not None and any(start.search(t) for t in seen.values()):
            return "found"
        order, want = time_order(list(seen.values())), day_of(start.pattern) if start is not None else None
        days = [x for x in (day_of(t) for t in seen.values()) if x is not None]
        ways = ["up", "down"]
        if start is not None and order and want is not None and days and (
                (want > max(days)) == (order == 1)):
            ways = ["down", "up"]  # 要的那天在画面下面那一头
        for way in ways if start is not None else ["up"]:
            for _ in range(READ_ALL_MAX):
                self._check()
                ref = next((r for r, t in seen.items() if target in (r, t)), None) if target else None
                driver.scroll(way, 5, ref)
                if self._settled(driver, seen) and not self._wait_loading(driver):
                    seen = dict(driver.elements())
                    if start is None:
                        return "top"
                    break  # 这一头到头了
                seen = dict(driver.elements())
                if start is not None and any(start.search(t) for t in seen.values()):
                    return "found"
        return "lost"

    def _wait_loading(self, driver: Driver, now: dict | None = None) -> bool:
        """画面上写着「正在加载」：等它加载完（最多 LOAD_WAIT 秒）。等到了新内容 True；没在加载 False。
        now：刚读到的这一屏（给了就不再读一遍）。"""
        if not any(_LOADING.search(t) for t in (now if now is not None else dict(driver.elements())).values()):
            return False
        end = time.monotonic() + LOAD_WAIT
        while time.monotonic() < end:
            self._sleep(SETTLE_POLL * 3)
            if not any(_LOADING.search(t) for t in dict(driver.elements()).values()):
                return True
        return True

    @staticmethod
    def _where(driver, direction: str, target: str | None) -> float | None:
        """滚动条在哪（0–1，从读的方向算起）：读到哪了。读不到是 None。"""
        at = getattr(driver, "scroll_fraction", None)
        try:
            frac = at("down") if at is not None else None
        except LiveError:
            frac = None
        return None if frac is None else (1 - frac if direction == "up" else frac)

    def _read_long(self, driver: Driver, viewed: dict, direction: str, target: str | None, step: Step,
                   start: re.Pattern | None = None, stop: re.Pattern | None = None, run: Run | None = None) -> str:
        """控件里读不到字的：一屏一屏滚着截图，拼成一张长图，再一次认完。中间不问模型。
        每下按看得见的高度滚（留一截重叠好拼），滚了多少照拼图量出来的修正下一下。
        给了范围：每屏只认新露出来的那一条，读的方向那头的标记一出现就停（往下读看结尾标记，往上读看开头标记）。"""
        long = Long(down=direction == "down")
        seen = dict(driver.elements())
        ref = next((r for r, t in seen.items() if target in (r, t)), None) if target else None
        by = getattr(driver, "scroll_by", None)
        height = view_of(driver, ref) if by is not None else 0.0
        first = self._still(driver)
        if direction == "down" and start is None and stop is not None:  # 只写了结尾（今天的读到「昨天」）：从最上面读起
            first = self._to_top(driver, ref, height, first)
        long.add(first)
        far = stop if direction == "down" else start  # 读到这个就到了这一段的尽头
        reached = far is not None and bool(far.search(self._read_text(first)))
        dist = height * FIRST_SHARE if height > 0 else 0.0
        stalls, ended, rates = 0, False, []
        for _ in range(LONG_MAX):
            if reached:
                break
            self._check()
            if dist:
                by(direction, dist, ref)
            else:
                driver.scroll(direction, 5, ref)
            expect = round(dist * sorted(rates)[len(rates) // 2]) if dist and rates else None  # 滚了这么远，内容大概走这么多像素
            got = long.add(self._still(driver), expect)
            if dist:
                if long.shift:
                    rates.append(long.shift / dist)  # 滚 1 点内容走几个像素：跳回某一条时按它换算
                dist = next_distance(dist, long.shift, long.body, height)
            if got:
                stalls = 0
                if far is not None and long.fresh is not None:
                    reached = bool(far.search(self._read_text(long.fresh)))
                continue
            stalls += 1
            if stalls >= 2:  # 滚了两次都没有新内容：到头了
                ended = True
                break
        step.name = "截长图读到尾"
        img = long.image()
        saved: dict[int, list[str]] = {}
        if self.read_placed is not None:  # 认字时连位置一起：每一条在哪记下来，之后能一下滚回去
            placed, posts, items = [], [], []
            for got in self.read_placed(img):
                t, y, h = got[:3]
                rows = [r.strip() for r in t.splitlines() if r.strip()]  # 一条几行：和只认字时一样一行一行交给模型
                if rows:  # 一条一条记下（第几行到第几行），show 的 read 积木原样放
                    items.append({**(got[4] if len(got) > 4 else {"text": t}), "rows": (len(placed), len(placed) + len(rows))})
                if len(got) > 3 and got[3] and rows:  # 这一条有配图：记下它是第几行、在长图哪里
                    posts.append((len(placed), y, h, got[3]))
                placed += [(r, y + h * k / len(rows), h / len(rows)) for k, r in enumerate(rows)]
            lines = [t for t, _y, _h in placed]
            self._long_places(driver, long, img, placed, sorted(rates)[len(rates) // 2] if rates else None, target)
            if posts:
                with suppress(OSError, ValueError):
                    saved = save_pics(Path(self.capture_dir or "user_data/captures"), img, posts, program_of(driver))
                lines = with_pics(lines, saved)
        else:
            lines = [x.strip() for x in self._read_text(img).splitlines() if x.strip()]
        keep_in_order(viewed, lines)
        self._touch()
        if self.read_placed is not None and run is not None:
            run.page = None
            run.feed = feed_items(items, lines, saved, bounds(lines, start, stop)[:2] if start or stop else None,
                                  (start, stop))
        note = pics_note(saved, len(run.feed) if run else 0)
        if not lines:
            return "截长图读全部：什么字也没认出来。可能这一块是图片或视频，换个地方看，或者照实说读不到"
        if start is not None or stop is not None:
            part, a_ok, b_ok = between(lines, start, stop)
            keep_in_order(viewed, part)
            here = direction == "down"  # 往下读：从现在这里读起，开头就是这里
            report = range_report(part, start, stop, a_ok or (start is None and (ended or here)), b_ok or stop is None,
                                  long.gaps)
            return "截长图" + report + note + "。字是从画面上认出来的，数字、人名拿不准就照实说"
        gaps = f"，有 {long.gaps} 处没接上，那里可能漏了或重了几行" if long.gaps else ""
        if long.unsure:  # 一样的内容刷了好几屏：从画面上分不出滚了多少
            gaps += f"，有 {long.unsure} 处内容重复、接得拿不准，一共多少条可能不准（内容本身没漏）"
        if not ended:
            return (f"截长图读全部：滚了 {LONG_MAX} 屏还没到头，先读到这里（{COUNT_NOTE.format(n=len(lines))}{gaps}）。"
                    "读到的在「这件事里看过的内容」里；回答时照实说只看了前面这些" + note)
        return (f"截长图读全部（{END_MARK}，{COUNT_NOTE.format(n=len(lines))}{gaps}）："
                f"看过的内容都在「这件事里看过的内容」里（按页面从上到下排），照着回答{both_ends(lines)}{note}。"
                "字是从画面上认出来的，数字、人名拿不准就照实说")

    def _to_top(self, driver: Driver, ref: str | None, height: float, shot: np.ndarray) -> np.ndarray:
        """往上翻到画面不再变（到顶了），返回最上面那一屏。"""
        by = getattr(driver, "scroll_by", None)
        for _ in range(LONG_MAX):
            self._check()
            if by is not None and height:
                by("up", height, ref)
            else:
                driver.scroll("up", 5, ref)
            again = self._still(driver)
            if again.shape == shot.shape and float(np.abs(again.astype(np.int16) - shot).mean()) < SAME_SCREEN:
                return again
            shot = again
        return shot

    def _still(self, driver: Driver) -> np.ndarray:
        """等画面停下来再截：连着两张一样才算（刚滚完还在动、图片还在加载）。等满了就用最后一张。"""
        shot = driver.capture()
        left = LONG_STILL
        while left > 0:
            self._sleep(SETTLE_POLL)
            left -= SETTLE_POLL
            again = driver.capture()
            if again.shape == shot.shape and np.array_equal(again, shot):
                return again
            shot = again
        return shot


@tool("grid", "route", "read_all", "wait_for", "walk", window=True)
def _do_kit(rt, c: Turn) -> None:
    c.done.append(rt._kit(c.run, c.d, c.driver, c.viewed, c.recording))
    c.acted = True  # 真读过、走过了：画面上的不是上次留下的


@tool("extract", window=True)
def _do_extract(rt, c: Turn) -> None:
    c.done.append(rt._extract(c.run, c.d, c.driver, c.screen))
    c.acted = True


@tool("read_result")
def _do_read_result(rt, c: Turn) -> None:
    try:
        n, start = int(c.args.get("id") or 0), int(c.args.get("from") or 0)
    except (TypeError, ValueError):
        c.done.append("read_result 失败：id、from 要写数字")
        return
    c.done.append(c.run.results.page(n, start))


@tool("read_clipboard", "write_clipboard")
def _do_clipboard(rt, c: Turn) -> None:
    c.done.append(rt._clipboard(c.run, c.d))


@tool("calc")
def _do_calc(rt, c: Turn) -> None:
    a = c.args
    try:
        got = kit.calc(str(a.get("expr", "")), a.get("numbers"), str(a.get("op") or "sum"))
        c.done.append(f"算：{a.get('expr') or a.get('op')} = {got}")
    except (ValueError, KeyError, SyntaxError, ZeroDivisionError, TypeError) as e:
        c.done.append(f"算 失败：{e}")


@tool("find", window=True)
def _do_find(rt, c: Turn) -> None:
    a, run, driver, done = c.args, c.run, c.driver, c.done
    text, pattern = str(a.get("text", "")), str(a.get("pattern", ""))
    extra = {k: a[k] for k in ("pattern", "role", "exact", "within") if a.get(k)}
    what = text or pattern or f"所有 {a.get('role')}"
    rt._begin(run, f"找「{what}」", c.d.think)
    try:
        found = driver.find(text, **extra) if extra else driver.find(text)
    except (re.error, LiveError) as e:
        done.append(f"找「{what}」失败：{e}")
        return
    items = getattr(driver, "found_items", None)
    pairs = items() if items is not None else [("", t) for t in getattr(driver, "found", lambda: [])()]
    run.found = [t for _, t in pairs]
    c.acted = True  # 读过整个窗口：画面上的是这次看到的，不是上次留下的
    rt._progress(run, card_progress(f"找「{what[:12]}」", side=f"找到 {found} 处"))
    rt._callouts(run, [{"ref": r, "n": i, "note": " ".join(t.split())[:24]}
                       for i, (r, t) in enumerate(pairs, 1) if r], driver, c.screen)
    if found and (extra or found > FIND_INLINE):  # 一批：每一处带编号原样交给它（按页面顺序），不用再滚着读
        shown = [f"{r} {t}".strip() for r, t in pairs[:FIND_SHOW]]
        more = f"（只列了前 {FIND_SHOW} 处）" if len(pairs) > FIND_SHOW else ""
        done.append(f"找「{what}」：整页找到 {found} 处，按页面顺序{more}（前面是编号，可以直接点）：\n"
                    + planner.as_data("\n".join(shown))
                    + f"\n{ATTACH_HINT}")
    else:
        done.append(f"找「{what}」：找到 {found} 项，排在当前画面最前面" if found
                    else f"找「{what}」：整页都没有，可能不在这个窗口、或写法不一样")
