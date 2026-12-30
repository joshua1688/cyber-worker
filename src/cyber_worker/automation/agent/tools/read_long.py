"""截长图读：控件里读不到字的（微信、手机上自己画界面的应用），一屏一屏滚着截、拼成一张长图，再一次认完。"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import Any

import numpy as np

from cyber_worker.automation.agent import ranked_rows
from cyber_worker.automation.agent.base import Driver, LiveError
from cyber_worker.automation.agent.clock_jump import seek
from cyber_worker.automation.agent.clock_span import ClockSpan, clocks, said_clock
from cyber_worker.automation.agent.shot_cue import ShotCue
from cyber_worker.automation.agent.state import Run, Step
from cyber_worker.automation.agent.timebound import OlderThan, dated_lines, label_order
from cyber_worker.automation.agent.tools.feed_pics import feed_items, pics_note, save_pics, with_pics
from cyber_worker.automation.agent.tools.places import program_of, view_of
from cyber_worker.automation.agent.tools.read import (
    COUNT_NOTE,
    END_MARK,
    SETTLE_POLL,
    between,
    both_ends,
    bounds,
    keep_in_order,
    range_report,
)
from cyber_worker.automation.agent.tools.read_pane import (
    BY_DATE,
    LabelStyle,
    Pace,
    crop,
    entry_of,
    give_times,
    label_lines,
    pane_of,
    stretched,
)
from cyber_worker.automation.agent.tools.scroll_shot import rolling_box
from cyber_worker.automation.media import captures
from cyber_worker.automation.vision.longshot import Long
from cyber_worker.automation.vision.records import text_rows

log = logging.getLogger(__name__)

LONG_MAX = 40  # 截长图最多滚多少屏：再长的先交出读到的，告诉模型没读完
MOVING = 0.03  # 滚完以后变的像素不到这么多：已经停了，只是动图、视频在动，不用等它
SAME_SCREEN = 1.0  # 前后两屏的平均像素差不到这么多：画面没动（翻到头了）
SHARE = 0.8  # 截长图每下滚看得见的这么多：留两成重叠好拼
SHARE_MIN = 0.4  # 接不上一次，以后每下就少滚一些（多留重叠），最少滚这么多
SHARE_CUT = 0.75
CLEAN = 2  # 连着接上这么多屏，步子往回放一档
RETRIES, BACK = 2, 0.6  # 没接上时滚回去重截几次、每次滚回这一下的多少
FIRST_SHARE = 0.6  # 第一下还不知道顶上、底下有多少不动的栏：滚少一点，保证接得上
FIRST_SHARE_PANE = 0.3  # 分栏的窗口（聊天）下面多半还有一大块输入框：第一下再少一点
CLOCK_MAX = 80  # 按钟点读一段时最多滚多少屏
TIMED_MAX = 150  # 按时间读（「这一周」）时最多滚多少屏：尽头是日期，不是屏数
NOT_OPEN = ("截长图读了，可这里没有一条带时间或者带名字的内容（只认出「{seen}」）：要读的那个聊天、列表多半还没打开。"
            "滚动没有用。在列表里找到它那一行点一下打开（刚才已经点过的，可能是它本来就开着、那一下把它关掉了），"
            "看到标题和内容了再读")


def next_distance(dist: float, shift: int | None, body: int, height: float, share: float = SHARE) -> float:
    """下一下滚多远（点）：这一下滚了 dist 点，拼图量出内容走了 shift 像素，滚动的那块高 body 像素。
    让下一下走 share 个 body；没接上（滚过头了）就少滚一些；一直在 [一成, 整块] 之间。"""
    low, high = height * 0.1, height
    if shift is None:
        return max(low, dist * 0.6)
    if shift <= 0 or body <= 0:
        return dist
    return max(low, min(high, dist * share * body / shift))
LONG_STILL = 1.5  # 滚完最多等这么久让画面停下来（图片、评论还在加载）


def last_clock(lines: list[str]) -> str:
    """读到的最后几个钟点里最早的那个：没读完时说读到了几点。钟点太少（不是按时间排的一列）是空。"""
    got = [t for line in lines for t in clocks(line)]
    return said_clock(min(got[-4:])) if len(got) >= 12 else ""


class LongReadTools:
    """LiveRunner 的一部分（mixin）：截长图读，画面上框出在截的那块、说截了几屏，读完存下长图。"""

    capture_dir: Path | None
    read_placed: Callable[[np.ndarray], list[tuple]] | None
    ocr: Any
    _read_text: Callable[[np.ndarray], str]
    _op: Callable[..., None]
    _check: Callable[[], None]
    _sleep: Callable[[float], None]
    _touch: Callable[[], None]
    _long_places: Callable[..., None]

    def _read_long(self, driver: Driver, *args: Any, **kw: Any) -> str:
        cue = ShotCue(kw.get("run"), self._op, driver)
        try:
            with ExitStack() as tall:
                return self._read_long_here(tall, driver, *args, cue=cue, **kw)
        finally:
            cue.cancel()  # 按过快门的不会再收一次；半路停下、出错的把框收起来

    def _read_long_here(self, tall: ExitStack, driver: Driver, viewed: dict, direction: str, target: str | None, step: Step,
                        start: Any = None, stop: Any = None, run: Run | None = None,
                        newest=None, clock: ClockSpan | None = None, more: bool = False, *, cue: ShotCue) -> str:
        """控件里读不到字的：一屏一屏滚着截图，拼成一张长图，再一次认完。中间不问模型。
        每下按看得见的高度滚（留一截重叠好拼），滚了多少照拼图量出来的修正下一下。
        给了范围：每屏只认新露出来的那一条，读的方向那头的标记一出现就停（往下读看结尾标记，往上读看开头标记）。
        只读滚轮落在的那一栏；按时间读聊天时先到最下面，从新的往旧的读。newest：只要某几天的，到哪天为止的标记。
        clock：只要这几个钟点的，跳过前面的、过了就停。more：从现在停着的地方接着读，读到的接在前面读过的后面。"""
        seen = dict(driver.elements())
        ref = next((r for r, t in seen.items() if target in (r, t)), None) if target else None
        by = getattr(driver, "scroll_by", None)
        height = view_of(driver, ref) if by is not None else 0.0
        pane = pane_of(driver, ref)
        style, labels, newest_end = LabelStyle(start, stop), [], False
        first = self._still(driver)
        timed = isinstance(stop if direction == "down" else start, OlderThan)
        if timed and self.read_placed is not None:
            labels = label_lines(self._strip_text(crop(first, pane), style).splitlines())  # 先看时间写在哪
        if timed and style.chat:
            tall.enter_context(stretched(driver))
            height, pane, first = view_of(driver, ref) if by is not None else 0.0, pane_of(driver, ref), self._still(driver)
            bottom = self._to_end(driver, "down", ref, height, first, pane, until=newest or (stop if direction == "up" else None),
                                  style=style)
            if direction == "down" and (bottom is first or label_order(
                    labels + label_lines(self._strip_text(crop(bottom, pane), style).splitlines())) != -1):
                direction, start, stop = "up", stop, newest  # 已经在最下面：聊天新的在下面（除非标签明写着反过来），往上读
            first, newest_end = bottom, direction == "up"
        long = Long(down=direction == "down", whole=pane is not None)
        from_start = True  # 按钟点读时，翻到要的那段开头了没有
        if clock is not None and not more:
            first, from_start = self._skip_to(driver, ref, height, first, pane, clock)
        # 只写了结尾（今天的读到「昨天」）：从最上面读起
        if direction == "down" and start is None and stop is not None and not more:
            first = self._to_end(driver, "up", ref, height, first, pane)
        view = rolling_box(driver, height, pane) if height > 0 else (0.0, 0.0, 1.0, 1.0)
        cue.frame(view)
        self._sleep(cue.pulling())
        long.add(crop(first, pane))
        if clock is not None:
            clock.passed(self._clock_text(crop(first, pane)))
        far = stop if direction == "down" else start  # 读到这个就到了这一段的尽头
        reached = far is not None and bool(far.search(self._strip_text(crop(first, pane), style)))
        dist = height * (FIRST_SHARE if pane is None else FIRST_SHARE_PANE) if height > 0 else 0.0
        most = TIMED_MAX if timed else CLOCK_MAX if clock is not None else LONG_MAX
        share, seen_screens = SHARE, 1.0
        pace = Pace(far.cutoff, far.now, most) if timed and style.chat and direction == "up" else None
        far_off = None  # 照现在的速度翻不到：大约还差多少屏
        stalls, ended = 0, False
        rates: list[float] = []
        joined, began, pace_log = 0, time.monotonic(), []
        for screens in range(1, most + 1):
            if reached or far_off:
                break
            self._check()
            at = time.monotonic()
            if by is not None and dist:
                by(direction, dist, ref)
            else:
                driver.scroll(direction, 5, ref)
            expect = round(dist * sorted(rates)[len(rates) // 2]) if dist and rates else None  # 滚了这么远，内容大概走这么多像素
            moved = time.monotonic()
            frame = self._still(driver)
            still = time.monotonic()
            got = long.add(crop(frame, pane), expect, force=not dist)
            joined = 0 if long.lost else joined + 1
            if joined >= CLEAN and share < SHARE:  # 又连着接上了几屏：步子放回来，不因为一次没接上就一直慢下去
                share, joined = min(SHARE, share / SHARE_CUT), 0
            went = "没接上" if long.lost else long.shift
            pace_log.append(f"{moved - at:.1f}+{still - moved:.1f}s {went}/{long.body}")
            if long.lost:
                share = max(SHARE_MIN, share * SHARE_CUT)
                got, dist = self._rejoin(driver, long, direction, ref, dist, pane, rates)
            if dist:
                if long.shift:
                    rates.append(long.shift / dist)  # 滚 1 点内容走几个像素：跳回某一条时按它换算
                dist = next_distance(dist, long.shift, long.body, height, share)
            if got:
                stalls = 0
                seen_screens += min(1.0, got / long.body) if long.body else 1.0
                cue.frame(view, seen_screens)
                if clock is not None and long.fresh is not None:
                    reached = clock.passed(self._clock_text(long.fresh))
                if far is not None and long.fresh is not None:
                    text = self._strip_text(long.fresh, style)
                    reached = bool(far.search(text))
                    far_off = None if pace is None or reached else pace.left(text, screens)
                continue
            stalls += 1
            if stalls >= 2:  # 滚了两次都没有新内容：到头了
                ended = True
                break
        log.warning("截长图读：%d 屏 %.0f 秒，每屏（划+等 走了/高）：%s",  # 只有这一级会留在日志里
                    len(pace_log), time.monotonic() - began, "，".join(pace_log))
        step.name = "截长图读到尾"
        img = long.image()
        if img is None:
            return "截长图读全部：没截到画面，换个地方看，或者照实说读不到"
        kept = self._keep_long(driver, img, cue, seen_screens)
        saved: dict[int, list[str]] = {}
        if self.read_placed is not None:  # 认字时连位置一起：每一条在哪记下来，之后能一下滚回去
            placed: list[tuple] = []
            posts: list[tuple] = []
            items = []
            for row in self.read_placed(img):
                t, y, h = row[:3]
                rows = [r.strip() for r in t.splitlines() if r.strip()]  # 一条几行：和只认字时一样一行一行交给模型
                if rows:  # 一条一条记下（第几行到第几行），show 的 read 积木原样放
                    items.append({**entry_of(row), "rows": (len(placed), len(placed) + len(rows))})
                if len(row) > 3 and row[3] and rows:  # 这一条有配图：记下它是第几行、在长图哪里
                    posts.append((len(placed), y, h, row[3]))
                placed += [(r, y + h * k / len(rows), h / len(rows)) for k, r in enumerate(rows)]
            lines = [t for t, _y, _h in placed]
            self._long_places(driver, long, img, placed, sorted(rates)[len(rates) // 2] if rates else None, target, pane)
            style.see(items)
            items = give_times(items)
            if posts:
                with suppress(OSError, ValueError):
                    saved = save_pics(Path(self.capture_dir or "user_data/captures"), img, posts, program_of(driver))
                lines = with_pics(lines, saved)
        else:
            lines = [x.strip() for x in self._read_text(img).splitlines() if x.strip()]
        if start is None and stop is None:
            keep_in_order(viewed, dated_lines(lines) if style.chat else lines)
        self._touch()
        if self.read_placed is not None and run is not None:
            run.page = None
            fresh = feed_items(items, lines, saved, bounds(lines, start, stop)[:2] if start or stop else None, (start, stop))
            run.feed = [*run.feed, *(f for f in fresh if f not in run.feed)] if more else fresh
        note = pics_note(saved, len(run.feed) if run else 0) + kept
        if not lines:
            return "截长图读全部：什么字也没认出来。可能这一块是图片或视频，换个地方看，或者照实说读不到"
        if timed and self.read_placed is not None and not any(it.get("who") or it.get("time") for it in items):
            return NOT_OPEN.format(seen="、".join(lines)[:40])
        gaps = f"，有 {long.gaps} 处没接上，那里可能漏了或重了几行" if long.gaps else ""
        upto = last_clock(lines)
        again = (f"。{f'读到了 {upto} 左右；' if upto else ''}要接着往下读：read_all 写 more: true（程序从停下的地方接着读，"
                 "不要自己划），回答时照实说只看了这些")
        if clock is not None:
            whole = reached or ended
            if long.gaps:
                gaps += "，回答时照实说可能漏了几条"
            how = ("开头没翻到，前面还有没读的，不能说读全了，回答时照实说" if not from_start else
                   f"滚了 {most} 屏还没读完") if not (whole and from_start) else "这一段读完了" if long.gaps else "这一段读全了"
            return (f"截长图读 {clock.pattern} 这一段（{how}，"
                    f"{COUNT_NOTE.format(n=len(lines))}{gaps}）：内容在「这件事里看过的内容」里，两头多带了几条挨着的，"
                    f"按钟点挑{both_ends(lines)}{'' if whole else again}{note}"
                    f"。{ranked_rows.told(run, clock)}字是从画面上认出来的，数字拿不准就照实说")
        if start is not None or stop is not None:
            part, a_ok, b_ok = between(lines, start, stop)
            part = dated_lines(part) if style.chat else part  # 是几号、星期几由程序算好，不让模型猜
            keep_in_order(viewed, part)
            here = direction == "down"  # 往下读：从现在这里读起，开头就是这里
            # 往上读是从最下面（最新的）读起的：后面没有别的了，结尾就是这里
            from_newest = newest_end or not timed  # 按时间往上读，却不是从最新的那头开始的：下面还有没看到的
            report = range_report(part, start, stop, a_ok or (start is None and (ended or here)),
                                  b_ok or (stop is None if here else from_newest), long.gaps,
                                  len(run.feed) if run and run.feed else None, bottom=ended and here)
            if far_off:
                report += "。" + BY_DATE.format(left=far_off)
            elif not reached and not ended:
                report += f"。滚了 {most} 屏还没翻到那么早，前面还有没读到的，回答时照实说"
            return "截长图" + report + note + "。字是从画面上认出来的，数字、人名拿不准就照实说"
        if long.unsure:  # 一样的内容刷了好几屏：从画面上分不出滚了多少
            gaps += f"，有 {long.unsure} 处内容重复、接得拿不准，一共多少条可能不准（内容本身没漏）"
        if gaps:
            gaps += "。回答时照实说可能漏了几条，不能说全部看完了"
        if not ended:
            return (f"截长图读全部：滚了 {LONG_MAX} 屏还没到头，先读到这里（{COUNT_NOTE.format(n=len(lines))}{gaps}）。"
                    "读到的在「这件事里看过的内容」里" + again + note)
        return (f"截长图读全部（{END_MARK}，{COUNT_NOTE.format(n=len(lines))}{gaps}）："
                f"看过的内容都在「这件事里看过的内容」里（按页面从上到下排），照着回答{both_ends(lines)}{note}。{ranked_rows.told(run)}"
                "字是从画面上认出来的，数字、人名拿不准就照实说")

    def _rejoin(self, driver: Driver, long: Long, direction: str, ref: str | None, dist: float,
                pane: tuple[float, float] | None, rates: list[float]) -> tuple[int, float]:
        """这一屏和上一屏接不上（滚过头了）：滚回去一截重截，还不行才硬接。返回（新露出多少行, 一共滚了多少点）。"""
        by = getattr(driver, "scroll_by")  # noqa: B009 - 没有它的程序不会走到这里
        got = 0
        for _ in range(RETRIES):
            self._check()
            by("up" if direction == "down" else "down", dist * BACK, ref)
            dist *= 1 - BACK
            expect = round(dist * sorted(rates)[len(rates) // 2]) if rates else None
            got = long.add(crop(self._still(driver), pane), expect, force=False)
            if not long.lost:
                return got, dist
        return long.add(crop(self._still(driver), pane)), dist

    def _skip_to(self, driver: Driver, ref: str | None, height: float, shot: np.ndarray,
                 pane: tuple[float, float] | None, clock: ClockSpan) -> tuple[np.ndarray, bool]:
        """跳到要的那个钟点开头的地方（clock_jump）。返回（停在的那一屏, 是不是真到了开头）。"""
        if getattr(driver, "scroll_by", None) is None or not height or clock.start is None or self.read_placed is None:
            return shot, clock.start is None
        sight = _ShotSight(self, driver, ref, height, shot, pane)
        found = seek(sight, clock, SHARE, self._check)
        return sight.shot, found

    def _keep_long(self, driver: Driver, img: np.ndarray, cue: ShotCue, screens: float) -> str:
        """长图存进图片库，按下快门：飞到角上的小图画的就是它。存不下不影响读。返回告诉模型的话。"""
        if screens <= 1.0:
            return ""
        from cyber_worker.automation.agent.tools.screenshot import png
        try:
            rel = captures.save(Path(self.capture_dir or "user_data/captures"), png(img), ".png", "capture",
                                where=getattr(driver, "app_name", lambda: "")(), long=True)
        except (OSError, ValueError, LiveError):
            return ""
        if cue.box is not None:
            cue.shutter(cue.box, rel)
        return f"。读的这张长图存好了，截图编号 {rel}（用户要看长图才给）"

    @staticmethod
    def _same(a: np.ndarray, b: np.ndarray, pane: tuple[float, float] | None) -> bool:
        a, b = crop(a, pane), crop(b, pane)
        return a.shape == b.shape and float(np.abs(a.astype(np.int16) - b).mean()) < SAME_SCREEN

    def _clock_text(self, strip: np.ndarray) -> str:
        """这一条里的字，照画面上的一行一行，不整理成一条条：只有一屏时，一列车次会被当成聊天整理，钟点就乱了、丢了。"""
        if self.ocr is None:
            return self._strip_text(strip, LabelStyle())
        return "\n".join(" ".join(b.text for b in row) for row in text_rows(self.ocr(strip)))

    def _strip_text(self, strip: np.ndarray, style: LabelStyle) -> str:
        """认这一条里的字（一行一行），顺便看时间写在哪。"""
        if self.read_placed is None:
            return self._read_text(strip)
        got = self.read_placed(strip)
        style.see([entry_of(g) for g in got])
        return "\n".join(g[0] for g in got)

    def _to_end(self, driver: Driver, way: str, ref: str | None, height: float, shot: np.ndarray,
                pane: tuple[float, float] | None = None, until=None, style: LabelStyle | None = None,
                tries: int = 1) -> np.ndarray:
        """往 way 那头翻到画面不再变，返回最后那一屏；本来就在那一头，返回的就是传进来的 shot。
        until：看到这个标记就停（已经跳到要的那几天了，不用回到最新的）。tries：连着几下没动才算到头。"""
        by, still = getattr(driver, "scroll_by", None), 0
        for _ in range(LONG_MAX):
            self._check()
            if until is not None and style is not None and until.search(self._strip_text(crop(shot, pane), style)):
                return shot
            if by is not None and height:
                by(way, height, ref)
            else:
                driver.scroll(way, 5, ref)
            again = self._still(driver)
            if self._same(again, shot, pane):
                still += 1
                if still >= tries:
                    return shot
                continue
            shot, still = again, 0
        return shot

    def _still(self, driver: Driver) -> np.ndarray:
        """等画面停下来再截：连着两张一样才算（刚滚完还在动、图片还在加载）；只有一小块一直在变（动图）的，
        连着两次都这样就算停了。等满了就用最后一张。"""
        calm = 0
        shot = driver.capture()
        left = LONG_STILL
        while left > 0:
            self._sleep(SETTLE_POLL)
            left -= SETTLE_POLL
            again = driver.capture()
            if again.shape == shot.shape:
                moved = float((np.abs(again.astype(np.int16) - shot).max(axis=-1) > 8).mean()) if again.ndim == 3 else 1.0
                calm = calm + 1 if moved < MOVING else 0
                if calm >= 2 or np.array_equal(again, shot):
                    return again
            shot = again
        return shot


class _ShotSight:
    """从截图里看这一列（clock_jump.Sight）：每跳一次等画面停下来再认字，不拼也不记。"""

    def __init__(self, reader: LongReadTools, driver: Driver, ref: str | None, height: float, shot: np.ndarray,
                 pane: tuple[float, float] | None) -> None:
        self.reader, self.driver, self.ref, self.height, self.shot, self.pane = reader, driver, ref, height, shot, pane

    def text(self) -> str:
        return self.reader._clock_text(crop(self.shot, self.pane))

    def move(self, way: str, screens: float) -> bool:
        by = getattr(self.driver, "scroll_by")  # noqa: B009 - 没有它的程序不会走到这里
        jump = by if screens <= 1.0 else getattr(self.driver, "fling_by", None) or by  # 跳着找不用滚得准，快甩快得多
        jump(way, self.height * screens, self.ref)
        again = self.reader._still(self.driver)
        if self.reader._same(again, self.shot, self.pane):
            return False
        self.shot = again
        return True

    def top(self) -> None:
        self.shot = self.reader._to_end(self.driver, "up", self.ref, self.height, self.shot, self.pane, tries=2)
