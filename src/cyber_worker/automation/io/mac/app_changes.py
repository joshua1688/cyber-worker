"""等画面变化：程序报的通知、像素变化，判断动手以后变没变"""

from __future__ import annotations

import time
from collections.abc import Callable

from cyber_worker.automation.io.mac import ax, page_upload
from cyber_worker.automation.io.mac.ax import (
    Look,
    differs,
    text_of,
    toggle_mark,
)
from cyber_worker.automation.io.mac.watch import (
    AXWatch,
    change_note,
    merge_boxes,
)
from cyber_worker.automation.live import Rect
from cyber_worker.automation.vision.change import ChangeFeed, overlaps
from cyber_worker.automation.vision.change_kind import classify
from cyber_worker.automation.vision.detect import frame_changed

STOP_LABELS = {"停止", "Stop", "停止载入此页面", "Stop loading this page"}  # 浏览器在加载时刷新按钮变成的样子


STOP_NODES = 400  # 找工具栏的「停止」最多看这么多个控件（只看网页以外的部分，很小）


AX_POLL, AX_POLLS = 0.05, 8  # 按完看程序有没有反应：一变就走，一直没变才等满（慢的程序也不会被当成没反应）


CHANGE_REGIONS = 2  # 结果摘要里最多说几块像素变化（最大的几块）


WHOLE_SHARE = 0.5  # 变的那块占窗口这么大以上：说「整个画面换了」，不再逐块说


READ_SHARE = 0.15  # 变的那块占窗口这么大以内才认字比前后（提示、按钮、数字）；大块只比图


CHANGE_MIN = 24.0  # 小于这么多点见方的变化不单独说（光标、小图标闪一下）


NEWS_MAX = 3  # 画面外变了的字最多说几条


GROWN = 40.0  # 网页长出来这么高（点）才算有新内容


