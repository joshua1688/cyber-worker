"""投屏的手机 / 平板：「当前画面」先读设备上的控件（名字、位置、状态都准），读不到的应用（游戏、自己画界面的）退回截图认。
滚轮选择器也在这里：照读数一段段拨到位。"""
from __future__ import annotations

import random
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import cv2
import numpy as np

from cyber_worker.automation.act import gestures, human, picker_wheel
from cyber_worker.automation.agent.common import COVERED
from cyber_worker.automation.feed.listing import Leaf, Listing, Row
from cyber_worker.automation.io.android import list_rows, pager, screen, scroll_area, ui_tree
from cyber_worker.automation.io.android import touch as device_touch
from cyber_worker.automation.io.mac.ax import Spot, apart
from cyber_worker.automation.io.mac.spot_marks import mark_highlighted
from cyber_worker.automation.live import BLIND_CHARS, SELECTED_MARK, TOGGLE_OFF, TOGGLE_ON, LiveError, Rect
from cyber_worker.automation.locator.text import normalize
from cyber_worker.automation.vision.change import where_in

RNG = random.Random()
DEVICE_ITEMS = 120
SHARP = 2.0             # 从设备直接截的图缩到每点这么多像素：字认得准，又不至于太慢
SHAPE_SLACK = 0.02      # 设备截图和投屏窗口的宽高比最多差这么多：差多了是正在转屏、窗口带标题栏
PICKER_SHARE = 0.5      # 高过画面这么多的滚动区域是页面，不是滚轮
PICKER_REACH = 0.25     # 一下最多拖画面高度的这么多
PICKER_ROW = 0.05       # 看不出行高时当成画面高度的这么多

ONE_PER_SCREEN = ("这一屏只有一个内容（竖版视频、直播这类），上下划会换成下一个；"
                  "要看它的评论、简介、作者，点它旁边的按钮（评论图标、评论数）")


