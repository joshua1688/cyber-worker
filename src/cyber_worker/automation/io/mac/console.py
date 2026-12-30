"""命令行窗口（终端）：敲一行、等它跑完、把新输出整段拿回来。

认法不看程序名：一块能打字、里面的字却不能改写的文字区（不是网页）。全部输出一次就能读到，不用滚，也不用认字。
等多久由程序看：回到命令提示符（前台又是 shell）就是跑完了；别的程序在前台、光标停在有字的一行后面，是在等人回答；
光标在空行上，是还在算，接着等。
"""
from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import Quartz

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.io.mac import ax, console_pages
from cyber_worker.automation.io.mac.system import key_event
from cyber_worker.engine import tui

RETURN = 36
POLL = 0.05
KEY_GAP = 0.004     # 按下和松开之间
CHUNK = 16          # 一个按键事件最多带这么多个字（系统上限 20）
TAKEN_WAIT = 1.5    # 敲完以后，等它显示出来的时间：不回显的（密码）等不到，照样往下
STILL = 0.25        # 回到提示符以后，这么久没有新字才算出完
EMPTY_INPUT = "（输入框空着）"
SCREEN_QUIET = 2.5  # 自己画界面的程序（对话、菜单）这么久没变：在等人。干活时它们每秒都在跳秒数
MENU_QUIET = 1.2    # 停在选择菜单上这么久没变：在等人选（刚按完回车，旧菜单还会留一下）
SCREEN_WAIT = 120.0  # 自己画界面的程序还在干活：最多接着等到这么久，省得一遍遍来问
ENTER_GAP = 0.3     # 自己画界面的程序：打完字隔一下再按回车，挨得太近会被当成粘贴里的换行
QUIET = 0.6         # 别的程序在前台、停在一句问话后面这么久：在等人回答
LABEL = "命令行"
NOTE = ("这是命令行：type 带 enter: true 敲命令并执行，新出来的内容直接交给你；画面只列最后几十行，全部内容用 read_all，"
        "要长图用 screenshot 带 long")
SCREEN_LINES = 40   # 画面上最多列最后这么多行
Alive = Callable[[], object]


def fixed(element) -> bool:
    """这块文字区里的字改不了（只能看，或者只收按键）。"""
    err, can = ax.AX.AXUIElementIsAttributeSettable(element, "AXValue", None)
    return err == 0 and not can


def text_of(box) -> str:
    """从头到尾的全部内容，换行照原样；后面没用到的空行去掉。"""
    value = ax.attr(box, "AXValue")
    if not isinstance(value, str):
        return ""
    at = ax.selection(box, value, empty=True)
    return "\n".join(line.rstrip() for line in without_hint(value, at[0] if at else None).split("\n")).rstrip("\n")


def without_hint(value: str, at: int | None) -> str:
    """对话程序的输入框空着时，光标后面那行灰字是它给的提示、建议的下一句，不是打进去的字：换成说明。"""
    if at is None or not 0 < at < len(value):
        return value
    start, end = value.rfind("\n", 0, at) + 1, value.find("\n", at)
    end = len(value) if end < 0 else end
    if not re.fullmatch(r"\s*[^\w\s]{1,2}\s+", value[start:at]) or not value[at:end].strip() or tui.menu(value[:end]):
        return value
    below = value[end:].split("\n")[1:3]
    if tui.menu("\n".join([value[start:end], *below])):  # 光标停在菜单的某一项上
        return value
    return value[:at] + EMPTY_INPUT + value[end:]


def screen_of(box) -> str:
    """最后一屏。"""
    return "\n".join(text_of(box).split("\n")[-SCREEN_LINES:])


