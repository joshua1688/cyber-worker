"""把打好码的截图贴进刚打开的网页表单：等页面出来、选中占位那一行、粘贴、等它传完。只贴，不提交。

用户同时在动鼠标、打字也照贴：光标由程序直接放到占位那一行，粘贴键只发给那个浏览器，不经过用户的键盘。
用户切到别处就等他回到那个页面；又复制了别的，就借用一下剪贴板再还给他。
页面、那一行、选中的字有一样对不上就不按键：贴错地方就是把图发给了别人。
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Protocol

from cyber_worker.automation.executor import Executor
from cyber_worker.automation.runner import Cancelled, Gate, UserInterrupted

log = logging.getLogger(__name__)

DONE, NO_PAGE, CHANGED, BUSY, FAILED, REMOVED = "done", "no_page", "changed", "busy", "failed", "removed"
GIVE_UP = 120.0  # 秒；从打开页面算起，这么久还没贴上才放弃（要先登录、切走了都在里面等）
STEADY = 1.0  # 框出来这么久才动手：刚出来时脚本还没接上，贴了没反应
TAKEN_WAIT = 8.0  # 按下粘贴以后，框里多久该有变化
UPLOAD_WAIT = 45.0
SETTLE = 2.0  # 传完后图要在框里留住这么久才算贴好：页面脚本接上时会把框恢复成网址里带的内容，图就没了
TRIES = 3
POLL = 0.25
UPLOADING = "Uploading"  # 传的时候页面在框里写的占位字
SAME = 0.5  # 框里有这么多行和填进去的一样，才是这一份（用户可能改过几个字；浏览器里可能还开着以前的）


@dataclass(frozen=True)
class Target:
    url: str  # 网页地址的开头
    holder: str  # 框里的占位行：贴的时候换掉它
    marker: str = ""  # 要贴的那个框里有这几个字；不写就是表单最后一个多行框
    lines: tuple[str, ...] = ()  # 填进这个框的内容：认是不是这一份

    def fits(self, text: str) -> bool:
        return not self.lines or sum(x in text for x in self.lines) >= len(self.lines) * SAME


class PageForm(Protocol):
    """最前面那个浏览器窗口里的网页表单。"""

    def available(self) -> bool:
        """这台电脑上能不能读网页、发按键。"""
        ...

    def clipboard(self) -> int | None:
        """剪贴板现在是第几次的内容；里面不是图片是 None。"""
        ...

    def picture(self) -> bytes | None:
        """剪贴板里的图。"""
        ...

    def lend(self, picture: bytes) -> Callable[[], None]:
        """剪贴板先换成这张图；调用返回的函数还回原来的内容（中间用户又复制了新的就不动）。"""
        ...

    def text(self, target: Target) -> str | None:
        """最前面的窗口正显示那个网页时，要贴的框里的字；没有是 None。"""
        ...

    def paste_over(self, target: Target) -> bool:
        """选中占位那一行，核对选对了，再给这个浏览器发一次粘贴键；没选对就不按，返回 False。"""
        ...


def paste_picture(form: PageForm, executor: Executor, target: Target, mark: int, *,
                  clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> str:
    """mark：放好截图那时的 clipboard()。"""
    start = clock()
    picture = form.picture() if form.clipboard() == mark else None
    got, tries = (CHANGED, 0) if picture is None else _paste(form, executor, target, picture, mark, start + GIVE_UP, clock, sleep)
    log.log(logging.INFO if got == DONE else logging.WARNING, "贴反馈截图：%s，按了 %d 次粘贴，用了 %.1f 秒", got, tries,
            clock() - start)
    return got


def _paste(form: PageForm, executor: Executor, target: Target, picture: bytes, mark: int, end: float,
           clock, sleep) -> tuple[str, int]:
    tries, why = 0, NO_PAGE
    while tries < TRIES:
        ready = _ready(form, target, end, clock, sleep)
        if ready != DONE:
            return (why if ready == NO_PAGE else ready), tries
        give_back: list[Callable[[], None]] = []

        def job(gate: Gate, back: list[Callable[[], None]] = give_back) -> bool:
            gate.check()  # 只认急停
            if form.clipboard() != mark:
                back.append(form.lend(picture))
            return form.paste_over(target)

        try:
            # 不等用户停手（0 秒）；正有工作流在用鼠标键盘就排在它后面
            future = executor.submit(job, resume_after_idle_sec=0)
            try:
                pressed = future.result(timeout=max(1.0, end - clock()))
            except FutureTimeout:
                future.cancel()
                return BUSY, tries
            except (UserInterrupted, Cancelled):
                return BUSY, tries
            if not pressed:  # 那一刻正好切走、正在打字：重来
                sleep(POLL)
                continue
            tries, why = tries + 1, FAILED
            taken = _wait(form, target, TAKEN_WAIT, lambda t: target.holder not in t, clock, sleep)
        finally:
            for restore in give_back:
                restore()
        if taken:
            kept = _kept(form, target, clock, sleep)
            if kept is not None:
                return (DONE if kept else FAILED), tries
            log.info("贴反馈截图：页面把框恢复成原样，图没了，重贴")
    return FAILED, tries


def _kept(form: PageForm, target: Target, clock, sleep) -> bool | None:
    """等它传完，再看图留住了没有。None：占位那一行又回来了，要重贴；False：到时间还没传完。"""
    end, since = clock() + UPLOAD_WAIT, None
    while clock() < end:
        now = form.text(target)
        if now is None or not target.fits(now) or UPLOADING in now:  # 用户切走了：接着等他回来
            since = None
        elif target.holder in now:
            return None
        else:
            since = clock() if since is None else since
            if clock() - since >= SETTLE:
                return True
        sleep(POLL)
    return False


def _ready(form: PageForm, target: Target, end: float, clock, sleep) -> str:
    """等到那个页面在最前面、占位那一行在框里。"""
    since = removed = None
    while clock() < end:
        now = form.text(target)
        if now is None or not target.fits(now):
            since = removed = None
        elif target.holder in now:
            since, removed = clock() if since is None else since, None
            if clock() - since >= STEADY:
                return DONE
        else:  # 框在、那一行没了：用户自己删的，就是不要图了
            since, removed = None, clock() if removed is None else removed
            if clock() - removed >= STEADY * 2:
                return REMOVED
        sleep(POLL)
    return NO_PAGE


def _wait(form: PageForm, target: Target, seconds: float, ok: Callable[[str], bool], clock, sleep) -> bool:
    end = clock() + seconds
    while clock() < end:
        now = form.text(target)  # 用户切走了是 None：接着等他回来
        if now is not None and target.fits(now) and ok(now):
            return True
        sleep(POLL)
    return False