class DeviceTreeMixin:
    """MacApp 的一部分（mixin）：读设备上的控件、拨滚轮。"""

    _seen: dict[str, Any]
    _ocr: Any
    hand: human.HandProfile
    capture: Callable[..., Any]
    device_serial: Callable[[], str]
    touch: Callable[[], bool]
    perform_pointer: Callable[..., None]
    _bounds: Callable[[], Rect]
    _device_sink: Callable[..., device_touch.DeviceSink]
    _spot_ref: Callable[[Spot], str]
    _spots: Callable[..., list[tuple[Spot, str]]]

    _op: Callable[..., None]
    _reading: bool = False

    _tree: tuple[list[ui_tree.Window], device_touch.DeviceSink] | None = None  # 最近一次读「当前画面」时的控件
    by_controls: bool = False  # 最近一次的「当前画面」是照控件读的（不是截图认的）

    def _device_windows(self) -> tuple[list[ui_tree.Window], device_touch.DeviceSink] | None:
        with suppress(LiveError, device_touch.TouchError):
            sink = self._device_sink()
            windows = ui_tree.client(device_touch.shared(self.device_serial()).adb).windows()
            if windows:
                return windows, sink
        return None

    def pulse(self) -> tuple | None:
        """设备上现在的控件（字和位置），只为看画面稳没稳：不截图、不认字。电脑窗口、读不到控件的应用是 None。"""
        if not self.touch() or (got := self._device_windows()) is None:
            return None
        found = tuple((i.label, i.box) for i in ui_tree.items(got[0], got[1].size))
        return found if sum(len(label) for label, _ in found) >= BLIND_CHARS else None

    @staticmethod
    def _on_window(box: ui_tree.Box, sink: device_touch.DeviceSink) -> Rect:
        """设备像素的框 → 屏幕上的框（点）。"""
        x, y, w, h = sink.rect
        kx, ky = w / sink.size[0], h / sink.size[1]
        return x + box[0] * kx, y + box[1] * ky, (box[2] - box[0]) * kx, (box[3] - box[1]) * ky

    def _device_spots(self) -> list[tuple[Spot, str]]:
        """设备上的控件：(位置和名字, 给模型看的字)。读不到字的应用返回空的。"""
        got = self._tree = self._device_windows()
        if got is None:
            return []
        windows, sink = got
        blanks = ui_tree.blanks(windows, sink.size)
        out: list[tuple[Spot, str]] = []
        said = 0
        for item in ui_tree.items(windows, sink.size)[:DEVICE_ITEMS]:
            if any(b == item.box for b in blanks):  # 空壳本身（「网页视图」）不列，下面换成认出来的
                continue
            rect = self._on_window(item.box, sink)
            label = item.label
            said += len(label)
            if item.flags & ui_tree.EDITABLE:
                label = f"输入框{'（已选中）' if item.flags & ui_tree.FOCUSED else ''}：{label}"
            elif not label:
                label = f"图标（{where_in(rect, sink.rect)}）"
            if item.flags & ui_tree.CHECKABLE:
                label += TOGGLE_ON if item.flags & ui_tree.CHECKED else TOGGLE_OFF
            elif item.flags & ui_tree.SELECTED:
                label += SELECTED_MARK
            if item.covered:
                label += COVERED
            out.append((Spot(rect, label, self._on_window(item.tap, sink) if item.tap else None), label))
        if said < BLIND_CHARS:
            return []
        if not self._reading:  # 一屏接一屏地读：只要字，不截图认哪个是选中的
            out = self._mark_highlighted(out)
        return self._with_blanks(out, [self._on_window(b, sink) for b in blanks]) if blanks else apart(out)

    def _mark_highlighted(self, out: list[tuple[Spot, str]]) -> list[tuple[Spot, str]]:
        """应用没报哪个是选中的那几排（日期栏、标签页）：照底色认，名字后面标上。"""
        with suppress(LiveError):
            shot, (x0, y0, w, _h) = self.capture(), self._bounds()
            return mark_highlighted(out, shot, (x0, y0), shot.shape[1] / w)
        return out

    def _with_blanks(self, out: list[tuple[Spot, str]], blanks: list[Rect]) -> list[tuple[Spot, str]]:
        """控件没报内容的那几块，用截图认出来的补上；压在上面的控件以控件为准。"""
        known = [spot.rect for spot, _ in out]

        def inside(spot: Spot, rects: list[Rect]) -> bool:
            x, y = spot.rect[0] + spot.rect[2] / 2, spot.rect[1] + spot.rect[3] / 2
            return any(ui_tree.contains((r[0], r[1], r[0] + r[2], r[1] + r[3]), x, y) for r in rects)

        out = out + [(spot, label) for spot, label in self._pictured(blanks) if inside(spot, blanks) and not inside(spot, known)]
        return sorted(apart(out), key=lambda it: (round(it[0].rect[1] / 20), it[0].rect[0]))

    def sharp_capture(self) -> np.ndarray | None:
        """投屏的手机、平板：从设备上直接截原图（投屏窗口缩得小，字和图标都糊）。电脑窗口、截不到、对不上窗口是 None。"""
        if not self.touch():
            return None
        try:
            img, (_x, _y, w, h) = screen.screenshot(device_touch.shared(self.device_serial()).adb.serial), self._bounds()
        except Exception:  # noqa: BLE001 - 截不到就照投屏窗口看
            return None
        if not w or not h or abs(img.shape[1] / img.shape[0] / (w / h) - 1) > SHAPE_SLACK:
            return None
        size = round(w * SHARP), round(h * SHARP)
        return cv2.resize(img, size, interpolation=cv2.INTER_AREA) if size[0] < img.shape[1] else img

    def _pictured(self, only: list[Rect] | None = None) -> list[tuple[Spot, str]]:
        """在设备原图上找：读不到控件的应用看整屏，给了 only 的只看那几块（别处涂黑，坐标不用换算，认字省一大半时间）。"""
        shot = self.sharp_capture()
        if shot is None or not only:
            return self._spots(shot)
        x0, y0, w, _h = self._bounds()
        k, kept = shot.shape[1] / w, np.zeros_like(shot)
        for x, y, bw, bh in only:
            part = slice(max(0, round((y - y0) * k)), round((y + bh - y0) * k)), \
                slice(max(0, round((x - x0) * k)), round((x + bw - x0) * k))
            kept[part] = shot[part]
        return self._spots(kept)

    def _device_elements(self) -> list[tuple[str, str]]:
        """投屏窗口的「当前画面」。"""
        self._seen = {}
        out, spots = [], self._device_spots()
        self.by_controls = bool(spots)
        for spot, label in spots or self._pictured():
            ref = self._spot_ref(spot)
            if ref in self._seen:  # 两项叠在同一处（一行和它里面的字）：留外面那个
                continue
            self._seen[ref] = spot
            out.append((ref, label))
        return out

    def _device_find(self, match: Callable[[str], bool]) -> list[tuple[str, str]]:
        """画面上的字里找。"""
        return [(ref, label) for ref, label in self._device_elements() if match(label)]

    # ---- 一屏一页的内容 ----

    def page_note(self) -> str:
        """正停在一屏一个的内容上：告诉模型划了就换走。用刚读过的控件，不另外读一遍。"""
        if self._tree is None:
            return ""
        windows, sink = self._tree
        return ONE_PER_SCREEN if pager.page_at(windows, sink.size, True) else ""

    def place_note(self) -> str:
        """主要内容停在哪：打开的应用常停在上次划到的地方，不说的话模型会当成从头开始。用刚读过的控件。"""
        if self._tree is None or (more := scroll_area.left(self._tree[0], self._tree[1].size)) is None:
            return ""
        return {(True, True): "滚动位置：停在中间，上面和下面都还有内容", (True, False): "滚动位置：已经到底，上面还有内容",
                (False, True): "滚动位置：在最上面，下面还有内容"}.get(more, "")

    def page_shown(self, direction: str) -> pager.Page | None:
        """往这边划会翻动的那一页；划的是列表、读不到控件、电脑窗口都是 None。"""
        if not self.touch():
            return None
        got = self._device_windows()
        return pager.page_at(got[0], got[1].size, direction in ("up", "down")) if got else None

    @staticmethod
    def page_turned(before: pager.Page, after: pager.Page) -> bool:
        return pager.turned(before, after)

    # ---- 列表 ----

    def device_list(self) -> Listing | None:
        """正在看的那个列表现在露出来的各行（坐标换成屏幕上的点）；不是投屏的设备、读不到列表是 None。"""
        if not self.touch() or (got := self._device_windows()) is None:
            return None
        windows, sink = got
        found = list_rows.find(windows, sink.size)
        if found is None:
            return None

        def at(b: Rect) -> Rect:
            return self._on_window((b[0], b[1], b[0] + b[2], b[1] + b[3]), sink)

        rows = [Row([Leaf(x.text, at(x.box)) for x in r.leaves], at(r.box), r.top_cut, r.bottom_cut, [at(b) for b in r.pics])
                for r in found.rows]
        return Listing(rows, at(found.box), found.outside, at(found.page) if found.page else None)

    def scroll_list(self, box: Rect, points: float) -> None:
        """在列表的框里划：正数往下看，负数退回去。起手和落点都在列表里，不碰上面的视频。"""
        self._op("scroll", {"dy": -1 if points > 0 else 1})
        way = "down" if points > 0 else "up"
        self.perform_pointer(gestures.scroll_swipes(way, abs(points), box, RNG, self.hand, None, "touch"))

    # ---- 滚轮选择器 ----

    def _wheel_rows(self, x: float, top: float, bottom: float) -> list[picker_wheel.Row]:
        """x 这一列、top 到 bottom 之间看得到的字：控件里有就用控件的，没有就截图认。"""
        texts: list[tuple[Rect, str]] = []
        if (got := self._device_windows()) is not None:
            windows, sink = got
            texts = [(self._on_window(n.box, sink), n.label) for w in windows if w.type != ui_tree.INPUT_METHOD
                     for n in w.root.walk() if n.label and not n.children]

        def rows(found: list[tuple[Rect, str]]) -> list[picker_wheel.Row]:
            kept = {round(r[1] + r[3] / 2): t for r, t in found
                    if r[0] <= x <= r[0] + r[2] and top <= r[1] + r[3] / 2 <= bottom and r[3] < bottom - top}
            return [picker_wheel.Row(t, float(y)) for y, t in sorted(kept.items())]

        if found := rows(texts):
            return found
        if self._ocr is None:
            return []
        shot, (x0, y0, w, _h) = self.capture(), self._bounds()
        k = shot.shape[1] / w
        return rows([((x0 + t.x / k, y0 + t.y / k, t.w / k, t.h / k), t.text.strip()) for t in self._ocr(shot)])

    def adjust_picker(self, at: tuple[float, float], value: str) -> None:
        """把 at 那一点上的滚轮拨到 value；拨不到就说停在哪。"""
        sink = self._device_sink()
        _x, y0, _w, high = sink.rect
        middle, top, bottom = at[1], at[1] - high * PICKER_REACH, at[1] + high * PICKER_REACH
        half = high * PICKER_ROW * 1.5  # 看不出滚轮多高：紧挨着选中的那一行起手
        if (got := self._device_windows()) is not None:
            px = (at[0] - sink.rect[0]) / sink.rect[2] * sink.size[0], (at[1] - y0) / high * sink.size[1]
            node = ui_tree.picker_at(got[0], *px, max_height=sink.size[1] * PICKER_SHARE)
            if node is not None:
                box = self._on_window(node.box, sink)
                middle, top, bottom = box[1] + box[3] / 2, box[1], box[1] + box[3]
                half = box[3] / 2

        def drag(points: float) -> None:
            start, end = picker_wheel.stroke(points, middle, half)
            self.perform_pointer(gestures.swipe((at[0], start), (at[0], end), RNG, self.hand, "touch"))

        try:
            picker_wheel.turn_to(value, lambda: self._wheel_rows(at[0], top, bottom), drag, middle, high * PICKER_REACH,
                                 high * PICKER_ROW, time.sleep)
        except picker_wheel.PickerError as e:
            raise LiveError(str(e), "看一下画面上这一列有哪些值，照它的写法再拨；不是滚轮就直接点") from e


def matcher(text: str, pattern, exact: bool) -> Callable[[str], bool]:
    """find 的条件 → 判断一段字合不合。"""
    if pattern is not None:
        return lambda s: bool(pattern.search(s))
    want = normalize(text)
    return (lambda s: normalize(s) == want) if exact else (lambda s: want in normalize(s))