def fresh(before: str, now: str) -> str:
    """now 比 before 多出来的：从最后一行（刚敲的那行）起。开头对不上是清了屏、换了全屏程序：就是现在这一屏。"""
    old = before.split("\n")
    kept = "\n".join(old[:-1])
    if now.startswith(kept):
        return now[len(kept):].lstrip("\n")
    # 太长时最前面的会被终端丢掉：在新的里面找回旧的结尾
    lines = now.split("\n")
    same = next((i for i, (a, b) in enumerate(zip(old, lines, strict=False)) if a != b), min(len(old), len(lines)))
    if same and len(old) - same <= SCREEN_LINES:  # 自己画界面的程序：上面的照旧，最底下输入框那几行换掉了
        return "\n".join(lines[same:]).strip("\n")
    tail = "\n".join(old[-6:-1])
    at = now.rfind(tail) if tail.strip() else -1
    return now[at + len(tail):].lstrip("\n") if at >= 0 else "\n".join(now.split("\n")[-SCREEN_LINES:])


def bounds(box, at: int, count: int = 1) -> tuple[float, float, float, float] | None:
    """第 at 个字起的 count 个字在屏幕上的框，画面外的也有。"""
    span = ax.AX.AXValueCreate(ax.AX.kAXValueCFRangeType, (at, count))
    err, got = ax.AX.AXUIElementCopyParameterizedAttributeValue(box, "AXBoundsForRange", span, None)
    ok, rect = ax.AX.AXValueGetValue(got, ax.AX.kAXValueCGRectType, None) if err == 0 and got is not None else (False, None)
    return (rect.origin.x, rect.origin.y, rect.size.width, rect.size.height) if ok and rect is not None else None


def place(text: str, words: str) -> int:
    """words 在哪：先找一行开头就是它的（「070」不会认成货号里的 070），没有再找行里的。都取最后一处；没有是 -1。"""
    at = ("\n" + text).rfind("\n" + words)
    return at if at >= 0 else text.rfind(words)


def origin(box) -> float:
    """第一行现在画在屏幕的哪个高度。滚动时画面对齐到整行，和滚动条说的差几个点，按字的位置算才准。"""
    first = bounds(box, 0)
    if first is None:
        raise LiveError("量不出命令行滚到了哪")
    return first[1]


def asking(box) -> bool:
    """光标停在有字的一行后面：「你的名字: 」「>>> 」「(y/n) 」，在等人回答。"""
    value = ax.attr(box, "AXValue")
    at = ax.selection(box, value, empty=True) if isinstance(value, str) else None
    return at is not None and bool(value[:at[0]].rsplit("\n", 1)[-1].strip())


def words(text: str) -> str:
    """只留字和数字：转圈、飘雪花这类装饰动画不算画面在变，跳动的秒数算。"""
    return re.sub(r"[\W_]+", "", text)


def settings(pid: int) -> str:
    """这个窗口里命令行的设置（stty）：几行几列、按键是不是由程序自己接管。"""
    with suppress(OSError, subprocess.SubprocessError):
        listed = subprocess.run(["ps", "-axo", "ppid=,tty="], capture_output=True, text=True, timeout=3).stdout.splitlines()
        tty = next((r.split()[1] for r in listed if r.split()[:1] == [str(pid)] and "?" not in r), "")
        return subprocess.run(["stty", "-f", f"/dev/{tty}", "-a"], capture_output=True, text=True, timeout=3).stdout
    return ""


def draws_screen(box, pid: int) -> bool:
    """前台程序自己画界面、自己接管按键（对话程序、菜单、编辑器）。光标停在最后一句问话后面的不算（python 的 >>>）。"""
    value = ax.attr(box, "AXValue")
    at = ax.selection(box, value, empty=True) if isinstance(value, str) else None
    if at is None or (not value[at[0]:].strip() and asking(box)):
        return False
    return "-icanon" in settings(pid)


