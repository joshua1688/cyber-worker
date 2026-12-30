"""最前面那个浏览器窗口里的网页表单（automation/page_paste 用）：读辅助功能给的界面，改的只有光标在哪、选中哪几个字。"""
from __future__ import annotations

import time
from collections.abc import Callable

import Quartz
from AppKit import NSPasteboard, NSPasteboardItem
from Foundation import NSData

from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.io.mac.web import web_page
from cyber_worker.automation.page_paste import Target

FOCUS_WAIT = 1.5  # 秒；浏览器过一会儿才报光标在哪
SELECT_WAIT = 0.6  # 秒；选好以后浏览器过一会儿才报选中了什么
V_KEY = 9
PICTURES = ("public.png", "public.tiff")


def _front():
    """现在收按键的那个窗口。"""
    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        if w.get("kCGWindowLayer", 1) != 0:
            continue
        app = ax.AX.AXUIElementCreateApplication(int(w["kCGWindowOwnerPID"]))
        ax.AX.AXUIElementSetMessagingTimeout(app, ax.AX_TIMEOUT)
        if ax.attr(app, "AXFrontmost"):
            return ax.attr(app, "AXFocusedWindow")
    return None


class MacPageForm:
    def available(self) -> bool:
        return bool(ax.AX.AXIsProcessTrusted())

    def clipboard(self) -> int | None:
        board = NSPasteboard.generalPasteboard()
        return int(board.changeCount()) if any(t in PICTURES for t in board.types() or []) else None

    def _box(self, target: Target):
        window = _front()
        page = web_page(window) if window is not None else None
        if page is None or not str(ax.attr(page, "AXURL") or "").startswith(target.url):
            return None
        boxes = ax.walk(page, lambda e: ax.attr(e, "AXRole") == "AXTextArea"
                        and target.marker in str(ax.attr(e, "AXValue") or ""))
        return boxes[-1] if boxes else None

    def text(self, target: Target) -> str | None:
        box = self._box(target)
        return None if box is None else str(ax.attr(box, "AXValue") or "")

    def picture(self) -> bytes | None:
        board = NSPasteboard.generalPasteboard()
        data = next((d for t in PICTURES if (d := board.dataForType_(t)) is not None), None)
        return None if data is None else bytes(data)

    def lend(self, picture: bytes) -> Callable[[], None]:
        board, kept = NSPasteboard.generalPasteboard(), []
        for item in board.pasteboardItems() or []:
            copy = NSPasteboardItem.alloc().init()
            for t in item.types():
                if (data := item.dataForType_(t)) is not None:
                    copy.setData_forType_(data, t)
            kept.append(copy)
        board.clearContents()
        kind = PICTURES[0] if picture.startswith(b"\x89PNG") else PICTURES[1]
        board.setData_forType_(NSData.dataWithBytes_length_(picture, len(picture)), kind)
        mine = board.changeCount()

        def give_back() -> None:
            if board.changeCount() == mine:
                board.clearContents()
                if kept:
                    board.writeObjects_(kept)
        return give_back

    def paste_over(self, target: Target) -> bool:
        box = self._box(target)
        if box is None:
            return False
        text = str(ax.attr(box, "AXValue") or "")
        at = text.rfind(target.holder)
        if at < 0 or not target.fits(text) or not self._focus(box):
            return False
        units = [len(x.encode("utf-16-le")) // 2 for x in (text[:at], target.holder)]  # 网页按 UTF-16 数字数
        span = ax.AX.AXValueCreate(ax.AX.kAXValueCFRangeType, (units[0], units[1]))
        ax.AX.AXUIElementSetAttributeValue(box, "AXSelectedTextRange", span)
        end = time.monotonic() + SELECT_WAIT
        while str(ax.attr(box, "AXSelectedText") or "") != target.holder:
            if time.monotonic() > end:
                return False
            time.sleep(0.03)
        err, pid = ax.AX.AXUIElementGetPid(box, None)
        if err:
            return False
        for down in (True, False):  # 只发给这个浏览器；带的修饰键写死，用户正按着别的键也不受影响
            event = Quartz.CGEventCreateKeyboardEvent(None, V_KEY, down)
            Quartz.CGEventSetFlags(event, Quartz.kCGEventFlagMaskCommand)
            Quartz.CGEventPostToPid(pid, event)
            time.sleep(0.03)
        return True

    @staticmethod
    def _focus(box) -> bool:
        ax.AX.AXUIElementSetAttributeValue(box, "AXFocused", True)
        end = time.monotonic() + FOCUS_WAIT
        while not ax.attr(box, "AXFocused"):
            if time.monotonic() > end:
                return False
            time.sleep(0.03)
        return True