class ChangesMixin:
    """MacApp 的一部分（mixin）：等画面变化：程序报的通知、像素变化，判断动手以后变没变"""

    _tall = 0.0  # 上次给模型看画面时，整个网页有多高
    page_wants_file: Callable[[], bool]
    _news: tuple[str, ...] = ()  # 按下去以后，整个窗口（连画面外的）多出来的字

    def _page_box(self) -> Rect | None:
        """整个网页（连画面外的）占的那块；不是网页是 None。"""
        page = self._page() if self._win is not None and self._web() else None
        return ax.frame_of(page) if page is not None else None

    def grew_below(self) -> bool:
        """这一下以后网页变长了，底边在画面外：新内容看不见，要往下滚。"""
        box, seen = self._page_box(), self.page_frame()
        return bool(self._tall and box and seen and box[3] > self._tall + GROWN
                    and box[1] + box[3] > seen[1] + seen[3] + GROWN)

    def attach_changes(self, feed: ChangeFeed, crop, frame, read=None) -> None:
        """接上虚拟屏的变化流（像素那一路）：crop(x, y, w, h, 画面) 裁一块、frame() 现在的画面、read 认字。
        程序的通知也改报进这条流，动手后等的、说的都是同一条。"""
        if feed is self._feed:
            return
        for pid in list(self._watches):
            self._unwatch(pid)
        self._feed, self._pixels, self._frame, self._ocr = feed, crop, frame, read

    def use_detector(self, detector) -> None:
        """程序读不到控件时（游戏、画布、只有画面的窗口），在截图上找能点的东西给模型编号。"""
        self._detect = detector if detector is not None and detector.available else None

    def _watch(self) -> AXWatch | None:
        """正在用的程序的变化通知：第一次用到才挂上，挂不上（不发通知的程序）记成 None 不再试。"""
        if not self._pid:
            return None
        if self._pid not in self._watches:
            try:
                self._watches[self._pid] = AXWatch(self._pid, self._feed)
            except Exception:  # noqa: BLE001 —— 挂不上：只剩像素那一路（或者按老办法一遍遍读）
                self._watches[self._pid] = None
        return self._watches[self._pid]

    def _heard_anything(self) -> bool:
        """收得到变化吗：程序发通知，或者接上了画面流。都没有就只能按老办法一遍遍读。"""
        return self._watch() is not None or self._pixels is not None

    def _region(self) -> Rect | None:
        """只关心正在用的这个窗口那块（别的窗口、别处变了不算）。"""
        return self._real_rect()

    def _unwatch(self, pid: int) -> None:
        w = self._watches.pop(int(pid), None)
        if w is not None:
            w.close()

    def next_change(self, timeout: float) -> bool | None:
        """等这个窗口的下一阵变化过去（事件驱动 + 防抖）：True = 变了、已经稳定；False = 等满了没变；None = 收不到变化。"""
        if not self._heard_anything():
            return None
        if not self._feed.wait(self._cursor, timeout, self._region):
            return False
        self._cursor = self._feed.quiet(self._region)
        return True

    def change_note(self) -> str:
        """这一下操作之后画面怎么变了，一句话：程序报的（弹出窗口、网页加载完、焦点）+ 最大的几块像素变化
        说成「哪块变成了什么」（「HP」那一条变短了、数字 120 → 150、中间出现了新内容……）。收不到变化就空。"""
        events = self._feed.since(self._mark, self._region())
        parts = [note] if (note := change_note([c for c in events if c.source == "ax"])) else []
        parts += self._pixel_notes([c.box for c in events if c.source == "pixels" and c.box is not None])
        return "；".join(parts)

    def changed_at(self, rect: Rect) -> bool | None:
        """这一下操作以后，屏幕上这一块的像素变了没有（以画面为准：选中是打勾、加框还是变色都一样）。
        没接画面流就 None（不知道）。"""
        if self._pixels is None:
            return None
        return any(c.source == "pixels" and c.box is not None and overlaps(c.box, rect)
                   for c in self._feed.since(self._mark))

    def changed_boxes(self) -> list[Rect] | None:
        """这一下操作以后，这个窗口里哪几块像素变了（屏幕上的点，合并过）。没接画面流就 None。"""
        if self._pixels is None:
            return None
        return merge_boxes([c.box for c in self._feed.since(self._mark, self._region())
                             if c.source == "pixels" and c.box is not None])

    def looks_changed(self) -> bool | None:
        """动手前那一帧和现在比，这个窗口的画面变没变。只比最后的样子：中途的回弹、闪一下不算（划到头的回弹效果）。
        读不到控件的窗口（投屏的手机 / 平板）靠它判断按没按上。没接画面流就 None。"""
        win = self._region()
        if win is None or self._pixels is None or self._before is None:
            return None
        before, after = self._pixels(*win, self._before), self._pixels(*win, None)
        if before is None or after is None:
            return None
        return frame_changed(before, after)

    def _pixel_notes(self, boxes: list[Rect]) -> list[str]:
        win = self._region()
        if not boxes or win is None or self._pixels is None or self._before is None:
            return []
        out, area = [], win[2] * win[3]
        for box in merge_boxes(boxes)[:CHANGE_REGIONS]:
            if box[2] < CHANGE_MIN and box[3] < CHANGE_MIN:
                continue
            share = box[2] * box[3] / area if area else 1.0
            if share >= WHOLE_SHARE:  # 大半个窗口都换了（换了网页、换了一屏）：一句话就够，不逐块认字（整屏认字要好几秒）
                return ["整个画面换了"]
            before, after = self._pixels(*box, self._before), self._pixels(*box, None)
            if before is None or after is None:
                continue
            kind = classify(before, after, self._ocr if share <= READ_SHARE else None)  # 认字只认小块
            out.append(f"{self._name_of(box, win)}{kind.detail}")
        return out

    def _with_upload(self, look: Look) -> Look:
        """点了网页的上传，画面上什么也不变：不写上的话会当成没点上、再点一次。放最前面，没读全时也比得出来。"""
        if self.page_wants_file():
            look.insert(0, page_upload.WAITING)
        return look

    def _looks(self) -> Look:
        """窗口现在显示什么：按完比一比，就知道程序是不是真的有反应。"""
        look = Look(f"{text_of(e)}{toggle_mark(e, role)}{ax.grey_mark(e, role)}" for e, role, _ in self._read())
        look.whole = self._complete
        return self._with_upload(look)

    def _changed(self, before: Look, look: Callable[[], Look] | None = None) -> bool:
        """按完程序有没有反应：一变就走，一直没变才等满。收得到通知时，来了一阵变化先等它安静下来再比
        （网页、弹窗还在出来时就比，常比出「没变」或半截画面）；没来通知照样按时比一次（有的变化不发通知）。"""
        heard, after, settled = self._heard_anything(), self._mark, False
        for _ in range(AX_POLLS):
            if not heard:
                time.sleep(AX_POLL)
            elif self._feed.wait(after, AX_POLL, self._region) and not settled:
                settled = True
                self._feed.quiet(self._region)
            after = self._feed.seq
            now = (look or self._looks)()
            if differs(before, now):
                old = set(before)
                self._news = tuple(t.strip() for t in now if t.strip() and t not in old)[:NEWS_MAX]
                return True
        return False

    def news(self) -> tuple[str, ...]:
        """这一下以后整个窗口多出来的字：看得见的没变时，靠它知道其实起作用了。"""
        return self._news

    def spot_changed(self, rect: Rect) -> bool:
        """动手前后，这一处的样子变了没有（变色、打勾、加了框）。没接画面流算没变。"""
        if self._pixels is None or self._before is None:
            return False
        before, after = self._pixels(*rect, self._before), self._pixels(*rect, None)
        return before is not None and after is not None and before.shape == after.shape and frame_changed(before, after)

    def _view(self) -> Look:
        """画面上看得见的是什么、在哪：滚动不改网页上的字，只改露出来的是哪一段、在什么位置。"""
        look = Look(f"{text_of(e)}@{(ax.frame_of(e) or (0, 0))[1]:.0f}" for e, _role, _ in self._read(visible=True))
        look.whole = self._complete
        return self._with_upload(look)

    def loading(self) -> bool | None:
        """网页是不是还在加载；不是网页就 None。点了链接、新网页还没换上来时，旧网页一直说「加载完了」，
        最早的信号是浏览器工具栏的刷新按钮变成「停止」（实测点下去 0.1 秒就变）：两样都看。"""
        page = self._page() if self._win is not None and self._web() else None
        if page is None:
            return None
        return not ax.attr(page, "AXLoaded") or self._stop_shown(page)

    def _stop_shown(self, page) -> bool:
        """浏览器工具栏上有「停止」按钮（正在加载时刷新按钮变成它）。只看网页以外的地方（工具栏），网页里的不算。"""
        todo, left = list(ax.attr(self._win, "AXChildren") or []), STOP_NODES
        while todo and left > 0:  # 广度优先，跳过网页那一整块（进去就是几千个控件）
            e = todo.pop(0)
            left -= 1
            if e == page:
                continue
            label = str(ax.attr(e, "AXDescription") or ax.attr(e, "AXTitle") or "").strip()
            if ax.attr(e, "AXRole") == "AXButton" and label in STOP_LABELS:
                return True
            todo += list(ax.attr(e, "AXChildren") or [])
        return False
