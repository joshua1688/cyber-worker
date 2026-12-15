"""仅推送渠道：自定义 Webhook（HTTP POST JSON）与企业微信群机器人（Webhook，markdown 消息）。"""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from cyber_worker.engine.markup import without_images
from cyber_worker.engine.ports.notify import Notice, NotifyError

from .base import PushOnly
from .http import call, cover_of, too_big
from .render import PLAIN, WECOM, pace, sequence

MAX_IMAGE = 2 << 20  # 企业微信图片消息上限 2 MB
WECOM_IMAGES = 4     # 一次最多跟几张图（群机器人每分钟 20 条）


def _https(url: str) -> str:
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        raise NotifyError("地址要以 https:// 开头")
    return url


class CustomWebhook(PushOnly):
    """POST {event, title, text, markdown, link, image, images, buttons}；接收端自己决定怎么展示。
    text 是纯文本兜底，markdown 是带排版的正文；图片只给文件名（本机路径对接收端没用）。"""

    def __init__(self, url: str):
        super().__init__()
        self.url = _https(url)

    def _send(self, notice: Notice) -> None:
        call("POST", self.url, {"event": notice.kind, "title": notice.title,
                                "text": "\n\n".join(PLAIN.blocks(without_images(notice.whole))) if notice.whole else "",
                                "markdown": notice.whole, "bubbles": list(notice.bubbles), "link": notice.link,
                                "image": Path(notice.image).name if notice.image else "",
                                "images": [Path(x).name for x in notice.pictures],
                                "videos": [Path(x).name for x in notice.videos],
                                "files": [Path(x).name for x in notice.files],
                                "buttons": [{"label": b.label, "reply": b.reply} for b in notice.buttons]})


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
        """按先后发：markdown（按 4096 字节分条）、图（一张一条，一次最多 WECOM_IMAGES 张）；
        群机器人发不了视频（封面 + 说明），收不到回复，按钮不画。"""
        body = notice.markdown + (f"\n\n[打开]({notice.link})" if notice.link else "")
        sent = 0
        for kind, what in sequence(notice, WECOM, body):
            if kind == "text":
                pace(what)
                self._post({"msgtype": "markdown", "markdown": {"content": what}})
                continue
            if kind == "files":  # 群机器人发不了文件：一句说明
                for f in what:  # type: ignore[attr-defined]
                    self._post({"msgtype": "markdown", "markdown": {"content": too_big(f, 0, "群机器人")}})
                continue
            if kind == "videos":
                for v in what:  # type: ignore[attr-defined]
                    self._post({"msgtype": "markdown", "markdown": {"content": too_big(v, 0, "群机器人")}})
                what = [c for c in (cover_of(v) for v in what) if c]  # type: ignore[attr-defined]
            if kind == "sticker":  # 表情包：一张图
                pace(what)
                what = [str(what)]
            for path in what:  # type: ignore[attr-defined]
                if sent >= WECOM_IMAGES:
                    break
                try:
                    data = Path(path).read_bytes()
                except OSError:
                    continue
                if len(data) <= MAX_IMAGE:
                    self._post({"msgtype": "image", "image": {"base64": base64.b64encode(data).decode(),
                                                              "md5": hashlib.md5(data).hexdigest()}})
                    sent += 1


