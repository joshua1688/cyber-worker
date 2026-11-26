"""程序自己报的变化（AX 通知）：弹窗、网页加载完、焦点变了，说成一句话。"""

from __future__ import annotations

import threading
import time
from contextlib import suppress

import objc

from cyber_worker.flow.io.mac import ax
from cyber_worker.flow.live import LiveError, Rect
from cyber_worker.flow.vision.change import Change, ChangeFeed

WATCHED = ("AXLoadComplete", "AXLayoutChanged", "AXValueChanged", "AXUIElementDestroyed", "AXCreated",
           "AXWindowCreated", "AXFocusedUIElementChanged", "AXTitleChanged", "AXSelectedChildrenChanged",
           "AXElementBusyChanged", "AXSelectedTextChanged", "AXRowCountChanged", "AXMenuOpened", "AXSheetCreated")


_AX_LOOP: dict = {}  # 收辅助功能通知的消息循环（一个后台线程，所有程序共用）


_AX_LOOP_LOCK = threading.Lock()


def _ax_loop():
    """收通知的消息循环：工作室的主线程是网页服务，没有消息循环，单开一个线程跑 CFRunLoop。"""
    with _AX_LOOP_LOCK:
        if "loop" in _AX_LOOP:
            return _AX_LOOP["loop"]
        from CoreFoundation import (
            CFAbsoluteTimeGetCurrent,
            CFRunLoopAddTimer,
            CFRunLoopGetCurrent,
            CFRunLoopRun,
            CFRunLoopTimerCreate,
            kCFRunLoopDefaultMode,
        )
        ready = threading.Event()

        def run() -> None:
            _AX_LOOP["loop"] = CFRunLoopGetCurrent()
            # 没有任何来源时 CFRunLoopRun 立刻返回：挂一个永远不到点的定时器让它一直跑
            _AX_LOOP["keep"] = CFRunLoopTimerCreate(None, CFAbsoluteTimeGetCurrent() + 1e9, 1e9, 0, 0,
                                                    lambda *_a: None, None)
            CFRunLoopAddTimer(_AX_LOOP["loop"], _AX_LOOP["keep"], kCFRunLoopDefaultMode)
            ready.set()
            while True:
                CFRunLoopRun()

        threading.Thread(target=run, daemon=True, name="ax-observer").start()
        ready.wait(2)
        return _AX_LOOP.get("loop")


_AX_KIND = {"AXWindowCreated": "window", "AXSheetCreated": "window", "AXMenuOpened": "menu", "AXLoadComplete": "load",
            "AXFocusedUIElementChanged": "focus", "AXValueChanged": "value", "AXTitleChanged": "title",
            "AXLayoutChanged": "layout", "AXCreated": "created", "AXUIElementDestroyed": "destroyed",
            "AXElementBusyChanged": "busy", "AXSelectedChildrenChanged": "selection",
            "AXSelectedTextChanged": "selection", "AXRowCountChanged": "rows"}


class AXWatch:
    """一个程序的变化通知（AXObserver，语义那一路）：程序自己说哪里变了、变成什么，报进变化流。"""

    def __init__(self, pid: int, feed: ChangeFeed) -> None:
        from CoreFoundation import CFRunLoopAddSource, CFRunLoopWakeUp, kCFRunLoopDefaultMode
        self.pid = pid
        loop = _ax_loop()
        if loop is None:
            raise LiveError("收不到程序的变化通知")

        @objc.callbackFor(ax.AX.AXObserverCreate)
        def heard(_observer, element, name, _refcon) -> None:
            name = str(name)
            # 位置不在这里问（回调里少做事）：语义的变化都算这个程序的，摘要时再去问那个控件是什么
            feed.post(Change(time.monotonic(), None, "ax", _AX_KIND.get(name, "other"), name, element))

        self._heard = heard  # 留着引用：回调被回收了程序会崩
        err, self._observer = ax.AX.AXObserverCreate(pid, heard, None)
        if err or self._observer is None:
            raise LiveError("收不到程序的变化通知")
        self._app = ax.AX.AXUIElementCreateApplication(pid)
        self.names = [n for n in WATCHED if ax.AX.AXObserverAddNotification(self._observer, self._app, n, None) == 0]
        if not self.names:
            raise LiveError("这个程序不发变化通知")
        self._source = ax.AX.AXObserverGetRunLoopSource(self._observer)
        CFRunLoopAddSource(loop, self._source, kCFRunLoopDefaultMode)
        CFRunLoopWakeUp(loop)

    def close(self) -> None:
        from CoreFoundation import CFRunLoopRemoveSource, kCFRunLoopDefaultMode
        with suppress(Exception):
            for n in self.names:
                ax.AX.AXObserverRemoveNotification(self._observer, self._app, n)
            if _AX_LOOP.get("loop") is not None:
                CFRunLoopRemoveSource(_AX_LOOP["loop"], self._source, kCFRunLoopDefaultMode)


def _merge_boxes(boxes: list[Rect]) -> list[Rect]:
    """一阵变化里报了很多次的块（逐帧报的）合成几块，大的在前。"""
    out: list[list[float]] = []
    for x, y, w, h in boxes:
        for m in out:
            if x < m[0] + m[2] and m[0] < x + w and y < m[1] + m[3] and m[1] < y + h:
                x1, y1 = max(m[0] + m[2], x + w), max(m[1] + m[3], y + h)
                m[0], m[1] = min(m[0], x), min(m[1], y)
                m[2], m[3] = x1 - m[0], y1 - m[1]
                break
        else:
            out.append([x, y, w, h])
    return sorted((tuple(m) for m in out), key=lambda b: -b[2] * b[3])


def change_note(events: list[Change]) -> str:
    """程序自己报的变化，说成一句（弹出了什么窗口、网页加载完了、焦点到了哪个输入框）。只说看得出的，不猜。"""
    kinds = {c.kind for c in events}
    parts = []
    popped = next((c for c in events if c.kind == "window"), None)
    if popped is not None:
        title = str(ax._attr(popped.ref, "AXTitle") or "").strip()
        parts.append(f"弹出了{'「' + title[:20] + '」' if title else '一个新'}窗口")
    if "menu" in kinds:
        parts.append("打开了一个菜单")
    if "load" in kinds:
        parts.append("网页加载完了")
    focus = next((c.ref for c in reversed(events) if c.kind == "focus"), None)
    if focus is not None:
        label = str(ax._attr(focus, "AXTitle") or ax._attr(focus, "AXDescription")
                    or ax._attr(focus, "AXPlaceholderValue") or "").strip()
        role = str(ax._attr(focus, "AXRole") or "")
        if label and role in ("AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"):
            parts.append(f"焦点到了「{label[:20]}」输入框")
    return "；".join(dict.fromkeys(parts))
