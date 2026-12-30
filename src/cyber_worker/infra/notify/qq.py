"""QQ 官方机器人（QQ 开放平台 API v2）：收消息走 WebSocket 网关（Gateway），发消息走 REST。
私聊（C2C）和群里 @ 机器人都能用；target 写成「c2c:用户 openid」或「group:群 openid」。

平台规则（照官方文档）：
- 被动回复（passive reply）：回复必须带上用户那条消息的 msg_id，私聊 60 分钟内、群里 5 分钟内，每条最多回 REPLY_MAX 次；
  超出就只能发主动消息（每月额度很少，多半发不出去）。所以一次推送尽量合成一条字，图另发。
- 消息发出去改不了（没有 edit 接口）：EDITS = False，不发会一直改的状态消息。
- 按钮（keyboard）要另外申请权限：选项写成「回「1」「2」就行」。
"""
from __future__ import annotations

import base64
import json
import threading
import time
from pathlib import Path
from typing import Any

from cyber_worker.engine.links import find_links
from cyber_worker.engine.ports.notify import Notice, NotifyError

from .base import TwoWay
from .http import call, cover_of, each, failed_text, fetch, read_image, too_big
from .render import PLAIN, sequence

API = "https://api.sgroup.qq.com"
TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"
TOKEN_MARGIN = 60                        # access token 提前这么多秒刷新
INTENTS = 1 << 25                        # GROUP_AND_C2C_EVENT：私聊消息 + 群里 @ 机器人
REPLY_MAX = 5                            # 同一条用户消息最多被动回复几次
REPLY_WINDOW = {"c2c": 60 * 60, "group": 5 * 60}  # 被动回复的时限（秒）
TEXT_MAX = 2000                          # 一条字最多多少（超出拆成几条，每条都占一次回复）
IMAGE_MAX = 10 << 20
VIDEO_MAX = 20 << 20
IMAGES_MAX = 3                           # 一次推送最多跟几张图（每张占一次回复，要给字留位置）
RESTART_GAP = (2, 5, 15, 30, 60)         # 网关断了以后的重连退避（秒）
BAD_LOGIN = (4004, 4914, 4915)           # 网关关闭码：token 不对 / 机器人下架 / 封禁
NO_INTENT = (4013, 4014)                 # 网关关闭码：没有订阅这类事件的权限
NO_LINKS = "QQ 不让发带网址的消息"
OUT_OF_REPLIES = "QQ 只能在你发消息后一会儿内回几条，这条没发出去：在电脑上的助手里看"