def terminal(pid: int) -> tuple[bool, str | None]:
    """(这个程序里是不是开着命令行, 现在是谁在前台)。前台：空的 = 命令提示符在等下一条；名字 = 还有程序在跑；
    None = 看不出（开着好几个标签页、上一条正在收尾）。"""
    with suppress(OSError, subprocess.SubprocessError, ValueError):
        listed = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid=,tpgid=,tty=,comm="], capture_output=True, text=True, timeout=3)
        rows = [r.split(None, 5) for r in listed.stdout.splitlines()]
        kids = {pid}
        for _ in range(3):  # 终端 → login → shell
            kids |= {int(r[0]) for r in rows if int(r[1]) in kids}
        ttys = {r[4] for r in rows if int(r[0]) in kids and r[4] != "??"}
        if len(ttys) != 1:
            return bool(ttys), None
        here = [r for r in rows if r[4] in ttys]
        ahead = [r for r in here if r[2] == r[3]]
        shell = min((r for r in here if "login" not in r[5]), key=lambda r: int(r[0]), default=None)
        if not ahead or shell is None or any(r[0] == shell[0] for r in ahead):
            return True, ""
        name = ahead[0][5].rsplit("/", 1)[-1]
        return True, None if name.startswith("(") else name  # 括号里的是已经退了、还没收走的
    return False, None


