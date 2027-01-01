"""长文字整段放进输入框（bulk text insertion）：发帖的正文、长评论。

网页的富文本编辑框（ProseMirror、Quill 这类）自己管排版，读出来的换行比写进去的多：逐字「读出整框、加一个字、写回去」
每一轮空行都会变多。所以整段按真的输入放进去，放完核对段落和空行，不对就清空换一种办法：
一行一行打（行间 Shift+回车：换行，但聊天框里不会发出去）→ 整段写进框 → 粘贴（剪贴板先存好，用完放回去）。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from html import escape
from typing import Any

import Quartz

from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.io.mac.ax import secure
from cyber_worker.automation.io.mac.system import KEYS, borrowed_clipboard
from cyber_worker.automation.live import LiveError
from cyber_worker.automation.locator.text import normalize

RETURN, DELETE = 36, 51
CHECK_WAIT = 2.0    # 放完等框里的字更新，最多等多久
EMPTY_WAIT = 0.6
PASTE_WAIT = 0.3    # 发出粘贴后等程序把剪贴板读走
EXTRA_BREAKS = 2    # 编辑框读出来的连续换行，最多是原文的几倍（一段一个块，读出来常是两个换行）
KEY_GAP = 0.02
MISMATCH = "这段字没能完整放进去（段落或空行对不上）"
MISMATCH_HOW = "不要再逐字重打；先看画面，说清楚哪里不对，问用户怎么办，正文不对时不能点发布"


def same_layout(value: str, text: str) -> bool:
    """框里的字和要放的是不是同一篇：一段一段都一样，也没有多出来的空行。"""
    def paragraphs(s: str) -> list[str]:
        return [p for line in s.split("\n") if (p := normalize(line))]

    def longest_break(s: str) -> int:
        run = best = 0
        for ch in s.strip():
            run = run + 1 if ch == "\n" else run if ch.isspace() else 0
            best = max(best, run)
        return best
    return paragraphs(value) == paragraphs(text) and longest_break(value) <= max(1, longest_break(text)) * EXTRA_BREAKS


def as_html(text: str) -> str:
    """给粘贴用的带段落的写法：只给纯文字时，有的编辑框会把空行吃掉。"""
    return "".join(f"<p>{escape(line) or '<br>'}</p>" for line in text.split("\n"))


class TextEntryMixin:
    """MacApp 的一部分（mixin）：整段输入"""

    _input: Any
    _now: dict
    _pid: int
    _fresh: bool
    _all: bool
    _caret: int | None
    _web: Callable[[], bool]
    touch: Callable[[], bool]
    _device_keeps_text: Callable[[], None]
    _post_text: Callable[[str], None]
    find: Callable[..., int]
    _found: list[tuple[str, str]]
    _seen: dict[str, Any]

    def web_editor(self) -> bool:
        """正在写的是网页里的多行编辑框（含富文本）。"""
        return self._input is not None and self._web() and not secure(self._input) \
            and ax.attr(self._input, "AXRole") == "AXTextArea"

    def still_writing(self) -> bool:
        """正在写网页里的富文本框，光标还在里面（普通的多行框没有格式按钮，不算）。"""
        return self.web_editor() and bool(ax.attr(self._input, "AXFocused")) and not self._fresh

    def takes_whole(self) -> bool:
        return self.pastes_only() or self.web_editor()

    def pastes_only(self) -> bool:
        """手机、平板：字都是放进剪贴板再粘贴上去的，一次可以是一个字、一组字或整篇。"""
        return bool(self._now.get("borrowed") and self.touch())

    def keep_text(self) -> None:
        """接在框里原来的字后面写（刚点进去默认是替换）。"""
        self._fresh = self._all = False
        if self.touch():
            self._device_keeps_text()
        elif self.web_editor():
            self._caret_to_end(self._input)

    def insert_text(self, text: str, check: Callable[[], None] = lambda: None) -> None:
        """整段放进正在写的框，放完核对。框里原来没字时，一种办法放坏了就清空换下一种；原来有字的不敢清，直接报错。"""
        box = self._input
        if not self.web_editor():
            raise LiveError("先点要输入的那个框")
        ax.AX.AXUIElementSetAttributeValue(box, "AXFocused", True)
        before = "" if self._fresh else self._box_text(box)
        if before.strip():
            self._put_lines(box, text, check)
            if self._holds_text(box, before + text):
                return
            raise LiveError("接着写的这段没能完整放进去", MISMATCH_HOW)
        for put in (self._put_lines, self._put_value, self._put_paste):
            check()
            if not self._empty(box):
                break
            put(box, text, check)
            if self._holds_text(box, text):
                self._fresh, self._all, self._caret = False, False, None
                return
        cleared = self._empty(box)
        self._fresh = True
        raise LiveError(MISMATCH + ("，框已经清空" if cleared else ""), MISMATCH_HOW)

    def _type_key(self, ch: str) -> None:
        """网页编辑框里打一个字：真的按键。换行用 Shift+回车，聊天框里不会发出去。"""
        if self._fresh:
            self._empty(self._input)
            self._fresh = self._all = False
        if ax.attr(self._input, "AXFocused") is False:  # 点过工具栏以后焦点不在框里了：放回去，接着最后写
            ax.AX.AXUIElementSetAttributeValue(self._input, "AXFocused", True)
            self._caret_to_end(self._input)
        if ch == "\n":
            self._raw_key(RETURN, Quartz.kCGEventFlagMaskShift)
        else:
            self._post_text(ch)

    # ---- 三种放法 ----

    def _put_lines(self, box, text: str, check: Callable[[], None]) -> None:
        for i, line in enumerate(text.split("\n")):
            check()
            if i:
                self._raw_key(RETURN, Quartz.kCGEventFlagMaskShift)
            if line:
                self._post_text(line)

    def _put_value(self, box, text: str, check: Callable[[], None]) -> None:
        ax.AX.AXUIElementSetAttributeValue(box, "AXValue", text)

    def _put_paste(self, box, text: str, check: Callable[[], None]) -> None:
        with borrowed_clipboard(text, as_html(text)):
            self._raw_key(KEYS["v"], Quartz.kCGEventFlagMaskCommand)
            time.sleep(PASTE_WAIT)

    # ---- 小工具 ----

    def _raw_key(self, code: int, flags: int = 0) -> None:
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPostToPid(self._pid, event)
            time.sleep(KEY_GAP)

    @staticmethod
    def _box_text(box) -> str:
        value = ax.attr(box, "AXValue")
        return value if isinstance(value, str) else ""

    def _holds_text(self, box, text: str) -> bool:
        deadline = time.monotonic() + CHECK_WAIT
        while not same_layout(self._box_text(box), text):
            if time.monotonic() > deadline:
                return False
            time.sleep(0.05)
        return True

    def _select(self, box, start: int, length: int) -> None:
        span = ax.AX.AXValueCreate(ax.AX.kAXValueCFRangeType, (start, length))
        ax.AX.AXUIElementSetAttributeValue(box, "AXSelectedTextRange", span)

    def _caret_to_end(self, box) -> None:
        self._select(box, len(self._box_text(box).encode("utf-16-le")) // 2, 0)

    def _body(self) -> Any:
        """页面上字最多的多行框：表单的正文。"""
        self.find(role="textbox")
        boxes = [e for ref, _ in self._found if ax.attr(e := self._seen[ref], "AXRole") == "AXTextArea"]
        return max(boxes, key=lambda e: len(self._box_text(e)), default=None)

    def body_text(self) -> str:
        """正文框里的全部字：给模型看的那份太长会截断，末尾有没有东西要看这份。"""
        box = self._body()
        return "" if box is None else self._box_text(box)

    def body_end(self) -> bool:
        """光标放到正文末尾：网页把附件插在光标那里，停在开头就会插进第一行中间。"""
        box = self._body()
        if box is None:
            return False
        ax.AX.AXUIElementSetAttributeValue(box, "AXFocused", True)
        self._caret_to_end(box)
        return True

    def _empty(self, box) -> bool:
        """清空：像人一样全选再删。直接把内容写成空的，富文本编辑器自己记的那份可能还在。"""
        if not self._box_text(box).strip():
            return True
        for select in (lambda: self._raw_key(KEYS["a"], Quartz.kCGEventFlagMaskCommand),
                       lambda: self._select(box, 0, len(self._box_text(box).encode("utf-16-le")) // 2)):
            ax.AX.AXUIElementSetAttributeValue(box, "AXFocused", True)
            select()
            self._raw_key(DELETE)
            deadline = time.monotonic() + EMPTY_WAIT
            while time.monotonic() < deadline:
                if not self._box_text(box).strip():
                    return True
                time.sleep(0.05)
        return False
