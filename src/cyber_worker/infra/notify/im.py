"""飞书、钉钉机器人：发消息走开放平台 REST API（tenant / app access token），收消息走长连接子进程（inbound.py）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.parse
from contextlib import suppress
from pathlib import Path

from cyber_worker.engine.ports.notify import Notice, NotifyError, RateLimited

from .base import TwoWay, Uploading
from .http import call, cover_of, each, failed_text, fetch, multipart, read_image, too_big
from .render import DINGTALK, FEISHU, pace, pause_of, sequence

RESTART_GAP = (2, 5, 15, 30, 60)  # 长连接子进程退出后的重启退避（秒）
TOKEN_MARGIN = 300               # access token 提前这么多秒刷新
IMAGE_MAX = 10 << 20             # 飞书上传图片上限 10 MB
VIDEO_MAX = 30 << 20             # 飞书上传文件上限 30 MB
DING_IMAGE_MAX = 2 << 20         # 钉钉媒体文件（图片）上限
CARD_IMAGES = 9                  # 一张飞书卡片里最多放几张图
DING_IMAGES = 4                  # 钉钉跟几张图（一张一条）
COLORS = {"failed": "red", "ask": "orange", "review": "orange", "done": "green"}  # 飞书卡片标题栏颜色


FEISHU_THROTTLED = (230020, 99991400)  # 飞书的频控错误码（消息操作太勤、接口调用太勤）

class _LongConnection(TwoWay):
    """收消息：拉起 inbound 子进程，读它的 JSON 行；子进程退出就按退避重启。"""
    kind = ""

    def __init__(self, ident: str, secret: str, target: str = "", on_bind=None):
        super().__init__(target, on_bind)
        self.ident, self.secret = ident.strip(), secret.strip()
        if not self.ident or not self.secret:
            raise NotifyError("两项都要填")
        self._token, self._token_until = "", 0.0
        self._proc: subprocess.Popen | None = None

    def _listen(self) -> None:
        fails = 0
        while not self._stop.is_set():
            env = {**os.environ, "CW_NOTIFY_ID": self.ident, "CW_NOTIFY_SECRET": self.secret}
            self._proc = proc = subprocess.Popen([sys.executable, "-m", "cyber_worker.infra.notify.inbound", self.kind],
                                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True)
            for line in proc.stdout:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("state") == "error":
                    self._set("error", msg.get("error", ""))
                elif msg.get("state") == "connected":
                    fails = 0
                    if self.target:
                        self._set("connected")
                elif "text" in msg:
                    images = tuple(x for x in (self._download(r) for r in msg.get("images") or []) if x)
                    quote, by, shown = self._parent(str(msg["parent"])) if msg.get("parent") else (msg.get("quote", ""), "", ())
                    root = str(msg.get("root") or "")
                    chain = ()
                    if root and root != msg.get("parent"):  # 引用的引用：飞书直接给整串最开头那条
                        first, first_by, _ = self._parent(root)
                        chain = ((first_by, first),) if first else ()
                    self._heard(msg["text"], msg.get("target", ""), images + shown, quote, by,
                                str(msg.get("msg_id") or ""), str(msg.get("parent") or ""), chain, str(msg.get("ask") or ""))
            proc.wait()
            fails += 1
            self._stop.wait(RESTART_GAP[min(fails - 1, len(RESTART_GAP) - 1)])

    def stop(self) -> None:
        super().stop()
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()

    def token(self) -> str:
        if self._token and time.time() < self._token_until:
            return self._token
        self._token, ttl = self._fetch_token()
        self._token_until = time.time() + max(60, ttl - TOKEN_MARGIN)
        return self._token

    def _fetch_token(self) -> tuple[str, int]:
        raise NotImplementedError

    def _download(self, ref: dict) -> str:
        """长连接子进程报来的一张图（平台各自的引用）→ 下载存进图片库，回截图编号；不成回空。"""
        try:
            return self._keep(self._image_bytes(ref), ".jpg")
        except (NotifyError, KeyError, TypeError, ValueError):
            return ""

    def _image_bytes(self, ref: dict) -> bytes:
        raise NotImplementedError

    def _parent(self, message_id: str) -> tuple[str, str, tuple[str, ...]]:
        """被引用的那条（按编号取）→ (引的话, 谁的, 里面的图)；平台不支持或取不到回空。"""
        return "", "", ()

    def check(self) -> None:
        self.token()


class FeishuBot(_LongConnection):
    kind = "feishu"
    BASE = "https://open.feishu.cn/open-apis"

    def _fetch_token(self) -> tuple[str, int]:
        r = call("POST", f"{self.BASE}/auth/v3/tenant_access_token/internal", {"app_id": self.ident, "app_secret": self.secret})
        if r.get("code", 0) != 0:
            raise NotifyError(f"飞书不认这组 App ID / App Secret：{r.get('msg', '')}")
        return r["tenant_access_token"], int(r.get("expire", 7200))

    EDITS = True

    @staticmethod
    def _plain_card(text: str) -> dict:
        return {"schema": "2.0", "body": {"elements": [{"tag": "markdown", "content": text}]}}

    def _post_text(self, target: str, text: str) -> str:
        return self._message(target, "interactive", self._plain_card(text))

    def _edit_text(self, target: str, handle: str, text: str) -> None:
        try:
            self._update(handle, self._plain_card(text))
        except RateLimited:  # 改得太勤（官方：单条卡片每秒最多改 5 次）：交给调用方等
            raise
        except NotifyError:  # 消息没了：这次不改
            pass

    def _delete_text(self, target: str, handle: str) -> None:
        r = call("DELETE", f"{self.BASE}/im/v1/messages/{handle}", headers={"Authorization": f"Bearer {self.token()}"})
        if r.get("code", 0) != 0:
            raise NotifyError(f"飞书没删掉：{r.get('msg', '')}")

    def _update(self, handle: str, card: dict) -> None:
        """改一张已发的卡片（im/v1/messages/{id} PATCH）。"""
        r = call("PATCH", f"{self.BASE}/im/v1/messages/{handle}", {"content": json.dumps(card, ensure_ascii=False)},
                 headers={"Authorization": f"Bearer {self.token()}"})
        if r.get("code", 0) in FEISHU_THROTTLED:
            raise RateLimited("飞书嫌改得太勤", 1.0)
        if r.get("code", 0) != 0:
            raise NotifyError(f"飞书没改成：{r.get('msg', '')}")

    def _send_to(self, target: str, notice: Notice, into: str = "") -> None:
        """消息卡片（JSON 2.0）：标题栏 + markdown 正文，图放在它在正文里的位置（一张卡片里先后排），
        按钮（回传交互，点了走长连接回来）放最后一张卡片；视频单独发。into：状态卡片的编号，第一张卡片改进它里面。"""
        body = notice.markdown + (f"\n\n[打开]({notice.link})" if notice.link else "")
        cards: list[list[dict]] = [[]]
        waits = [0.0]  # 每张卡片发之前停多久（第二个气泡起）
        size, images = 0, 0
        for kind, what in sequence(notice, FEISHU, body, titled=False):
            if kind in ("videos", "files"):
                continue
            if kind == "sticker":  # 表情包：单独一张卡片，只有这张图
                if cards[-1]:
                    cards.append([])
                    waits.append(pause_of(what))
                key = self._upload(str(what))
                if key:
                    cards[-1].append({"tag": "img", "img_key": key, "alt": {"tag": "plain_text", "content": ""}})
                continue
            if kind == "text":
                if cards[-1] and (getattr(what, "start", False) or size + len(str(what)) > FEISHU.limit):
                    cards.append([])  # 新的一个气泡、或者一张卡片放不下：另起一张
                    waits.append(pause_of(what))
                    size = 0
                cards[-1].append({"tag": "markdown", "content": what})
                size += len(str(what))
                continue
            for path in what:  # type: ignore[attr-defined]
                key = self._upload(path) if images < CARD_IMAGES else ""
                if key:
                    cards[-1].append({"tag": "img", "img_key": key, "alt": {"tag": "plain_text", "content": ""}})
                    images += 1
        cards[-1] += [{"tag": "button", "text": {"tag": "plain_text", "content": b.label},
                       "type": "primary" if i == 0 else "default", "width": "fill",
                       "behaviors": [{"type": "callback", "value": {"reply": b.reply, "ask": b.ask}}]}
                      for i, b in enumerate(notice.buttons)]
        total = len(notice.videos) + len(notice.files)

        def send_files() -> list[str]:
            up = Uploading(self, target, total, into if total and into else "")
            try:
                return (each(self._split(notice.videos, VIDEO_MAX, up), lambda v: self._video(target, v), up)
                        + each(notice.files, lambda f: self._file(target, f), up))
            finally:
                up.close()
        # 有状态卡片就先传（进度写在它里面，它最后换成第一张卡片，回答还在视频上面）；没有就先发卡片再传
        failed = send_files() if into and total else []
        for n, elements in enumerate(cards):
            if waits[n] > 0:
                time.sleep(waits[n])
            card: dict = {"schema": "2.0", "body": {"elements": elements}}
            if n == 0 and notice.title:
                card["header"] = {"title": {"tag": "plain_text", "content": notice.title},
                                  "template": COLORS.get(notice.kind, "blue")}
            if n == 0 and into:
                try:
                    self._update(into, card)
                    continue
                except NotifyError:
                    pass
            self._message(target, "interactive", card)
        if not (into and total):
            failed = send_files()
        self._done_pieces()
        if failed:  # 一个个发，失败的重试一次，不连累后面的；还不行说一句，再报给工作室记下来
            with suppress(NotifyError):
                self._message(target, "interactive", {"schema": "2.0", "body": {"elements": [
                    {"tag": "markdown", "content": failed_text(failed)}]}})
            raise NotifyError("；".join(failed))

    def _file(self, target: str, path: str) -> None:
        """一个文件：上传（im/v1/files，stream）再发文件消息；放不下就一句说明。"""
        got = read_image(path, VIDEO_MAX)
        key = ""
        if got is not None:
            r = multipart(f"{self.BASE}/im/v1/files", {"file_type": "stream", "file_name": got[0]}, [("file", *got)],
                          headers={"Authorization": f"Bearer {self.token()}"}, timeout=300,
                          progress=self._upload_progress)
            key = str((r.get("data") or {}).get("file_key", "")) if r.get("code", 0) == 0 else ""
            if not key:
                raise NotifyError(f"飞书没收下文件：{r.get('msg', '')}")
        if not key:
            note = too_big(path, VIDEO_MAX, "飞书")
            self._message(target, "interactive", {"schema": "2.0", "body": {"elements": [{"tag": "markdown", "content": note}]}})
            return
        self._message(target, "file", {"file_key": key}, f"[文件：{Path(path).name}]")

    def _video(self, target: str, path: str) -> None:
        """视频：上传成文件（mp4）+ 封面，发视频消息（media）；放不下就一句说明 + 封面。"""
        got = read_image(path, VIDEO_MAX)
        cover = self._upload(cover_of(path)) if cover_of(path) else ""
        if got is None or not cover:
            note = too_big(path, VIDEO_MAX, "飞书") if got is None else f"视频「{got[0]}」没封面，发不了，在电脑上的助手里看"
            card = {"schema": "2.0", "body": {"elements": [{"tag": "markdown", "content": note}] + (
                [{"tag": "img", "img_key": cover, "alt": {"tag": "plain_text", "content": ""}}] if cover else [])}}
            self._message(target, "interactive", card)
            return
        r = multipart(f"{self.BASE}/im/v1/files", {"file_type": "mp4", "file_name": got[0]}, [("file", *got)],
                      headers={"Authorization": f"Bearer {self.token()}"}, timeout=300, progress=self._upload_progress)
        key = str((r.get("data") or {}).get("file_key", "")) if r.get("code", 0) == 0 else ""
        if not key:
            raise NotifyError(f"飞书没收下视频：{r.get('msg', '')}")
        self._message(target, "media", {"file_key": key, "image_key": cover}, f"[视频：{got[0]}]")

    def _message(self, target: str, kind: str, content: dict, label: str = "") -> str:
        r = call("POST", f"{self.BASE}/im/v1/messages?receive_id_type=chat_id",
                 {"receive_id": target, "msg_type": kind, "content": json.dumps(content, ensure_ascii=False)},
                 headers={"Authorization": f"Bearer {self.token()}"})
        if r.get("code", 0) != 0:
            raise NotifyError(f"飞书没发出去：{r.get('msg', '')}")
        mid = str((r.get("data") or {}).get("message_id", ""))
        if mid:  # 记进消息账：卡片取卡片里的字
            self._sent.append((mid, label or "\n".join(card_words(content)) or f"[{kind}]"))
        return mid

    def _upload(self, path: str) -> str:
        """上传一张图，拿 image_key；传不上就不放这张。"""
        got = read_image(path, IMAGE_MAX)
        if got is None:
            return ""
        try:
            r = multipart(f"{self.BASE}/im/v1/images", {"image_type": "message"}, [("image", *got)],
                          headers={"Authorization": f"Bearer {self.token()}"})
        except NotifyError:
            return ""
        return str((r.get("data") or {}).get("image_key", "")) if r.get("code", 0) == 0 else ""


    def _image_bytes(self, ref: dict) -> bytes:
        """消息里的图片资源（im/v1/messages/{message_id}/resources/{image_key}?type=image）。"""
        return fetch(f"{self.BASE}/im/v1/messages/{ref['message_id']}/resources/{ref['image_key']}?type=image",
                     headers={"Authorization": f"Bearer {self.token()}"})

    def _parent(self, message_id: str) -> tuple[str, str, tuple[str, ...]]:
        """im/v1/messages/{id}：被引用那条的类型、内容、发送者（app = 机器人）。"""
        try:
            r = call("GET", f"{self.BASE}/im/v1/messages/{message_id}", headers={"Authorization": f"Bearer {self.token()}"})
            item = ((r.get("data") or {}).get("items") or [{}])[0]
            content = json.loads((item.get("body") or {}).get("content") or "{}")
        except (NotifyError, ValueError, IndexError, TypeError):
            return "", "", ()
        by = "bot" if (item.get("sender") or {}).get("sender_type") == "app" else "user"
        kind = item.get("msg_type")
        if kind == "text":
            return str(content.get("text") or ""), by, ()
        if kind == "image" and content.get("image_key"):
            got = self._download({"message_id": message_id, "image_key": content["image_key"]})
            return "[图片]", by, (got,) if got else ()
        if kind in ("file", "media"):
            name = str(content.get("file_name") or "")
            return (f"[视频：{name}]" if kind == "media" else f"[文件：{name}]"), by, ()
        if kind == "interactive":  # 助手发的结果都是卡片：取卡片里的字
            return "\n".join(card_words(content)) or "[卡片消息]", by, ()
        return "", "", ()


class DingTalkBot(_LongConnection):
    """企业内部应用机器人：robotCode 与 Client ID（AppKey）相同；主动推送用单聊批量发送接口（oToMessages/batchSend）。"""
    kind = "dingtalk"
    BASE = "https://api.dingtalk.com/v1.0"

    def _fetch_token(self) -> tuple[str, int]:
        r = call("POST", f"{self.BASE}/oauth2/accessToken", {"appKey": self.ident, "appSecret": self.secret})
        if not r.get("accessToken"):
            raise NotifyError(f"钉钉不认这组 Client ID / Client Secret：{r.get('message', '')}")
        return r["accessToken"], int(r.get("expireIn", 7200))

    def _send_to(self, target: str, notice: Notice, into: str = "") -> None:
        """按先后发 Markdown 消息（sampleMarkdown）和图片（先上传再发）；按钮写成「点一下替你发出这句话」的
        链接（dtmd 协议），跟在最后；视频发不了，发封面 + 说明。"""
        body = notice.markdown + (f"\n\n[打开]({notice.link})" if notice.link else "")
        body += "".join(f"\n\n{too_big(v, 0, '钉钉机器人')}" for v in (*notice.videos, *notice.files))
        if notice.buttons:
            body += "\n\n" + "\n".join(
                f"- [{b.label}](dtmd://dingtalkclient/sendMessage?content={urllib.parse.quote(b.reply)})"
                for b in notice.buttons)
        head, sent = notice.title, 0
        for kind, what in sequence(notice, DINGTALK, body, titled=False):
            if kind == "text":
                pace(what)
                top = f"### {head}\n\n" if head else ""
                self._message(target, "sampleMarkdown", {"title": notice.title or "助手", "text": top + str(what)})
                head = ""
                continue
            if kind == "files":  # 发不了，正文里已经说了
                continue
            if kind == "sticker":
                pace(what)
            paths = ([c for c in (cover_of(v) for v in what) if c] if kind == "videos"  # type: ignore[union-attr]
                     else [str(what)] if kind == "sticker" else list(what))  # type: ignore[call-overload]
            for path in paths:
                media = self._upload(path) if sent < DING_IMAGES else ""
                if media:
                    self._message(target, "sampleImageMsg", {"photoURL": media})
                    sent += 1

    def _message(self, target: str, key: str, param: dict) -> None:
        call("POST", f"{self.BASE}/robot/oToMessages/batchSend",
             {"robotCode": self.ident, "userIds": [target], "msgKey": key,
              "msgParam": json.dumps(param, ensure_ascii=False)},
             headers={"x-acs-dingtalk-access-token": self.token()})

    def _image_bytes(self, ref: dict) -> bytes:
        """机器人收到的图片：用 downloadCode 换下载地址（robot/messageFiles/download），再下载。"""
        r = call("POST", f"{self.BASE}/robot/messageFiles/download",
                 {"downloadCode": ref["download_code"], "robotCode": self.ident},
                 headers={"x-acs-dingtalk-access-token": self.token()})
        return fetch(str(r["downloadUrl"]))

    def _upload(self, path: str) -> str:
        """上传到钉钉媒体文件，拿 media_id（图片消息的 photoURL 认它）；传不上就不发这张。"""
        got = read_image(path, DING_IMAGE_MAX)
        if got is None:
            return ""
        try:
            r = multipart(f"https://oapi.dingtalk.com/media/upload?access_token={self.token()}&type=image", {},
                          [("media", *got)])
        except NotifyError:
            return ""
        return str(r.get("media_id", "")) if r.get("errcode", 0) == 0 else ""


def card_words(node) -> list[str]:
    """飞书卡片 JSON 里给人看的字（markdown 块、文字、标题），按先后。"""
    out: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("content", "text") and isinstance(v, str) and v.strip():
                out.append(v.strip())
            else:
                out += card_words(v)
    elif isinstance(node, list):
        for v in node:
            out += card_words(v)
    return out