def post_text(pid: int, text: str) -> None:
    for i in range(0, len(text), CHUNK):
        part = text[i:i + CHUNK]
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            Quartz.CGEventKeyboardSetUnicodeString(event, len(part.encode("utf-16-le")) // 2, part)
            Quartz.CGEventPostToPid(pid, event)
            time.sleep(KEY_GAP)


def post_key(pid: int, code: int, flags: int = 0) -> None:
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
        Quartz.CGEventSetFlags(event, flags)
        Quartz.CGEventPostToPid(pid, event)
        time.sleep(KEY_GAP * 3)


class ConsoleMixin:
    """MacApp 的一部分（mixin）：命令行窗口"""

    _win: Any
    _pid: int
    _seen: dict
    _web: Callable[[], bool]
    touch: Callable[[], bool]
    _console_pid = 0  # 这个程序里确实开着命令行（查过一次就记着）
    _console_seen: tuple[Any, str] | None = None  # 上次交回去时的全部内容：之后多出来的才是新的
    _console_line = ""  # 最近一次新内容的第一行（敲的那条命令）
    _console_sent = ""  # 最近敲进去的那句话：整屏重画的程序，从它起才是新内容
    _console_typed: str | None = None  # 敲字以前的内容：按回车前先等敲的字显示出来

    def console(self) -> Any | None:
        """正在用的窗口是命令行时，它的那块文字区。"""
        if self._win is None or self.touch() or self._web():
            return None
        listed = [e for e in self._seen.values() if ax.attr(e, "AXRole") == "AXTextArea"] if self._seen else None
        areas = listed if listed is not None else ax.walk(self._win, lambda e: ax.attr(e, "AXRole") == "AXTextArea")
        return next((e for e in areas if self.is_console(e)), None)

    def is_console(self, element) -> bool:
        """只能看的说明、聊天内容也是改不了的文字区：程序里真开着命令行才算。"""
        if not fixed(element):
            return False
        if self._console_pid != self._pid and terminal(self._pid)[0]:
            self._console_pid = self._pid
        return self._console_pid == self._pid

    def console_text(self) -> str | None:
        """命令行从头到尾的全部内容；不是命令行是 None。"""
        box = self.console()
        return None if box is None else text_of(box)

    def console_all(self) -> str | None:
        """全部内容：占满整屏的程序从它自己的开头翻起，别的就是命令行里现成的全部。"""
        box = self.console()
        if box is None or tui.menu(text_of(box)) or terminal(self._pid)[1] == "" or not draws_screen(box, self._pid):
            return self.console_text()
        rows = self._console_rows()
        got = self._console_pages(box, rows, "", console_pages.ALL_PAGES) if rows else []
        return "\n".join(got) if len(got) > rows else text_of(box)  # 翻不出更多：前文就留在命令行里

    def _console_rows(self) -> int:
        """命令行一屏几行；看不出是 0。"""
        found = re.search(r"(\d+) rows", settings(self._pid))
        return int(found[1]) if found else 0

    def _console_pages(self, box, rows: int, sent: str, pages: int, alive: Alive = lambda: None) -> list[str]:
        def press(key: str) -> None:
            self._console_focus(box)
            post_key(self._pid, *(key_event(key) or (0, 0)))
            time.sleep(POLL)
        return console_pages.collect(lambda: text_of(box).split("\n")[-rows:], press, sent, pages, alive)

    def console_menu(self) -> tui.Menu | None:
        """前台程序正让人选的菜单。已经回到提示符的，画面上留着的旧菜单不算。"""
        box = self.console()
        found = tui.menu(text_of(box)) if box is not None else None
        return found if found is not None and terminal(self._pid)[1] != "" else None

    def console_type(self, box, text: str) -> None:
        """把字敲在提示符后面（换行就是回车）。"""
        self._console_focus(box)
        if self._console_typed is None:
            self._console_typed, self._console_sent = text_of(box), ""
        self._console_sent += text
        inside = "\n" in text and terminal(self._pid)[1] != "" and draws_screen(box, self._pid)
        for i, line in enumerate(text.split("\n")):
            if i and inside:  # 对话程序里回车就发出去了：换行用 ctrl+j，还在同一条里
                post_key(self._pid, *(key_event("ctrl+j") or (RETURN, 0)))
            elif i:
                self.console_key(box, RETURN)
            post_text(self._pid, line)

    def console_key(self, box, code: int, flags: int = 0) -> None:
        self._console_focus(box)
        before, self._console_typed = self._console_typed, None
        if before is not None:
            self._wait_echo(box, before)
            if code == RETURN and draws_screen(box, self._pid) and terminal(self._pid)[1] != "":
                time.sleep(ENTER_GAP)
        if self._console_seen is None or self._console_seen[0] != box:
            self._console_seen = (box, before if before is not None else text_of(box))
        post_key(self._pid, code, flags)

    def _console_focus(self, box) -> None:
        ax.AX.AXUIElementSetAttributeValue(self._win, "AXMain", True)
        ax.AX.AXUIElementSetAttributeValue(box, "AXFocused", True)

    @staticmethod
    def _wait_echo(box, before: str) -> None:
        """敲的字都显示出来了再按键。不回显的（密码、全屏程序）等到点就按。"""
        end, last, since = time.monotonic() + TAKEN_WAIT, before, time.monotonic()
        while time.monotonic() < end:
            now = text_of(box)
            if now != last:
                last, since = now, time.monotonic()
            elif now != before and time.monotonic() - since >= POLL * 2:
                return
            time.sleep(POLL)

    def console_output(self, wait: float, alive: Alive = lambda: None, watch: str = "") -> tuple[str, str | None, str]:
        """等到出完（最多 wait 秒），返回 (上次以后新出来的内容, 还在前台的程序, 在等什么)。
        在等什么：空 = 没在等；line = 问了一句，等人回答；menu = 停在选择菜单上；screen = 自己画界面的程序停下来了。
        watch：新内容里一出现这几个字就回来。"""
        box = self.console()
        if box is None:
            raise LiveError("现在的窗口不是命令行")
        known = self._console_seen
        before = known[1] if known is not None and known[0] == box else ""
        began = time.monotonic()
        end = began + wait
        last, since = text_of(box), time.monotonic()
        same = since  # since：字没变了多久；same：连符号也没变（进度点一个个冒出来也算在动）
        running: str | None = None
        ask = ""

        def waiting() -> str:
            if running == "":
                return ""
            if tui.menu(last):
                return "menu"
            return "screen" if draws_screen(box, self._pid) else "line" if asking(box) else ""
        while True:
            alive()
            time.sleep(POLL)
            now, at = text_of(box), time.monotonic()
            if now != last:
                if words(now) != words(last):
                    since = at
                last, same = now, at
                if watch and watch in fresh(before, now).partition("\n")[2]:  # 第一行是敲的命令，不算
                    running = terminal(self._pid)[1]
                    break
            if at - since >= STILL:
                running = terminal(self._pid)[1]
                ask = waiting()
                quiet = {"line": QUIET, "menu": MENU_QUIET, "screen": SCREEN_QUIET}.get(ask, wait + 1)
                if words(text_of(box)) == words(last) and (running == "" or at - (same if ask == "line" else since) >= quiet):
                    break
            if at > end and at - since < SCREEN_QUIET and end < began + SCREEN_WAIT and draws_screen(box, self._pid):
                end = began + SCREEN_WAIT
            elif at > end:
                running = terminal(self._pid)[1]
                ask = waiting() if at - since >= SCREEN_QUIET else ""
                last = text_of(box)
                break
        out = fresh(before, last)
        if ask in ("screen", "menu") and self._console_sent:  # 整屏重画的：只取这一句以后的；比一屏长就往上翻
            rows = self._console_rows()
            got = console_pages.since(last.split("\n")[-rows:], self._console_sent) if rows else None
            if got is None and rows and ask == "screen" and len(before.split("\n")) == len(last.split("\n")):
                got = self._console_pages(box, rows, self._console_sent, console_pages.ANSWER_PAGES, alive)
                last = text_of(box)
            out = "\n".join(got) if got else out
        self._console_seen = (box, last)
        if wrote := out.partition("\n")[0].strip():
            self._console_line = wrote
        return out, running, ask

    def console_bar(self) -> Any | None:
        box = self.console()
        area = ax.attr(box, "AXParent") if box is not None else None
        return ax.attr(area, "AXVerticalScrollBar") if area is not None else None

    def console_span(self, start: str, end: str) -> tuple[float, float, int]:
        """从写着 start 的那行到写着 end 的那行：在全部内容里的上下边（点）、一共几行。
        没写 start 从最近那条命令起，没写 end 到最后。同样的字有好几处，取最后那处。"""
        box = self.console()
        text = ax.attr(box, "AXValue") if box is not None else None
        if not isinstance(text, str):
            raise LiveError("现在的窗口不是命令行")
        full = len(text.rstrip())
        last = place(text, end) if end else full - 1
        if last < 0:
            raise LiveError(f"命令行里没有「{end}」：end 照里面的原字写")
        stop = text.find("\n", last)
        stop = full if stop < 0 else min(stop, full)
        want = start or self._console_line
        first = place(text[:stop], want) if want else 0
        if first < 0:
            raise LiveError(f"命令行里没有「{want}」：start 照里面的原字写")
        first = text.rfind("\n", 0, first) + 1
        while stop > first and text[stop - 1].isspace():
            stop -= 1

        def unit(at: int) -> int:  # 系统按 UTF-16 数位置
            return len(text[:at].encode("utf-16-le")) // 2
        top, bottom = bounds(box, unit(first)), bounds(box, unit(max(first, stop - 1)))
        if top is None or bottom is None:
            raise LiveError("量不出这几行在哪")
        zero = origin(box)
        return top[1] - zero, bottom[1] + bottom[3] - zero, text.count("\n", first, stop) + 1

    def console_scroll_at(self) -> float:
        """现在最上面是第几点。"""
        box = self.console()
        view = ax.frame_of(ax.attr(box, "AXParent")) if box is not None else None
        return view[1] - origin(box) if view is not None else 0.0

    def console_scroll(self, offset: float) -> tuple[float, tuple[float, float, float, float]]:
        """滚到 offset（点）在最上面；返回实际滚到了哪、看得见的那块在屏幕上的框。"""
        box, bar = self.console(), self.console_bar()
        view = ax.frame_of(ax.attr(box, "AXParent")) if box is not None else None
        frame = ax.frame_of(box) if box is not None else None
        if view is None or frame is None:
            raise LiveError("看不出命令行滚到了哪")
        room = frame[3] - view[3]
        if bar is not None and room > 0:
            ax.AX.AXUIElementSetAttributeValue(bar, "AXValue", max(0.0, min(1.0, offset / room)))
        return view[1] - origin(box), (view[0], view[1], min(view[2], frame[2]), view[3])
