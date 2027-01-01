"""做完一件事以后的后台模型请求（判断办没办成、猜下一句、整理记忆和经验）和前缀缓存预热的先后。

都给你的下一句让路：一起读的时候，那一句的第一个字要等 22–48 秒，单独读只要 10 秒（实测）。

本地模型服务的几个槽位共用一份缓存，来一个新请求就可能把规划那段长前缀挪走；下次再用要先搬回来，
实测要等几十秒。所以等这些请求都问完、手上没活了再预热：搬回来这段时间落在后台，不落在你的下一句上。

交差的那一刻另外先预热一次（free_context）：刚做完的那件自己就占着八九万词元，几个槽位一共不到十万，
下一句话一来装不下，服务会把整段清掉、从头读一分多钟；收回到固定的开头只要一两秒。"""
from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, suppress
from typing import Any

from cyber_worker.engine.ports.llm import LLMCancelled, cancel_event


class Upkeep:
    # 用到的 LiveRunner 的东西
    _lock: threading.Lock
    _busy: Callable[[], list]
    rewarm: Callable[[], object] | None
    free_context: Callable[[], object] | None
    turn_over: Callable[[str], object] | None
    idle_ask: Callable[[], AbstractContextManager[None]]

    def _upkeep_init(self) -> None:
        self._upkeeping = 0  # 正在问、马上要问的后台请求有几个
        self.unread = False  # 启动时没预热（新用户）：回完第一句再读

    def _upkeep(self, fn: Callable[..., object], *args) -> Callable[[], None]:
        """登记一个后台请求，给出真正去做的函数（交给线程跑）。登记在开线程之前：不然前一个刚问完，
        后一个还没来得及登记，就提前预热了。"""
        with self._lock:
            self._upkeeping += 1

        def go() -> None:
            try:
                fn(*args)
            finally:
                with self._lock:
                    self._upkeeping -= 1
                self._rewarm()
        return go

    def _ask_aside(self, fn: Callable[..., Any], *args) -> Any:
        """问一次可以让路的：空着才开始，你一说话就断开，抛 LLMCancelled。和你的下一句一起读的话，那一句要多等半分钟。"""
        with self.idle_ask():
            got = fn(*args)
            stop = cancel_event()
            if stop is not None and stop.is_set():  # 调用方常把叫停当成没答上来：在这里分清
                raise LLMCancelled("给你的下一句让路")
        return got

    def working(self) -> bool:
        """有帮手在干活，或者后台还有要问的。"""
        with self._lock:
            return bool(self._upkeeping or self._busy())

    def _free_context(self, task: str = "") -> None:
        """这件刚做完：排队的位置让出来；别的都没在干，就马上收回它占的上下文。"""
        if self.turn_over is not None:
            with suppress(Exception):
                self.turn_over(task)
        with self._lock:
            others = self._upkeeping or len(self._busy()) > 1
        if self.free_context is None or others:
            return
        with suppress(Exception):
            self.free_context()

    def _after_run(self, asked: bool) -> None:
        """一件事收完尾。asked：它用过那段长提示，后台还有要问的，由最后一个问完的去预热。
        闲聊用不到那段，不用重读；只有启动时没读过的，回完第一句补上。"""
        if asked or self.unread:
            self.unread = False
            self._rewarm()

    def _rewarm(self) -> None:
        """后台请求都问完了、没有帮手在干活：预热。你又说话了就不预热，先回你；那件做完会再来一次。"""
        if self.rewarm is None or self.working():
            return
        with suppress(Exception):  # 没预热上只是下一件第一步慢一点
            self.rewarm()
