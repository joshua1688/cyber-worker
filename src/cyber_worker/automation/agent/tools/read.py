"""读：读全部、按范围读、截长图拼接、按意思摘、格子地图和走路、剪贴板"""

from __future__ import annotations

import datetime
import itertools
import queue
import re
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path

from cyber_worker.automation import date_math, kit, table_pivot, table_query
from cyber_worker.automation import walk as walking
from cyber_worker.automation.agent import screen_table
from cyber_worker.automation.agent.base import (
    Driver,
    LiveError,
    Recorded,
    Rect,
)
from cyber_worker.automation.agent.common import (
    ATTACH_HINT,
    FIND_INLINE,
    FIND_SHOW,
    left,
    says_something,
)
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import (
    Run,
    said,
)
from cyber_worker.automation.agent.timebound import is_label, label_order
from cyber_worker.automation.agent.tools import local_files
from cyber_worker.automation.agent.wait_settle import Settle, pressable
from cyber_worker.engine import bands, expense_split, givens, planner, today
from cyber_worker.engine.voice import calc_match

_FOLD = re.compile(r"展开|点击查看|查看更多|更多回复|条回复|加载更多|下一页")


_NOT_FOLD = re.compile(r"收起|上一页")


READ_ALL_MAX = 120  # 读全部最多做多少下（点开 + 滚动）


_LOADING = re.compile(r"正在加载|加载中|loading", re.I)  # 内容还在出来（往上翻聊天记录、无限滚动）：等它，不算到头


_CHROME_LINE = re.compile(r"^(上滑|下拉|向上滑动|点击)?加载更(多|早)|^没有更(多|早)|^正在加载|^加载中")  # 加载提示：不算内容


LOAD_WAIT = 8.0  # 秒：滚到头以后等「加载更多」最多等这么久（网慢时一批要三四秒）


_DAY_WORD = {"前天": -2, "昨天": -1, "今天": 0}


_DATE = re.compile(r"(?:(\d{4})[年/.-])?(\d{1,2})[月/.-](\d{1,2})日?")


_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)")


EDGE_CHARS = 160  # 读完告诉模型最上面、最下面各是什么，各给这么多字


BLIND_CHARS = 30  # 控件里读到的字不到这么多，就是读不到控件的程序（微信这类）：改成截长图认字


WAIT_POLL = 0.3
WAIT_ENABLED_MAX = 600.0  # 等按钮开放最多等多久（秒）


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


PAGE_FROM = 6  # 一块里至少这么多段字，才看它是不是整个聊天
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


def _whole_page(seen: dict, groups: dict) -> set:
    """装着大半屏的字、又有几个时间标签的那块：是整个聊天，不是一条，里面的话不能连成一行。"""
    held: dict = {}
    for ref, text in seen.items():
        if (g := groups.get(ref)) is not None:
            held.setdefault(g, []).append(text)
    return {g for g, texts in held.items()
            if len(texts) >= PAGE_FROM and len(texts) * 2 > len(seen) and sum(map(is_label, texts)) >= 2}


def entries(seen: dict, groups: dict) -> list[tuple[str, str]]:
    """同一条的字连成一行（「3楼 甲一 LV3 | 东西用两天就坏了 | 赞 26」）：翻走以后也分得清哪句是谁说的。"""
    if page := _whole_page(seen, groups):
        groups = {ref: g for ref, g in groups.items() if g not in page}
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
    # 聊天：旧标签下面的话还是那时候的，到下一个标签才是要的
    if a is not None and getattr(start, "labels", False) and is_label(lines[a]):
        lo = next((i for i in range(a + 1, len(lines)) if is_label(lines[i])), len(lines))
    hi = b if b is not None else len(lines)
    if b is not None and a is None and start is not None:
        lo = hi  # 写了开头却没看到：不算读到了
    return lo, hi, a is not None, b is not None


