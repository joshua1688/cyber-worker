"""Discord Bot：REST 发消息到指定频道；收消息轮询该频道的新消息（REST polling，不用 Gateway 长连接）。
需要在 Developer Portal 打开 Message Content Intent，否则读不到消息正文。"""
from __future__ import annotations

from cyber_worker.engine.ports.notify import Notice, NotifyError

from .base import TwoWay
from .http import call, plain

API = "https://discord.com/api/v10"
POLL = 3  # 轮询间隔（秒）


class DiscordBot(TwoWay):
    """target 即频道 ID（添加时填好），所以不需要绑定这一步。"""

    def __init__(self, token: str, channel: str, target: str = "", on_bind=None):
        channel = channel.strip()
        if not channel.isdigit():
            raise NotifyError("频道 ID 是一串数字：打开开发者模式后右键频道「复制频道 ID」")
        super().__init__(channel, on_bind)
        self.token, self.channel, self.me = token.strip(), channel, ""

    def _api(self, method: str, path: str, body: dict | None = None) -> dict | list:
        return call(method, API + path, body, headers={"Authorization": f"Bot {self.token}"})

    def check(self) -> None:
        self.me = str(self._api("GET", "/users/@me").get("id", ""))
        self._api("GET", f"/channels/{self.channel}")

    def _send_to(self, target: str, notice: Notice) -> None:
        self._api("POST", f"/channels/{target}/messages", {"content": plain(notice)[:2000]})

    def _listen(self) -> None:
        last = ""
        try:
            got = self._api("GET", f"/channels/{self.channel}/messages?limit=1")
            last = got[0]["id"] if got else ""
        except (NotifyError, KeyError, IndexError, TypeError) as e:
            self._set("error", str(e))
        while not self._stop.wait(POLL):
            try:
                got = self._api("GET", f"/channels/{self.channel}/messages?limit=20" + (f"&after={last}" if last else ""))
            except NotifyError as e:
                self._set("error", str(e))
                continue
            self._set("connected")
            for m in sorted(got or [], key=lambda m: int(m["id"])):
                last = m["id"]
                author = m.get("author") or {}
                if not author.get("bot") and author.get("id") != self.me and m.get("content"):
                    self._heard(m["content"], self.channel)
