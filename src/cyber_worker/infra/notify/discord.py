"""Discord Bot：REST 发消息到指定频道；收消息轮询该频道的新消息（REST polling，不用 Gateway 长连接）。
需要在 Developer Portal 打开 Message Content Intent，否则读不到消息正文。
按钮（message components）的点击只经 Gateway / Interactions 端点送回，轮询收不到：选项写成「回 1：…」。"""
from __future__ import annotations

import json
from contextlib import suppress

from cyber_worker.engine.ports.notify import Notice, NotifyError, RateLimited

from .base import TwoWay, Uploading, uploads_first
from .http import call, cover_of, each, failed_text, fetch, multipart, read_image, too_big
from .render import DISCORD, pace, sequence

API = "https://discord.com/api/v10"
POLL = 3  # 轮询间隔（秒）
FILES = 10            # 一条消息最多几个附件
FILE_MAX = 10 << 20   # 附件上限（没加成的服务器 10 MB）
CHAIN_MAX = 4         # 引用的引用最多往上取几层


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

    EDITS = True

    def _post_text(self, target: str, text: str) -> str:
        return str(self._api("POST", f"/channels/{target}/messages", {"content": text}).get("id", ""))  # type: ignore[union-attr]

    def _delete_text(self, target: str, handle: str) -> None:
        self._api("DELETE", f"/channels/{target}/messages/{handle}")

    def _edit_text(self, target: str, handle: str, text: str) -> None:
        try:
            self._api("PATCH", f"/channels/{target}/messages/{handle}", {"content": text})
        except RateLimited:  # 改得太勤：交给调用方照平台给的 retry_after 等
            raise
        except NotifyError:  # 消息没了：这次不改
            pass

    def _send_to(self, target: str, notice: Notice, into: str = "") -> None:
        """按先后发：字、图（附件，一条最多 10 个）、视频（放得下当附件，放不下发封面 + 一句说明）、文件（附件）。
        into：状态消息的编号，第一段字改进它里面（第一样不是字就先删掉它）。"""
        body = notice.markdown + (f"\n\n{notice.link}" if notice.link else "")
        if words := DISCORD.buttons_text(notice.buttons):
            body += "\n\n" + words
        seq = sequence(notice, DISCORD, body)
        uploads = sum(len(w) for k, w in seq if k in ("videos", "files") and isinstance(w, (list, tuple)))
        if into and uploads and seq and seq[0][0] == "text":  # 先传，进度写在状态消息里；它最后换成回答的第一段
            seq = uploads_first(seq)
        elif into and (not seq or seq[0][0] != "text"):
            with suppress(NotifyError):
                self._api("DELETE", f"/channels/{target}/messages/{into}")
            into = ""
        failed: list[str] = []
        up = Uploading(self, target, uploads, into if uploads else "")
        for i, (kind, what) in enumerate(seq):
            if kind == "text":
                pace(what, lambda: self._api("POST", f"/channels/{target}/typing"))
                if into and not any(k == "text" for k, _ in seq[:i]):
                    try:
                        self._mark(self._api("PATCH", f"/channels/{target}/messages/{into}", {"content": what}), str(what))
                        continue
                    except NotifyError:
                        pass
                self._mark(self._api("POST", f"/channels/{target}/messages", {"content": what}), str(what))  # type: ignore[arg-type]
            elif kind == "images":
                self._files(target, list(what))  # type: ignore[call-overload]
            elif kind == "sticker":
                pace(what, lambda: self._api("POST", f"/channels/{target}/typing"))
                self._files(target, [str(what)])
            else:  # 视频、文件当附件，一个一条（失败的重试一次，不连累后面的）；放不下的一句说明，视频再发封面
                items = self._split(what, FILE_MAX, up) if kind == "videos" else what
                failed += each(items, lambda f, v=kind == "videos": self._one_file(target, f, v), up)
        up.close()
        self._done_pieces()
        if failed:
            with suppress(NotifyError):
                self._api("POST", f"/channels/{target}/messages", {"content": failed_text(failed)})
            raise NotifyError("；".join(failed))

    def _one_file(self, target: str, path: str, video: bool) -> None:
        if read_image(path, FILE_MAX) is None:
            self._api("POST", f"/channels/{target}/messages", {"content": too_big(path, FILE_MAX, " Discord ")})
            path = cover_of(path) if video else ""
        if path:
            self._files(target, [path], self._upload_progress)

    def _files(self, target: str, paths: list[str], progress=None) -> None:
        pics = [p for p in (read_image(x, FILE_MAX) for x in paths) if p]
        for at in range(0, len(pics), FILES):
            group = pics[at:at + FILES]
            r = multipart(f"{API}/channels/{target}/messages", {"payload_json": json.dumps({"attachments": [
                {"id": k, "filename": name} for k, (name, _) in enumerate(group)]})},
                [(f"files[{k}]", name, data) for k, (name, data) in enumerate(group)],
                headers={"Authorization": f"Bot {self.token}"}, progress=progress)
            self._mark(r, "\n".join(attachment_mark(name) for name, _ in group))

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
                if author.get("bot") or author.get("id") == self.me:
                    continue
                images = self._images(m)
                ref = m.get("referenced_message") or {}  # 引用回复：被回复的那条
                quote = quote_text(ref) if ref else ""
                by = ("bot" if (ref.get("author") or {}).get("id") == self.me or (ref.get("author") or {}).get("bot")
                      else "user") if ref else ""
                if m.get("content") or images:
                    self._heard(m.get("content") or "", self.channel, images + (self._images(ref) if ref else ()), quote, by,
                                m.get("id", ""), ref.get("id", "") if ref else "", self._earlier(ref) if ref else ())

    def _earlier(self, ref: dict) -> tuple[tuple[str, str], ...]:
        """被引用的那条自己又引用了别的：按编号往上取（最多 CHAIN_MAX 层），从最早的起。"""
        out: list[tuple[str, str]] = []
        up = str((ref.get("message_reference") or {}).get("message_id") or "")
        while up and len(out) < CHAIN_MAX:
            try:
                m = self._api("GET", f"/channels/{self.channel}/messages/{up}")
            except NotifyError:
                break
            if not isinstance(m, dict):
                break
            author = m.get("author") or {}
            out.append(("bot" if author.get("id") == self.me or author.get("bot") else "user", quote_text(m)))
            up = str((m.get("message_reference") or {}).get("message_id") or "")
        return tuple(reversed(out))

    def _images(self, m: dict) -> tuple[str, ...]:
        """附件里的图片：下载存进图片库，回截图编号。"""
        images = []
        for a in m.get("attachments") or []:
            if str(a.get("content_type", "")).startswith("image/") and a.get("url"):
                try:
                    rel = self._keep(fetch(a["url"]), "." + str(a.get("filename", "x.png")).rsplit(".", 1)[-1])
                except NotifyError:
                    rel = ""
                if rel:
                    images.append(rel)
        return tuple(images)


def quote_text(m: dict) -> str:
    """被引用的那条 → 一段话：字 + 附件写成「[图片]」「[视频：名字]」「[文件：名字]」。"""
    marks = []
    for a in m.get("attachments") or []:
        kind, name = str(a.get("content_type", "")), str(a.get("filename", ""))
        marks.append("[图片]" if kind.startswith("image/") else f"[视频：{name}]" if kind.startswith("video/")
                     else f"[文件：{name}]")
    return "\n".join(x for x in (str(m.get("content") or ""), *marks) if x)


def attachment_mark(name: str) -> str:
    """发出去的附件在消息账里怎么写：[图片] / [视频：名字] / [文件：名字]。"""
    low = name.lower()
    if low.endswith((".jpg", ".jpeg", ".png", ".gif", ".webp")):
        return "[图片]"
    return f"[视频：{name}]" if low.endswith((".mp4", ".mov", ".m4v", ".webm")) else f"[文件：{name}]"
