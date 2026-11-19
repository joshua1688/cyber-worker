"""Telegram Bot API：长轮询（getUpdates long polling）收消息，sendMessage 发消息。"""
from __future__ import annotations

from cyber_worker.engine.ports.notify import Notice, NotifyError

from .base import TwoWay
from .http import call, plain

API = "https://api.telegram.org/bot{token}/{method}"
POLL = 25  # 长轮询超时（秒）


class TelegramBot(TwoWay):
    def __init__(self, token: str, target: str = "", on_bind=None):
        super().__init__(target, on_bind)
        self.token = token.strip()
        if ":" not in self.token:
            raise NotifyError("Bot Token 格式不对：在 @BotFather 那里复制整串（数字:字母）")

    def _api(self, method: str, body: dict | None = None, timeout: float = 15) -> dict:
        r = call("POST", API.format(token=self.token, method=method), body or {}, timeout=timeout)
        if not r.get("ok", False):
            raise NotifyError(f"Telegram 没收下：{r.get('description', '')}")
        return r

    def check(self) -> None:
        self._api("getMe")

    def _send_to(self, target: str, notice: Notice) -> None:
        self._api("sendMessage", {"chat_id": target, "text": plain(notice), "disable_web_page_preview": True})

    def _listen(self) -> None:
        offset = 0
        while not self._stop.is_set():
            try:
                r = self._api("getUpdates", {"offset": offset, "timeout": POLL, "allowed_updates": ["message"]},
                              timeout=POLL + 10)
            except NotifyError as e:
                self._set("error", str(e))
                self._stop.wait(5)
                continue
            for u in r.get("result", []):
                offset = max(offset, u["update_id"] + 1)
                m = u.get("message") or {}
                chat = str((m.get("chat") or {}).get("id", ""))
                if m.get("text") and (not self.target or chat == self.target):
                    self._heard(m["text"], chat)
