"""手机 App 渠道：推送先放在这里，手机那头开着的长连接（routes/phone_app 的 notices）按编号来取，画成系统通知。

提醒什么、怎么写、按钮回什么都由分发器定，和 Telegram 一样；这里只把 Notice 变成手机画得出的一条。
编号用毫秒时间，工作室重启以后照样往大走：手机记着取到哪条，断开再连上能补上这段时间漏掉的。
"""
from __future__ import annotations

import threading
import time
from collections import deque
from pathlib import Path

from cyber_worker.engine.ports.notify import ASK, Notice
from cyber_worker.engine.voice.humanize import STICKER_MARK

from .base import PushOnly
from .render import PLAIN
from .render import plain as plain_text

BOT_ID = "phone"
SOURCE = "手机"
KEEP = 50                # 最多留几条给断开的手机补
KEEP_FOR = 12 * 3600.0   # 更早的不补了：过时的提醒只会添乱
TEXT_MAX = 1500          # 通知里的字；完整的在 App 的聊天里
BUTTONS_MAX = 3          # 安卓一条通知最多三个按钮


class PhoneChannel(PushOnly):
    SAYS_START = False  # 派了活不另发「开始做」：手机上刚说的话，App 里看得到

    def __init__(self) -> None:
        super().__init__()
        self._items: deque[dict] = deque(maxlen=KEEP)
        self._lock = threading.Lock()
        self._last = 0
        self._asking: set[str] = set()  # 在等回答的那几件事：答过了就让手机收掉那条通知
        self.closed = False

    # ---------- 分发器往里放 ----------
    def _send(self, notice: Notice) -> None:
        item = item_of(notice)
        if not item["text"] and not item["image"]:
            return
        if notice.kind == ASK and notice.run_id:
            self._asking.add(notice.run_id)
        self._put(item)

    def event(self, kind: str, payload: dict) -> None:
        """助手的事件：等着回答的那件事又动起来了（在别处答过了、停了）→ 收掉手机上的那条提问。"""
        run_id = str(payload.get("run_id", ""))
        if run_id in self._asking and (kind == "end" or (kind == "status" and payload.get("phase") != "wait")):
            self._asking.discard(run_id)
            self._put({"gone": run_id})

    def _put(self, item: dict) -> None:
        with self._lock:
            self._last = max(self._last + 1, int(time.time() * 1000))
            self._items.append({"id": self._last, **item})

    # ---------- 手机来取 ----------
    def now(self) -> int:
        with self._lock:
            return max(self._last, int(time.time() * 1000) - 1)

    def since(self, after: int) -> list[dict]:
        """编号在 after 后面的；本地图片路径不给出去，换成有没有图。"""
        oldest = (time.time() - KEEP_FOR) * 1000
        with self._lock:
            got = [x for x in self._items if x["id"] > after and x["id"] > oldest]
        return [{**x, "image": True} if x.get("image") else {k: v for k, v in x.items() if k != "image"} for x in got]

    def image(self, item_id: int) -> Path | None:
        with self._lock:
            path = next((x.get("image") for x in self._items if x["id"] == item_id), None)
        return Path(path) if path and Path(path).is_file() else None

    def stop(self) -> None:
        self.closed = True


def item_of(notice: Notice) -> dict:
    """Notice → 手机上的一条：字、一张图、按钮。登录链接这种要打开网页的按钮不给：点通知进 App 就能填。"""
    words = [PLAIN_JOIN.join(PLAIN.blocks(b)) for b in notice.bubbles if b != STICKER_MARK]
    body = plain_text(Notice(notice.kind, "" if notice.kind == ASK else notice.title, body=notice.markdown, link=notice.link)) \
        if notice.markdown or notice.title else ""
    extra = [f"[视频：{Path(p).stem}]" for p in notice.videos] + [f"[文件：{Path(p).name}]" for p in notice.files]
    text = "\n".join(x for x in (*words, body, *extra) if x.strip())
    buttons = [b for b in notice.buttons if not b.url]
    usable = buttons if len(buttons) == len(notice.buttons) <= BUTTONS_MAX else []  # 放不下就都不放：少一个会以为只有这几项
    return {"kind": notice.kind, "text": text[:TEXT_MAX], "run": notice.run_id, "image": next(iter(notice.pictures), ""),
            "buttons": [{"label": b.label, "reply": b.reply} for b in usable]}


PLAIN_JOIN = "\n"