class QQBot(TwoWay):
    """ident = AppID，secret = AppSecret。"""

    def __init__(self, ident: str, secret: str, target: str = "", on_bind=None):
        super().__init__(target, on_bind)
        self.ident, self.secret = ident.strip(), secret.strip()
        if not self.ident or not self.secret:
            raise NotifyError("两项都要填")
        self._token, self._token_until = "", 0.0
        self._ws: Any = None
        self._session, self._seq = "", None
        self._lock = threading.Lock()
        # 每个会话最近一条用户消息：被动回复要带它的编号。target → [msg_id, 收到的时间, 已回几次]
        self._last: dict[str, list] = {}

    # ---------- 凭据 ----------

    def token(self) -> str:
        if self._token and time.time() < self._token_until:
            return self._token
        r = call("POST", TOKEN_URL, {"appId": self.ident, "clientSecret": self.secret})
        if not r.get("access_token"):
            raise NotifyError(f"QQ 不认这组 AppID / AppSecret：{r.get('message', '')}".rstrip("："))
        self._token = str(r["access_token"])
        self._token_until = time.time() + max(60, int(r.get("expires_in") or 7200) - TOKEN_MARGIN)
        return self._token

    def _api(self, method: str, path: str, body: dict | None = None, timeout: float = 10) -> dict:
        try:
            r = call(method, API + path, body, timeout=timeout,
                     headers={"Authorization": f"QQBot {self.token()}", "X-Union-Appid": self.ident})
        except NotifyError as e:  # 4xx 的正文是 {code, message}：换成一句人话
            _, _, detail = str(e).partition("：")
            try:
                got = json.loads(detail)
            except ValueError:
                raise e from None
            raise NotifyError(plain_error(got)) from e
        if isinstance(r, dict) and r.get("code") and not r.get("id"):
            raise NotifyError(plain_error(r))
        return r if isinstance(r, dict) else {}

    def check(self) -> None:
        self.token()
        self._api("GET", "/gateway")

    # ---------- 收消息：WebSocket 网关 ----------

    def _listen(self) -> None:
        from websockets.exceptions import ConnectionClosed
        from websockets.sync.client import connect
        fails = 0
        while not self._stop.is_set():
            try:
                url = str(self._api("GET", "/gateway").get("url", ""))
                with connect(url, open_timeout=15, close_timeout=2) as ws:
                    self._ws = ws
                    self._session_loop(ws)
                fails = 0
            except ConnectionClosed as e:
                code = getattr(e.rcvd, "code", 0) if e.rcvd else 0
                if code in BAD_LOGIN:
                    self._set("error", "QQ 不认这组 AppID / AppSecret，或机器人被下架了：到 QQ 开放平台看一下")
                    self._session = ""
                elif code in NO_INTENT:
                    self._set("error", "这个机器人没有收私聊 / 群消息的权限：到 QQ 开放平台的「事件订阅」里打开")
                fails += 1
            except NotifyError as e:
                self._set("error", str(e))
                fails += 1
            except (OSError, TimeoutError, ValueError):
                fails += 1
            finally:
                self._ws = None
            if not self._stop.is_set():
                self._stop.wait(RESTART_GAP[min(max(fails, 1) - 1, len(RESTART_GAP) - 1)])

    def _session_loop(self, ws) -> None:
        hello = json.loads(ws.recv(timeout=15))
        beat = float((hello.get("d") or {}).get("heartbeat_interval", 41250)) / 1000
        if self._session:  # 断线重连：接着原来的会话（resume），断开期间的消息会补发
            ws.send(json.dumps({"op": 6, "d": {"token": f"QQBot {self.token()}", "session_id": self._session,
                                               "seq": self._seq}}))
        else:
            ws.send(json.dumps({"op": 2, "d": {"token": f"QQBot {self.token()}", "intents": INTENTS,
                                               "shard": [0, 1], "properties": {}}}))
        due = time.monotonic() + beat
        while not self._stop.is_set():
            try:
                raw = ws.recv(timeout=max(0.1, due - time.monotonic()))
            except TimeoutError:
                ws.send(json.dumps({"op": 1, "d": self._seq}))
                due = time.monotonic() + beat
                continue
            msg = json.loads(raw)
            op = msg.get("op")
            if msg.get("s") is not None:
                self._seq = msg["s"]
            if op == 7:   # 平台要求重连
                return
            if op == 9:   # 会话失效：下次重新登录
                self._session, self._seq = "", None
                return
            if op == 0:
                self._dispatch(str(msg.get("t") or ""), msg.get("d") or {})

    def _dispatch(self, kind: str, d: dict) -> None:
        if kind == "READY":
            self._session = str(d.get("session_id") or "")
            if self.target:
                self._set("connected")
            return
        if kind == "RESUMED":
            if self.target:
                self._set("connected")
            return
        if kind == "C2C_MESSAGE_CREATE":
            target = f"c2c:{(d.get('author') or {}).get('user_openid', '')}"
        elif kind == "GROUP_AT_MESSAGE_CREATE":
            target = f"group:{d.get('group_openid', '')}"
        else:
            return
        msg_id = str(d.get("id") or "")
        with self._lock:
            self._last[target] = [msg_id, time.time(), 0]
        images = tuple(x for x in (self._download(a) for a in d.get("attachments") or []) if x)
        self._heard(str(d.get("content") or "").strip(), target, images, msg_id=msg_id)

    def _download(self, att: dict) -> str:
        """消息里的一张图：附件地址下载下来存进图片库；不是图、下不了回空。"""
        if not str(att.get("content_type") or "").startswith("image"):
            return ""
        url = str(att.get("url") or "")
        if url.startswith("//"):
            url = "https:" + url
        elif url and not url.startswith("http"):
            url = "https://" + url
        try:
            return self._keep(fetch(url), Path(str(att.get("filename") or "")).suffix or ".jpg")
        except NotifyError:
            return ""

    def stop(self) -> None:
        super().stop()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except (OSError, RuntimeError):
                pass

    # ---------- 发消息 ----------

    @staticmethod
    def _where(target: str) -> tuple[str, str]:
        scene, _, oid = target.partition(":")
        if scene not in REPLY_WINDOW or not oid:
            raise NotifyError("QQ 会话不对：在 QQ 里重新给机器人发一句话")
        return scene, oid

    def _reply_slot(self, target: str) -> dict:
        """被动回复要带的字段（msg_id + msg_seq）；用完了或过了时限回空（只能发主动消息）。"""
        scene, _ = self._where(target)
        with self._lock:
            last = self._last.get(target)
            if not last or last[2] >= REPLY_MAX or time.time() - last[1] > REPLY_WINDOW[scene]:
                return {}
            last[2] += 1
            return {"msg_id": last[0], "msg_seq": last[2]}

    def _post(self, target: str, body: dict, label: str) -> None:
        scene, oid = self._where(target)
        path = f"/v2/users/{oid}/messages" if scene == "c2c" else f"/v2/groups/{oid}/messages"
        try:
            r = self._api("POST", path, {**body, **self._reply_slot(target)})
        except NotifyError as e:
            if "主动" in str(e) or "频率" in str(e):
                raise NotifyError(OUT_OF_REPLIES) from e
            raise
        mid = str(r.get("id") or "")
        if mid:
            self._sent.append((mid, label))

    def _text(self, target: str, text: str) -> None:
        try:
            self._post(target, {"msg_type": 0, "content": text}, text)
        except NotifyError as e:
            if str(e) != NO_LINKS or not find_links(text):
                raise
            bare = text  # 没登记过的网址 QQ 不让发：去掉网址再发一次（从后往前换，位置不乱）
            for start, end, _ in reversed(find_links(text)):
                bare = bare[:start] + "（网址在电脑上的助手里）" + bare[end:]
            self._post(target, {"msg_type": 0, "content": bare}, bare)

    def _media(self, target: str, path: str, file_type: int, limit: int) -> bool:
        """上传一张图 / 一个视频（base64 直接传），再发成富媒体消息；放不下回 False。"""
        got = read_image(path, limit)
        if got is None:
            return False
        scene, oid = self._where(target)
        up = f"/v2/users/{oid}/files" if scene == "c2c" else f"/v2/groups/{oid}/files"
        r = self._api("POST", up, {"file_type": file_type, "srv_send_msg": False,
                                   "file_data": base64.b64encode(got[1]).decode()}, timeout=120)
        info = str(r.get("file_info") or "")
        if not info:
            raise NotifyError("QQ 没收下这个文件")
        self._post(target, {"msg_type": 7, "content": " ", "media": {"file_info": info}},
                   f"[{'图片' if file_type == 1 else '视频'}：{got[0]}]")
        return True

    def _send_to(self, target: str, notice: Notice, into: str = "") -> None:
        """字合成尽量少的几条（被动回复有次数限制），图跟在后面（最多 IMAGES_MAX 张）；视频放得下就发，
        太大的切成几段发（回复次数够用时），不够发封面 + 一句说明；文件 QQ 机器人发不了，写一句。选项写成「回「1」就行」。"""
        body = notice.markdown + (f"\n\n{notice.link}" if notice.link else "")
        if words := PLAIN.buttons_text(notice.buttons):
            body += "\n\n" + words
        notes = [too_big(f, 0, "QQ 机器人") for f in notice.files]
        texts: list[str] = []
        pics: list[str] = []
        videos: list[str] = []
        for kind, what in sequence(notice, PLAIN, body):
            if kind == "text":
                texts.append(str(what))
            elif kind == "images":
                pics += list(what)  # type: ignore[call-overload]
            elif kind == "sticker":
                pics.append(str(what))
            elif kind == "videos":
                videos += list(what)  # type: ignore[call-overload]
        chunks = pack_texts([*texts, *notes])
        for chunk in chunks:
            self._text(target, chunk)
        failed = each(pics[:IMAGES_MAX], lambda p: self._media(target, p, 1, IMAGE_MAX))

        def video(path: str) -> None:
            if not self._media(target, path, 2, VIDEO_MAX):
                note = too_big(path, VIDEO_MAX, "QQ")
                if not (cover_of(path) and self._media(target, cover_of(path), 1, IMAGE_MAX)):
                    note += "（封面也没发出去）"
                self._text(target, note)
        left = REPLY_MAX - len(chunks) - min(len(pics), IMAGES_MAX)  # 每段占一次回复，放不下就不切
        try:
            failed += each(self._split(videos, VIDEO_MAX, most=max(left, 0)), video)
        finally:
            self._done_pieces()
        if failed:
            try:
                self._text(target, failed_text(failed))
            except NotifyError:
                pass
            raise NotifyError("；".join(failed))


def pack_texts(texts: list[str]) -> list[str]:
    """几段字合成尽量少的几条（每条不超过 TEXT_MAX），段与段空一行。"""
    out: list[str] = []
    for t in (x.strip() for x in texts):
        if not t:
            continue
        if out and len(out[-1]) + 2 + len(t) <= TEXT_MAX:
            out[-1] += "\n\n" + t
        else:
            out += [t[i:i + TEXT_MAX] for i in range(0, len(t), TEXT_MAX)]
    return out


def plain_error(r: dict) -> str:
    """开放平台的错误回复 {code, message} → 给用户看的一句话。"""
    text = str(r.get("message") or r.get("msg") or "")
    if any(w in text for w in ("url", "链接", "URL")):
        return NO_LINKS
    if any(w in text for w in ("主动", "频率", "limit")):
        return f"QQ 拦下了这条（{text}）"
    return f"QQ 没发出去：{text or r.get('code')}"
