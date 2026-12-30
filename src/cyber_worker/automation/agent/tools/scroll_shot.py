"""滚动截图（scrolling screenshot）：screenshot 写了 long，或者要截的那一项比一屏还高时，边滚边截、合成一张长图存进图片库。

从哪截到哪：start / end 写画面上的字；whole 从最上面截起；都不写就从现在这里往下截到底。
成品像一个很高的窗口：顶栏、全部内容、底下的输入框都在。没接上的先滚回去一点重截，
还不行才硬接、说清楚有几处。截完滚回原来的地方。拼图在 vision/scroll_capture。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.shot_cue import Box, ShotCue
from cyber_worker.automation.agent.tools import console, console_shot
from cyber_worker.automation.agent.tools.console_shot import SHOT_SHORT
from cyber_worker.automation.agent.tools.look import page_frame
from cyber_worker.automation.agent.tools.places import view_of
from cyber_worker.automation.agent.tools.read_pane import crop, pane_of
from cyber_worker.automation.agent.tools.shot_fit import MARGIN, block_rows, content_columns, cut, pane_columns
from cyber_worker.automation.media import captures
from cyber_worker.automation.vision.longshot import MIN_NEW, fixed_edges, gray, scrolled
from cyber_worker.automation.vision.scroll_capture import STEPS, ScrollCapture
from cyber_worker.engine.planner.checks import squeeze

REST_MIN = 40         # 点：最后剩这么一点就并进这一下，太短的一下拼不准
REST_ONCE = 0.6       # 一下最多滚小框的这么高
LIFT = 0.2            # 开头那行挪到可视区从上往下这么多的地方
PROBE = 0.2           # 先滚这么多屏，看是哪一块在动
INNER = 0.8           # 滚一下只有这么宽、这么高以内的一块在变：网页里自己能滚的小框（聊天框、代码框）
CHANGED = 10          # 两屏差这么多才算变了
BAR_WIDE = 20         # 滚动条在最右边这么多点以内
SCREENS_MAX = 80      # 最多滚多少下：再长的先给截到的，照实说没到头
SEEK_MAX = 80         # 找开头那句时最多往上翻多少屏
EDGE = 0.12           # 找到的那句离上沿不到窗口高的这么多：再往上滚一截
SEEK_STEP = 0.7       # 往上找时每下滚可见高度的这么多：留一截重叠，量得出滚了多少
RETRIES = 2           # 没接上时滚回去重截几次
BACK = 0.6            # 重截前滚回去这一下的这么多
FIRST = 0.25          # 第一下还不知道有多少不动的栏：滚少一点
ALIKE = 0.85          # 整行的字有这么像就算同一行（认字会错几个），取最像的
ALIKE_MIN = 12        # 太短的不比像不像
WORDS_KEEP = 10       # 找 start / end 时整句对不上就只比开头这么多字（认字会错几个）
PAD = 16              # 裁的时候上下各多留这么多点：气泡的边、圆角在字外面
AT_END = 0.985        # 滚动条过了这里才算到底
STALLS = 2            # 滚了这么多次都没动：看是不是到底了
PUSHES = 3            # 没到底却滚不动：换翻页的办法再试几次
TALL = 0.9            # 一项比看得见的高度的这么多还高：一屏截不全


@dataclass
class Span:
    """要截的是内容的第几行到第几行（像素）；None = 没说，到头为止。"""
    start: int | None = None
    end: int | None = None
    left: Callable[[], float] | None = None  # 小框里下面还有多少没露出来（点）；页面说不出是 None
    inner: tuple[int, int, int, int] | None = None  # 在滚的只是网页里的一个小框：它的左、上、右、下（像素）
    bare: bool = False  # 小框的范围里已经没有滚动条了


def changed_box(a: np.ndarray, b: np.ndarray) -> tuple[int, int, int, int] | None:
    """两屏之间在变的那一块：左、上、右、下（像素）；没变是 None。"""
    diff = np.abs(gray(a) - gray(b)) > CHANGED
    rows, cols = np.flatnonzero(diff.any(axis=1)), np.flatnonzero(diff.any(axis=0))
    return (int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1) if len(rows) else None


def rolling_box(driver, height: float, pane: tuple[float, float] | None) -> Box:
    """在滚的那一块占窗口的哪里（0–1 的 左、上、右、下）：顶栏不算。"""
    top = max(0.0, 1 - height / driver.geometry().height)
    return (pane[0], top, pane[1], 1.0) if pane is not None else (0.0, top, 1.0, 1.0)


def height_of(box: tuple[int, int, int, int] | None) -> int:
    return box[3] - box[1] if box is not None else 0


def find_words(rows: list[tuple], words: str) -> tuple[int, int] | None:
    """画面上哪一条里有这句话：回它的上下边（像素）。整句找不到就找最像的一行，再不行才比开头几个字。"""
    want = squeeze(words)
    texts = [squeeze(str(row[0])) for row in rows]
    at = None
    if re.fullmatch(r"第?\d+", want):  # 只写了序号：单独那一格、一行开头的才是。型号、金额里的「20」不算，没有就是没有
        at = next((i for i, t in enumerate(texts) if t == want), None)
        if at is None:
            at = next((i for i, row in enumerate(rows) if re.match(rf"\s*{want}(?![\d.])", str(row[0]))), None)
        return None if at is None else (round(rows[at][1]), round(rows[at][1] + rows[at][2]))
    if at is None:
        at = next((i for i, t in enumerate(texts) if want and want in t), None)
    if at is None and len(want) >= ALIKE_MIN:
        numbers = re.findall(r"\d+", want)  # 「第 05 条」和「第 40 条」只差数字：数字不一样就不是同一行
        alike = [SequenceMatcher(None, want, t, autojunk=False).ratio() if re.findall(r"\d+", t) == numbers else 0.0
                 for t in texts]
        best = max(range(len(alike)), key=alike.__getitem__, default=None)
        at = best if best is not None and alike[best] >= ALIKE else None
    if at is None:
        at = next((i for i, t in enumerate(texts) if want and want[:WORDS_KEEP] in t), None)
    return None if at is None else (round(rows[at][1]), round(rows[at][1] + rows[at][2]))


def whole_lines(boxes: list) -> list[tuple]:
    """认字按空隙把一行拆成了几格（表格、命令输出）：同一行的从左到右拼回一整行。"""
    lines: list[list] = []
    for b in sorted(boxes, key=lambda b: b.y + b.h / 2):
        last = lines[-1] if lines else None
        if last and abs((b.y + b.h / 2) - (last[0].y + last[0].h / 2)) < min(b.h, last[0].h) / 2:
            last.append(b)
        else:
            lines.append([b])
    return [(" ".join(b.text for b in sorted(line, key=lambda b: b.x)), min(b.y for b in line),
             max(b.y + b.h for b in line) - min(b.y for b in line)) for line in lines if len(line) > 1]


def went_up(before: np.ndarray, after: np.ndarray) -> int | None:
    """往上滚了多少行（像素）；没动是 0，对不上是 None。"""
    if before.shape != after.shape:
        return None
    a, b = gray(before), gray(after)
    head, foot = fixed_edges(a, b)
    if head + foot + MIN_NEW >= len(a):
        return 0
    got = scrolled(a[head:len(a) - foot], b[head:len(b) - foot], False)
    return got[0] if got is not None else None


class ScrollShotTools:
    """LiveRunner 的一部分（mixin）：滚着截一张长图。"""
    # 用到的 LiveRunner 别的部分（只声明类型）
    capture_dir: Path | None
    read_placed: Callable[[np.ndarray], list[tuple]] | None
    ocr_engine: Any
    _still: Callable[..., np.ndarray]
    _to_end: Callable[..., np.ndarray]
    _check: Callable[[], None]
    _sleep: Callable[[float], None]
    _touch: Callable[[], None]

    def _scroll_shot(self, driver, args: dict[str, Any], label: str, cue: ShotCue | None = None) -> tuple[str, int, int, str]:
        """回（截图编号, 宽, 高, 要告诉模型的话）。"""
        ref, start, end = (str(args.get(k) or "").strip() for k in ("target", "start", "end"))
        if console.active(driver):
            return self._console_shot(driver, start, end, label, cue)
        if (start or end) and self.read_placed is None:
            raise LiveError("这里认不了字，没法按 start / end 找从哪截到哪")
        where = getattr(driver, "scroll_fraction", None)
        was = None
        if where is not None:
            with suppress(LiveError):
                was = where("down")
        moved = [0.0]  # 一共往下滚了多少点（往上是负的）：没有滚动条时按它滚回去
        rewind: list[Callable[[], None]] = []  # 小框滚回原来的地方：整页的滚动条管不到它
        from cyber_worker.automation.agent.tools.screenshot import png
        name = getattr(driver, "app_name", lambda: "")()
        try:
            img, note, rolled = self._capture_long(driver, ref or None, start, end, bool(args.get("whole")), moved, rewind, cue)
            rel = captures.save(Path(self.capture_dir or "user_data/captures"), png(img), ".png", "capture",
                                where=" · ".join(x for x in (name, label) if x), long=rolled)
            if cue is not None and cue.box is not None:  # 存好了才按快门：飞到角上的小图画的就是这张
                cue.shutter(cue.box, rel if rolled else "")
                self._sleep(cue.landing())
        finally:  # 按过快门、小图落好了才滚回去
            for back in rewind:
                with suppress(LiveError):
                    back()
            self._scroll_back(driver, ref or None, was, moved[0])
        return rel, img.shape[1], img.shape[0], note

    def _console_shot(self, driver, start: str, end: str, label: str, cue: ShotCue | None) -> tuple[str, int, int, str]:
        from cyber_worker.automation.agent.tools.screenshot import png
        if cue is not None:
            cue.frame((0.0, 0.0, 1.0, 1.0))
            self._sleep(cue.pulling())
        img, note = console_shot.capture(self, driver, start, end)
        name = getattr(driver, "app_name", lambda: "")()
        rel = captures.save(Path(self.capture_dir or "user_data/captures"), png(img), ".png", "capture",
                            where=" · ".join(x for x in (name, label) if x), long=True)
        if cue is not None and cue.box is not None:
            cue.shutter(cue.box, rel)
            self._sleep(cue.landing())
        return rel, img.shape[1], img.shape[0], note

    def _capture_long(self, driver, ref: str | None, start: str, end: str, whole: bool,
                      moved: list[float], rewind: list[Callable[[], None]],
                      cue: ShotCue | None = None) -> tuple[np.ndarray, str, bool]:
        height, pane = view_of(driver, ref), pane_of(driver, ref)
        if height <= 0:
            raise LiveError("看不出这里能滚多高，截不了长图")
        view = rolling_box(driver, height, pane)
        shot = self._still(driver)
        span, columns = Span(), None
        if start:
            shot, span.start = self._seek_start(driver, ref, start, end, height, pane, shot, moved)
        elif whole:
            shot = self._to_end(driver, "up", ref, height, shot, pane)
        elif ref:  # 一整项：从它的顶上截到它的底下，左右也按它的边
            shot, span.start, span.end, columns = self._seek_item(driver, ref, height, moved)
            pane = None
        k, geo, web = shot.shape[1] / driver.geometry().width, driver.geometry(), page_frame(driver)
        if web is not None and start and not ref and pane is None:  # 从哪截起就对着哪滚：它在小框里时滚的才是小框
            driver.wheel_at = self._under(shot, start, span.start, geo, k)
        began = moved[0]
        if web is not None and pane is None and columns is None:
            shot, span = self._find_inner(driver, height, shot, span, start, k)
            if start and end and span.inner is None:
                shot = self._lift(driver, height, shot, span, start, end, k, moved)
        cap = ScrollCapture()
        cap.add(crop(shot, pane))
        if end and span.end is None:
            span.end = self._end_row(cap, crop(shot, pane), end, span.start)
        # 要的几行都在这一屏里：不用滚，只截这几行
        here = web is not None and columns is None and span.start is not None and span.end is not None and span.end < len(shot)
        if span.inner is not None:
            self._only_inner(driver, cap, span.inner, shot)
            x0, y0, x1, y1 = span.inner
            view = (x0 / shot.shape[1], y0 / len(shot), x1 / shot.shape[1], y1 / len(shot))
        pad = round((MARGIN if web is not None else PAD) * k)
        bar = round(BAR_WIDE * k) if web is not None and not span.bare else 0
        fitted = web is not None and columns is None and span.start is not None and (here or span.inner is None)
        if fitted:  # 先定宽高：上下照要的那几行，左右照这几行里的内容，四边留一点
            assert span.start is not None
            H, W = shot.shape[:2]
            x0, x1, y0, y1 = round(view[0] * W), round(view[2] * W), round(view[1] * H), round(view[3] * H)
            last = span.end - y0 if here and span.end is not None else None
            up, down = block_rows(shot[y0:y1, x0:x1], span.start - y0, last, k, bar)
            y0, y1 = max(y0, y0 + (up or 0)), y1 if down is None else min(y1, y0 + down)
            a, b = content_columns(shot[y0:y1, x0:x1], k, bar)
            view = ((x0 + a) / W, (y0 if here else view[1] * H) / H, (x0 + b) / W, y1 / H)
        if cue is not None:  # 翻到了、认准了是哪一块才框：框住的就是要截的
            cue.frame(view)
            self._sleep(cue.pulling())
        if span.inner is not None and not here:
            rewind.append(partial(self._rewind_inner, driver, getattr(driver, "wheel_at", None), began, moved))
        try:
            short = "" if here else self._roll(driver, ref, height, pane, cap, end, span, moved,
                                               (lambda n: cue.frame(view, n)) if cue is not None else None, first=shot)
        finally:
            if web is not None:
                driver.wheel_at = None
        if here:
            return cut(shot, view).copy(), self._long_note(cap, end, span, short), False
        top = None if span.start is None else span.start - pad
        bottom = None if span.end is None else span.end + pad
        if web is not None and columns is None:
            top, bottom = self._whole_blocks(cap, span, k, bar)
        # 顶栏、输入框都留着；单截一项、一个小框、网页里的一段时只要它自己
        img = cap.image(top, bottom, bars=columns is None and span.inner is None and not fitted, bar_wide=bar)
        if img is None:
            raise LiveError("什么也没截到")
        if fitted:
            a, b = content_columns(img, k, bar)
            img = img[:, a:b]
        elif web is not None and columns is None and span.inner is None:  # 网页只留网页：标签栏、地址栏不要
            img = img[min(max(0, round((web[1] - geo.y) * k)), len(img) - 1):]
        if columns is not None and cap.span is None:
            img = img[:, columns[0]:columns[1]]
        elif columns is not None and cap.span is not None:
            img = img[:, max(0, columns[0] - cap.span[0]):max(1, columns[1] - cap.span[0])]
        return img, self._long_note(cap, end, span, short), len(cap) > 1  # 只有一屏的不算长截图

    @staticmethod
    def _whole_blocks(cap: ScrollCapture, span: Span, k: float, bar: int) -> tuple[int | None, int | None]:
        """从第几行截到第几行：字外面的气泡、色块要整个的，再留一点边。"""
        first = cap.edges[0] if len(cap) > 1 else 0
        img = cap.image(bars=False, bar_wide=bar)
        if img is None:
            return span.start, span.end
        a, b = (None if v is None else min(max(0, v - first), len(img)) for v in (span.start, span.end))
        top, bottom = block_rows(img, a, b, k, bar)
        return None if top is None else top + first, None if bottom is None else bottom + first

    def _rewind_inner(self, driver, wheel_at, began: float, moved: list[float]) -> None:
        """小框滚回截之前的地方。"""
        if abs(moved[0] - began) < 1:
            return
        driver.wheel_at = wheel_at
        try:
            self._roll_by(driver, "up" if moved[0] > began else "down", abs(moved[0] - began), None, moved)
        finally:
            driver.wheel_at = None

    def _roll(self, driver, ref: str | None, height: float, pane, cap: ScrollCapture, end: str, span: Span,
              moved: list[float], told: Callable[[float], None] | None = None, *,
              first: np.ndarray) -> str:
        """一下一下往下滚着截，到头或者过了要的结尾就停。截全了回空的，没截全回为什么。told：截到第几屏了。
        first：滚之前的那一屏，截小框时拿它看外面有没有跟着动。"""
        began = moved[0]
        page_at = self._page_at(driver) if span.inner is not None else None
        rates: list[float] = []  # 滚 1 点内容走几个像素
        stalls, push = 0, False  # push：按距离滚不动、又没到底，改用翻页键、滚轮
        for k in range(SCREENS_MAX):
            head = cap.edges[0]
            # 结尾到了画面中间以上才停：最底下可能正被悬浮按钮挡着，再滚一点别的屏就看得到
            if span.end is not None and span.end <= cap.tops[-1] + head + (cap.body or height) / 2:
                return ""
            self._check()
            rate = sorted(rates)[len(rates) // 2] if rates else None
            dist = STEPS[k % len(STEPS)] * cap.body / rate if rate else height * FIRST
            if span.left is not None:  # 小框里只滚还剩的那么多：滚过头，剩下的会传给外面的整页
                rest = span.left()
                if rest < MIN_NEW:
                    return ""
                if rest < dist + REST_MIN:
                    dist = rest if rest <= height_of(span.inner) * REST_ONCE / (rate or 1) else rest / 2
            push = push or stalls >= STALLS
            if push:
                driver.scroll("down", 2, ref)
                moved[0] += dist
            else:
                self._roll_by(driver, "down", dist, ref, moved)
            frame = crop(self._still(driver), pane)
            if span.inner is not None:
                box = changed_box(first, frame)
                if box is not None and self._outside(box, span.inner):
                    # 小框到底了，剩下的滚动传给了整页：整页放回原位，这时小框正好停在最底下，收下这一屏就齐了
                    frame = self._page_back(driver, page_at)
                    box = changed_box(first, frame)
                    if box is not None and not self._outside(box, span.inner):
                        cap.add(frame)
                        if end and span.end is None:
                            span.end = self._end_row(cap, frame, end, span.start)
                    return ""
                first = frame
            got = cap.add(frame, round(dist * rate) if rate and not push else None)
            for _ in range(RETRIES):
                if got != "lost":
                    break
                self._roll_by(driver, "up", dist * BACK, ref, moved)
                dist *= 1 - BACK
                frame = crop(self._still(driver), pane)
                got = cap.add(frame, round(dist * rate) if rate else None)
            if got == "lost":
                got = cap.add(frame, force=True)
            if got == "still":
                moved[0] -= dist  # 没滚动，不算
                stalls += 1
                if stalls >= STALLS and (span.inner is not None or self._at_end(driver, ref)):
                    return ""
                if stalls >= STALLS + PUSHES:
                    return "下面还有，可是滚不动了，只截到这里"
                continue
            stalls = 0
            if cap.shift and rate:  # 快到底时滚不了那么远：按量出来的算
                moved[0] += cap.shift / rate - dist
            if cap.shift:
                rates.append(cap.shift / dist)
            if told is not None:
                told(1 + max(0.0, moved[0] - began) / height)
            if end and span.end is None:
                span.end = self._end_row(cap, frame, end, span.start)
        return f"滚了 {SCREENS_MAX} 下还没到头，只截到这里"

    @staticmethod
    def _is_inner(driver, box: tuple[int, int, int, int], before: np.ndarray, frame: np.ndarray) -> bool:
        """在变的那块比网页小得多，里面的内容真的往上走了（不是动图在动）：滚的是里面的小框。"""
        page, k = page_frame(driver), frame.shape[1] / driver.geometry().width
        if page is None or box[2] - box[0] >= INNER * page[2] * k or box[3] - box[1] >= INNER * page[3] * k:
            return False
        x0, y0, x1, y1 = box
        if y1 - y0 <= MIN_NEW * 2:
            return False
        got = scrolled(gray(before[y0:y1, x0:x1]), gray(frame[y0:y1, x0:x1]), True)
        return got is not None and got[0] >= MIN_NEW

    @staticmethod
    def _outside(box: tuple[int, int, int, int], inner: tuple[int, int, int, int]) -> bool:
        """小框外面也变了：是整页在动。"""
        far = (inner[3] - inner[1]) * 0.1
        return box[1] < inner[1] - far or box[3] > inner[3] + far

    def _lift(self, driver, height: float, shot: np.ndarray, span: Span, start: str, end: str, k: float,
              moved: list[float]) -> np.ndarray:
        """开头找到了、结尾还在画面下面：把开头挪到靠上的地方（让开网页的顶栏），十几行的就一屏放得下，不用滚着拼。"""
        rows = self._rows(shot)
        if span.start is None or find_words([r for r in rows if r[1] + r[2] > span.start], end) is not None:
            return shot
        far = span.start - (len(shot) - height * k) - LIFT * height * k
        if far <= PAD * k:
            return shot
        self._roll_by(driver, "down", far / k, None, moved)
        again = self._still(driver)
        hit = find_words(self._rows(again), start)
        if hit is None:  # 挪过头了：放回去，照样滚着截
            self._roll_by(driver, "up", far / k, None, moved)
            return self._still(driver)
        span.start = hit[0]
        return again

    def _find_inner(self, driver, height: float, shot: np.ndarray, span: Span, start: str,
                    k: float) -> tuple[np.ndarray, Span]:
        """网页：先轻轻滚一下看是哪一块在动，再滚回来。要的在小框里就记下小框；要的是整页却滚到了小框，就改对着页边滚。
        回滚回来以后的那一屏，开头那句在第几行也跟着改。"""
        items = driver.page_items() if hasattr(driver, "page_items") else []
        self._roll_by(driver, "down", height * PROBE, None, [0.0])
        after = self._still(driver)
        box = changed_box(shot, after)
        if box is None:
            driver.wheel_at = None
            return shot, span
        inner = self._is_inner(driver, box, shot, after)
        if inner and start and items and (bottom := driver.bottom_of_moved(items)) is not None:
            edge = driver.geometry().y + box[3] / k

            def left() -> float:
                at = bottom()
                return at - edge if at is not None else 0.0
            span.left = left
        if inner and start:  # 先定宽高：只到滚动条左边、框的边以内
            x0, x1, span.bare = pane_columns(shot, box, np.abs(gray(after) - gray(shot)) > CHANGED, round(BAR_WIDE * k), k)
        went = went_up(after[box[1]:box[3], box[0]:box[2]], shot[box[1]:box[3], box[0]:box[2]])
        self._roll_by(driver, "up", went / k if went else height * PROBE, None, [0.0])
        shot = self._still(driver)
        if start and span.start is not None:
            hit = find_words(self._rows(shot), start)
            span.start = hit[0] if hit is not None else span.start
        if inner and start:
            span.inner = (x0, box[1], x1, box[3])
        elif inner:
            self._aim_at_margin(driver)
        else:
            driver.wheel_at = None  # 滚的是整页：照平常的地方滚，免得路过别的小框时陷进去
        return shot, span

    @staticmethod
    def _only_inner(driver, cap: ScrollCapture, box: tuple[int, int, int, int], frame: np.ndarray) -> None:
        """往后只截小框这几列，滚轮一直对着它的正中。"""
        geo, k = driver.geometry(), frame.shape[1] / driver.geometry().width
        cap.only((box[0], box[2]))
        driver.wheel_at = (geo.x + (box[0] + box[2]) / 2 / k, geo.y + (box[1] + box[3]) / 2 / k)

    @staticmethod
    def _page_at(driver) -> float | None:
        """整页的滚动条在哪（0–1）；没有是 None。"""
        where = getattr(driver, "scroll_fraction", None)
        try:
            return where("down") if where is not None else None
        except LiveError:
            return None

    def _page_back(self, driver, at: float | None) -> np.ndarray:
        """整页的滚动条放回 at，小框里滚到哪不动。回放好以后的那一屏。"""
        to = getattr(driver, "scroll_to", None)
        if at is not None and to is not None:
            with suppress(LiveError):
                to("down", at)
        return self._still(driver)

    @staticmethod
    def _aim_at_margin(driver) -> None:
        page = page_frame(driver)
        if page is not None:
            driver.wheel_at = (page[0] + PAD / 2, page[1] + page[3] / 2)

    def _under(self, shot: np.ndarray, start: str, row: int | None, geo, k: float) -> tuple[float, float] | None:
        """开头那句在屏幕上的位置（点），往下挪一点：标题写在框外面时，下面就是框。认不出它的左右就不管。"""
        engine = getattr(self, "ocr_engine", None)
        near = [b for b in (engine.read(shot) if engine else []) if row is not None and abs(b.y - row) <= b.h]
        if not near:
            return None
        b = max(near, key=lambda b: SequenceMatcher(None, squeeze(start), squeeze(b.text), autojunk=False).ratio())
        return geo.x + (b.x + b.w / 2) / k, geo.y + (b.y + b.h) / k + PAD * 3

    @staticmethod
    def _at_end(driver, ref: str | None) -> bool:
        """滚不动了是不是因为到底了：看滚动条；没有滚动条就当到底了。"""
        where = getattr(driver, "scroll_fraction", None)
        try:
            at = where("down", ref) if where is not None else None
        except LiveError:
            at = None
        return at is None or at >= AT_END

    @staticmethod
    def _roll_by(driver, way: str, dist: float, ref: str | None, moved: list[float]) -> None:
        by = getattr(driver, "scroll_by", None)
        if by is not None:
            by(way, dist, ref)
        else:
            driver.scroll(way, 2, ref)
        moved[0] += dist if way == "down" else -dist

    def _rows(self, frame: np.ndarray) -> list[tuple]:
        """画面上的字和位置：先是整理成一条条的，再接上原样的一行行。网页会被当成聊天整理、正文的字丢掉，那时靠后面这份。"""
        rows = list(self.read_placed(frame)) if self.read_placed is not None else []
        engine = getattr(self, "ocr_engine", None)
        boxes = engine.read(frame) if engine else []
        return rows + [(b.text, b.y, b.h) for b in boxes] + whole_lines(boxes)

    def _end_row(self, cap: ScrollCapture, frame: np.ndarray, end: str, start: int | None) -> int | None:
        """结尾那句在内容的第几行（下边）；还没看到是 None。在开头上面的不算。"""
        rows = [r for r in self._rows(frame) if start is None or cap.tops[-1] + r[1] + r[2] > start]
        self._touch()
        hit = find_words(rows, end)
        return None if hit is None else cap.tops[-1] + hit[1]

    def _seek_start(self, driver, ref: str | None, start: str, end: str, height: float, pane, shot: np.ndarray,
                    moved: list[float]) -> tuple[np.ndarray, int]:
        """开头那句不在画面上：往上翻着找（聊天里要的多半在上面），到顶还没有就往下找。回找到时的那一屏和它在第几行。
        同一句话说过好几遍时靠结尾认是哪一次：往上翻的路上先见到结尾那句，再碰到的开头才是和它一对的；
        一路没见到结尾（结尾在开始的地方下面），就用最先碰到的那个。"""
        geo = driver.geometry()
        k = shot.shape[1] / geo.width
        top = (geo.height - height) * k + EDGE * len(shot)  # 比这还靠上：贴着上沿，可能切掉了半句
        show = getattr(driver, "show_text", None)
        if show is not None and ref is None and find_words(self._rows(crop(shot, pane)), start) is None:
            with suppress(LiveError):  # 网页：让页面自己把那一条露出来，藏在小框里的也行；不拿滚轮在外面找
                if show(start):
                    shot = self._still(driver)
        passed, at_top = not end, False
        nearest: float | None = None  # 路上最先碰到的、还没见到结尾的那个在哪
        for i in range(SEEK_MAX):
            rows = self._rows(crop(shot, pane))
            self._touch()
            tail = find_words(rows, end) if end else None
            if tail is not None:  # 结尾就在这一屏：只有它上面的开头才和它是一对
                passed, rows = True, [r for r in rows if r[1] < tail[1]]
            hit = find_words(rows, start)
            if hit is not None and not passed and i and nearest is None:
                nearest = moved[0]
            hit = hit if passed or not i else None
            if hit is not None and (at_top or hit[0] > top):
                return shot, hit[0]
            if at_top:
                break
            shot, at_top = self._seek_up(driver, ref, height * (EDGE * 2 if hit is not None else SEEK_STEP), pane, shot, moved)
        if nearest is not None:
            self._roll_by(driver, "down", nearest - moved[0] + height * EDGE, ref, moved)
            shot = self._still(driver)
            hit = find_words(self._rows(crop(shot, pane)), start)
            if hit is not None:
                return shot, hit[0]
        elif at_top:
            for _ in range(SEEK_MAX):
                shot, stopped = self._seek_down(driver, ref, height * SEEK_STEP, pane, shot, moved)
                hit = find_words(self._rows(crop(shot, pane)), start)
                self._touch()
                if hit is not None:
                    return shot, hit[0]
                if stopped:
                    break
        raise LiveError(f"上下都翻了，没找到「{start}」这句：照画面上的原字写 start，或者先滚到它附近再截")

    def _seek_up(self, driver, ref: str | None, dist: float, pane, shot: np.ndarray,
                 moved: list[float]) -> tuple[np.ndarray, bool]:
        """往上滚一截，回新的一屏、是不是已经到顶了。快到顶时滚不了那么远：滚了多少按画面量出来的算。"""
        self._check()
        before = moved[0]
        self._roll_by(driver, "up", dist, ref, moved)
        again = self._still(driver)
        went = went_up(crop(shot, pane), crop(again, pane))
        if went is not None:
            moved[0] = before - went * driver.geometry().width / shot.shape[1]
        return again, went == 0

    def _seek_down(self, driver, ref: str | None, dist: float, pane, shot: np.ndarray,
                   moved: list[float]) -> tuple[np.ndarray, bool]:
        """往下滚一截，回新的一屏、是不是已经到底了（没动）。"""
        self._check()
        before = moved[0]
        self._roll_by(driver, "down", dist, ref, moved)
        again = self._still(driver)
        went = went_up(crop(again, pane), crop(shot, pane))
        if went is not None:
            moved[0] = before + went * driver.geometry().width / shot.shape[1]
        return again, went == 0

    def _seek_item(self, driver, ref: str, height: float,
                   moved: list[float]) -> tuple[np.ndarray, int, int, tuple[int, int]]:
        """一整项（一条很长的消息、一张表）：滚到看得见它的顶上。回那一屏、它从第几行到第几行、左右边。"""
        geo = driver.geometry()
        for _ in range(SEEK_MAX):
            rect = driver.rect(ref)
            if rect is None:
                break
            gap = geo.y + (geo.height - height) - rect[1]  # 它的顶上还在看得见的那块上面多少点
            if gap <= 0:
                shot = self._still(driver)
                k = shot.shape[1] / geo.width
                x, y, w, h = ((rect[0] - geo.x) * k, (rect[1] - geo.y) * k, rect[2] * k, rect[3] * k)
                return shot, round(y), round(y + h), (max(0, round(x)), min(shot.shape[1], round(x + w)))
            before = rect[1]
            self._roll_by(driver, "up", min(gap + PAD, height * 0.8), ref, moved)
            self._still(driver)
            rect = driver.rect(ref)
            if rect is not None and abs(rect[1] - before) < 1:  # 到顶了，它就从这里开始
                height = geo.height
        raise LiveError("滚不到这一项的开头，写 look 或 start / end 说从哪截到哪")

    def _scroll_back(self, driver, ref: str | None, was: float | None, moved: float) -> None:
        """滚回截之前的地方。滚不回去不影响截好的图。"""
        with suppress(LiveError):
            to = getattr(driver, "scroll_to", None)
            if was is not None and to is not None and to("down", was):
                return
            if abs(moved) >= 1:
                self._roll_by(driver, "up" if moved > 0 else "down", abs(moved), ref, [0.0])

    @staticmethod
    def _long_note(cap: ScrollCapture, end: str, span: Span, short: str) -> str:
        lost = [short] if short else []
        if end and span.end is None:
            lost.append(f"没看到「{end}」这句")
        notes = []
        if cap.gaps:
            notes.append(f"有 {len(cap.gaps)} 处没接上，那里可能漏了或重了几行")
        if cap.unsure:
            notes.append(f"有 {cap.unsure} 处内容重复，接得拿不准")
        said = (SHOT_SHORT + "，".join(lost) + "。先看差在哪，"
                "滚到那附近、换个 end 再截一次；还截不全就照实告诉用户截到了哪里") if lost else ""
        return said + (("。" + "；".join(notes) + "。照实告诉用户") if notes else "")


def taller_than_view(driver, ref: str) -> bool:
    """这一项比看得见的那块还高：一屏截不全，要滚着截。"""
    try:
        rect = driver.rect(ref)
    except (LiveError, AttributeError, KeyError):
        return False
    height = view_of(driver, ref)
    return rect is not None and height > 0 and rect[3] > height * TALL