def range_report(part: list[str], start, stop, start_ok: bool, end_ok: bool, gaps: int, count: int | None = None,
                 bottom: bool = False) -> str:
    """按范围读的结果：读了几条、从哪条到哪条、两头的边界看没看到（读没读全）。count：整理成一条条以后有几条。
    bottom：没碰到结尾标记，但已经读到页面最底下了——再读一遍也是这些。"""
    what = "、".join(f"「{said(m)}」" for m in (start, stop) if m is not None)
    head = f"按范围读（{what}）：读了 {len(part) if count is None else count} 条（同一条的字算一条）"
    if not part:
        return head + "，这一段里什么都没有。" + (
            "两头的边界都看到了：画面上明明有这段时间的，就不写 since / from / to，read_all 整个读一遍自己挑，"
            "别换着参数重读；没有就照实说没有" if start_ok and end_ok else "边界没看全，可能标记写错了")
    ends = f"，第一条「{part[0][:EDGE_CHARS // 2]}」，最后一条「{part[-1][:EDGE_CHARS // 2]}」"
    lacks = ([] if start_ok else ["开头那头没看到边界（翻到头了还在这一段里，前面可能还有但看不到）"]) + (
        [] if end_ok or bottom else ["结尾那头没看到边界（没读到结尾标记，也没到底）"]) + (
        [f"有 {gaps} 处前后两屏没接上，那里可能漏了"] if gaps else [])
    if bottom and not end_ok and not lacks:
        return (head + ends + f"。已经读到页面最底下，整页都读全了，只是没有出现「{said(stop)}」的内容（页面多半没写时间）："
                "再读一遍也是这些，直接照它回答，页面没写时间就照实说一句")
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
        if says_something(text):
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
            text, left = str(a.get("text", "")), float(a.get("seconds") or 30)
            state = str(a.get("state") or "visible")
            left = min(left, WAIT_ENABLED_MAX if state == "enabled" else 60.0)
            loading = getattr(driver, "loading", None)
            if state == "load" and loading is None:
                return "wait_for 失败：这里看不出网页加载完没有，等画面上的某段字"
            named = dict(driver.elements()).get(text, text) if state == "enabled" else text
            want = {"visible": f"等「{text}」出现", "hidden": f"等「{text}」消失", "load": "等网页加载完",
                    "enabled": f"等「{named}」能按"}.get(state)
            if want is None:
                return "wait_for 失败：state 只能是 visible / hidden / load / enabled"
            self._begin(run, want, d.think)
            began = time.monotonic()
            settle = Settle([t for _, t in driver.elements()], began)
            while time.monotonic() - began < left:
                self._check()
                if state == "load":
                    ok = not loading()
                elif state == "enabled":  # 倒计时、到点才开放：一直在数数，不看页面停没停；用户说话就先回来
                    ok = pressable(text, dict(driver.elements()))
                    if not ok and not self._inbox.empty():
                        return f"{want}的时候用户说话了，先停下来看他说什么"
                else:
                    texts = [t for _, t in driver.elements()]
                    shown = any(text in t for t in texts)
                    ok = shown if state == "visible" else not shown
                    if not ok and (other := settle.gone_elsewhere(texts, time.monotonic(), loading and loading())):
                        return f"{want}：没等到，页面停在了别的结果上（新出现：{other}）。照它说的做"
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
        order, want = time_order(list(seen.values())), day_of(said(start)) if start is not None else None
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
                    if start is None or (way == "up" and getattr(start, "last", False) and label_order(list(seen.values())) == 1):
                        return "top"  # 聊天翻到最早也没有更早的：整段都是要的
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


def _chain(c: Turn, exprs: list, given: list | None) -> str:
    """一串式子：先核对列出来的条件，再算；式子里不知道从哪来的数点名。"""
    run = c.run
    said = " ".join([run.text, *(x.get("you", "") for x in getattr(run, "talk", ())), *c.task.steers])
    known, lines = givens.checked(given, said, run.sources)
    written = [str(x.get("expr") or "") for x in exprs if isinstance(x, dict)]
    out = f"{calc_match.HEAD}\n" + kit.calc_all(exprs, known) + kit.far_money(written)
    if lines:
        out += "\n用的条件（回答里也列出来，写明从哪来的）：\n" + "\n".join(lines)
    if run.sources.items and (odd := givens.unknown(written, [said, *known.values(), *c.done, *(
            f"{s.title} {s.text}" for s in run.sources.items)])):
        out += f"\n式子里的 {'、'.join(odd)} 用户没说过、查到的里也没有：查一下，或者在回答里写明是估的"
    return out


def _pivot(rt, c: Turn, path: Path) -> str:
    """汇总表：每一格都由程序照文件算；写了 save 就直接存成文件，数不经过模型的手。"""
    a = c.args
    if not a.get("by") and a.get("save") and not a.get("across"):  # 不汇总：整张表（或者筛出来的行）另存
        head, kept, lines = table_query.picked(path, sheet=str(a.get("sheet") or ""), where=a.get("where"),
                                               add=str(a.get("add") or ""))
        if a.get("of") and a.get("count"):  # 排好了再存
            kept = table_query.sorted_by(kept, table_query.column(head, str(a["of"])), int(a["count"]))
        return f"{lines[0]}。{_save_table(rt, c, [head, *kept])}"
    if not a.get("by"):
        raise ValueError("要写 by：按哪一列分组（日期按月合并写「日期:月」）")
    rows = table_pivot.grid(path, by=str(a["by"]), across=str(a.get("across") or ""), of=str(a.get("of") or ""),
                            sheet=str(a.get("sheet") or ""), where=a.get("where"))
    said = "照文件算好的汇总表：\n" + planner.as_data("\n".join("\t".join(r) for r in rows))
    if rows[0][-1] in ("合计", "行数") and (part := table_pivot.shares(rows)):
        said += f"\n{part}"
    if not a.get("save"):
        return said + "\n（要存成文件：同样的参数加 save 再调一次，不用自己抄进 save_file）"
    return f"{said}\n{_save_table(rt, c, rows)}"


