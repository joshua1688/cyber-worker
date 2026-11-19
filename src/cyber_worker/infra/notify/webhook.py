"""仅推送渠道：自定义 Webhook（HTTP POST JSON）与企业微信群机器人（Webhook，markdown 消息）。"""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from cyber_worker.engine.ports.notify import Notice, NotifyError

from .base import PushOnly
from .http import call

MAX_IMAGE = 2 << 20  # 企业微信图片消息上限 2 MB


def _https(url: str) -> str:
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        raise NotifyError("地址要以 https:// 开头")
    return url


class CustomWebhook(PushOnly):
    """POST {event, title, text, link, image}；接收端自己决定怎么展示。"""

    def __init__(self, url: str):
        super().__init__()
        self.url = _https(url)

    def _send(self, notice: Notice) -> None:
        call("POST", self.url, {"event": notice.kind, "title": notice.title, "text": notice.text,
                                "link": notice.link, "image": Path(notice.image).name if notice.image else ""})


class WeComRobot(PushOnly):
    """企业微信群机器人：markdown 文本；有缩略图时再发一条图片消息（base64 + md5）。"""

    def __init__(self, url: str):
        super().__init__()
        self.url = _https(url)
        if "qyapi.weixin.qq.com" not in self.url:
            raise NotifyError("不像企业微信群机器人的地址：在群设置 › 群机器人里复制 Webhook 地址")

    def _post(self, body: dict) -> None:
        r = call("POST", self.url, body)
        if r.get("errcode", 0) != 0:
            raise NotifyError(f"企业微信没收下：{r.get('errmsg', '')}")

    def _send(self, notice: Notice) -> None:
        text = f"**{notice.title}**" + (f"\n{notice.text}" if notice.text else "")
        if notice.link:
            text += f"\n[打开]({notice.link})"
        self._post({"msgtype": "markdown", "markdown": {"content": text}})
        if notice.image:
            try:
                data = Path(notice.image).read_bytes()
            except OSError:
                return
            if len(data) <= MAX_IMAGE:
                self._post({"msgtype": "image", "image": {"base64": base64.b64encode(data).decode(),
                                                          "md5": hashlib.md5(data).hexdigest()}})


