"""渠道基类：仅推送（push-only）与双向（two-way）。双向渠道第一次收到用户消息时绑定会话（target），之后主动推送发到这里。"""
from __future__ import annotations

import threading
from collections.abc import Callable

from cyber_worker.engine.ports.notify import Inbound, Notice, NotifyError

BIND_HINT = "给机器人发一句话就连好了"
WELCOME = "连好了。以后有事在这里找你，也可以直接在这里给我派活。"


class PushOnly:
    two_way = False

    def __init__(self):
        self._state = ("connected", "")

    @property
    def state(self) -> tuple[str, str]:
        return self._state

    def send(self, notice: Notice) -> None:
        try:
            self._send(notice)
        except NotifyError as e:
            self._state = ("error", str(e))
            raise
        self._state = ("connected", "")

    def _send(self, notice: Notice) -> None:
        raise NotImplementedError

    def start(self, on_message: Callable[[Inbound], None]) -> None:
        pass

    def stop(self) -> None:
        pass


class TwoWay:
    """target：已绑定的会话；on_bind(target)：第一次绑定时回调（工作室把它存进配置）。"""
    two_way = True

    def __init__(self, target: str = "", on_bind: Callable[[str], None] | None = None):
        self.target, self.on_bind = target, on_bind
        self._state = ("connected", "") if target else ("binding", BIND_HINT)
        self._stop = threading.Event()
        self._on_message: Callable[[Inbound], None] | None = None

    @property
    def state(self) -> tuple[str, str]:
        return self._state

    def _set(self, state: str, text: str = "") -> None:
        self._state = (state, text)

    def send(self, notice: Notice) -> None:
        if not self.target:
            raise NotifyError(f"还没绑定：{BIND_HINT}")
        try:
            self._send_to(self.target, notice)
        except NotifyError as e:
            self._set("error", str(e))
            raise
        self._set("connected")

    def reply(self, target: str, text: str) -> None:
        """回复一条消息（发到这条消息来的会话）。"""
        self._send_to(target or self.target, Notice("reply", text))

    def _send_to(self, target: str, notice: Notice) -> None:
        raise NotImplementedError

    def _heard(self, text: str, target: str) -> None:
        """收到用户消息：没绑定就先绑定并发欢迎语，再交给分发器。"""
        if not self.target and target:
            self.target = target
            self._set("connected")
            if self.on_bind is not None:
                self.on_bind(target)
            try:
                self._send_to(target, Notice("reply", WELCOME))
            except NotifyError:
                pass
        if self._on_message is not None and text.strip():
            self._on_message(Inbound(text.strip(), target))

    def start(self, on_message: Callable[[Inbound], None]) -> None:
        self._on_message = on_message
        self._stop.clear()
        threading.Thread(target=self._listen, daemon=True, name=f"notify-{type(self).__name__}").start()

    def _listen(self) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        self._stop.set()