def _save_table(rt, c: Turn, rows: list[list[str]]) -> str:
    target = Path(str(c.args["save"])).expanduser()
    if target.suffix.lower() not in table_query.KINDS or not target.is_absolute():
        raise ValueError("save 要写完整路径，后缀是 .xlsx 或 .csv")
    d = planner.Decision(c.d.think, "save_file", {"name": target.name, "folder": str(target.parent), "rows": rows})
    return rt._save_local(c.run, d)


def _table_file(c: Turn) -> Path:
    """calc 要算的表格文件；写「画面」就是画面上那张表。"""
    name = str(c.args["file"]).strip()
    if name == screen_table.NAME:
        head, cards = c.run.screen_cards.table()
        real = c.run.screen_table.rows if getattr(c.driver, "table_rows", list)() or not cards else []
        if not real and not cards:
            raise ValueError("画面上没认出表格：file 写表格文件的完整路径；画面上的内容用 read_all 读")
        folder = Path(tempfile.gettempdir()) / f"cw-table-{c.run.id}"
        folder.mkdir(exist_ok=True)
        path = c.run.screen_table.write(folder) if real else screen_table.write_rows(folder, [head, *cards])
        if path not in c.run.tables:
            c.run.tables.append(path)
        return path
    path, why = local_files.checked(name)
    if path is None or path.is_dir():
        raise ValueError(why or "file 要写到具体的表格文件")
    return path


@tool("calc")
def _do_calc(rt, c: Turn) -> None:
    a = c.args
    guessed: list[str] = []
    if not a.get("file") and not a.get("op"):
        exprs = [str(x.get("expr") or "") for x in a.get("exprs") or [] if isinstance(x, dict)] + [str(a.get("expr") or "")]
        told = today.said_days(c.run.text, datetime.datetime.now())
        guessed = date_math.unseen(exprs, "\n".join((c.run.text, told, *c.done)))
    _calculate(rt, c)
    if guessed and " 失败：" not in c.done[-1]:
        c.done[-1] += (f"\n（{'、'.join(guessed[:4])} 在用户的话和读到的内容里都没有。是自己推出来的，就从原来的日期算起"
                       "（开始那天 + 天数），同一批的每一项都这样算）")


def _calculate(rt, c: Turn) -> None:
    a = c.args
    try:
        if a.get("file"):
            path = _table_file(c)
            several = a.get("by") and re.search("[、,，]", str(a.get("of") or ""))
            if a.get("across") or a.get("save") or several or re.search("[:：]", str(a.get("by") or "")):
                c.done.append(_pivot(rt, c, path))
                return
            c.done.append("照文件算的：" + planner.as_data(table_query.query(
                path, sheet=str(a.get("sheet") or ""), where=a.get("where"), by=str(a.get("by") or ""),
                of=str(a.get("of") or ""), top=int(a.get("count") or 0), add=str(a.get("add") or "")))
                          + (f"\n（{screen_table.EACH}）" if str(a["file"]).strip() == screen_table.NAME else ""))
            return
        if a.get("op") == "top":
            got = kit.top(a.get("items"), int(a.get("count") or 0))
            c.done.append(f"从大到小排好了（一共 {len(a.get('items') or [])} 个）：\n{got}")
            return
        if a.get("bills"):
            c.done.append(f"分好了：\n{expense_split.report(a['bills'])}")
            return
        if a.get("op") == "band":
            c.done.append(f"{bands.HEAD}：\n{bands.sort(a.get('items'), a.get('bands'))}")
            return
        if a.get("exprs"):
            c.done.append(_chain(c, a["exprs"], a.get("given")))
            return
        got = kit.calc(str(a.get("expr", "")), a.get("numbers"), str(a.get("op") or "sum"))
        c.done.append(f"算：{kit.shown(str(a.get('expr') or a.get('op')), got)}" + kit.far_money([a.get("expr") or ""]))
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
