"""Telegram Bot API：长轮询（getUpdates long polling）收消息和按钮点击（callback_query），
sendMessage（parse_mode=HTML）发正文，sendPhoto / sendMediaGroup 发图，sendVideo / sendDocument 发视频和文件，
inline keyboard 画按钮。"""
from __future__ import annotations

import html
import json
from contextlib import suppress

from cyber_worker.engine.ports.notify import Button, Notice, NotifyError, RateLimited, Unreached

from . import video_meta
from .base import TwoWay, Uploading, uploads_first
from .http import call, cover_of, each, failed_text, fetch, multipart, read_image, sticker_upload, too_big
from .render import TELEGRAM, last_text, pace, sequence

API = "https://api.telegram.org/bot{token}/{method}"
FILE = "https://api.telegram.org/file/bot{token}/{path}"
IN_MAX = 20 << 20  # 机器人能下载的文件上限 20 MB
POLL = 25           # 长轮询超时（秒）
GROUP = 10          # 一组相册最多几张（sendMediaGroup 上限）
CAPTION_MAX = 1024  # 图片说明最多几个字（Bot API 上限，去掉标签后算）
PHOTO_MAX = 10 << 20  # sendPhoto 单张上限 10 MB
PHOTO_SIDES, PHOTO_RATIO = 10_000, 20  # sendPhoto：长宽之和、长宽比的上限
VIDEO_MAX = 50 << 20  # 机器人上传文件上限 50 MB
ASK_SEP = "|"        # callback_data = 哪一问的编号 | 回的话
DATA_MAX = 64       # callback_data 上限（字节）
DONE_MARK = "·"     # 点过的按钮换成一个不响应的「✓ 选了…」


class TelegramBot(TwoWay):
    def __init__(self, token: str, target: str = "", on_bind=None):
        super().__init__(target, on_bind)
        self.token = token.strip()
        if ":" not in self.token:
            raise NotifyError("Bot Token 格式不对：在 @BotFather 那里复制整串（数字:字母）")
        self._long: dict[str, str] = {}  # 按钮回复太长放不进 callback_data：短编号 → 原话

    def _url(self, method: str) -> str:
        return API.format(token=self.token, method=method)

    def _api(self, method: str, body: dict | None = None, timeout: float = 15) -> dict:
        r = call("POST", self._url(method), body or {}, timeout=timeout)
        if not r.get("ok", False):
            raise NotifyError(f"Telegram 没收下：{r.get('description', '')}")
        return r

    def check(self) -> None:
        self._api("getMe")

    # ---------- 发 ----------
    EDITS = True

    def _post_text(self, target: str, text: str) -> str:
        r = self._api("sendMessage", {"chat_id": target, "text": text})
        return str((r.get("result") or {}).get("message_id", ""))

    def _delete_text(self, target: str, handle: str) -> None:
        self._api("deleteMessage", {"chat_id": target, "message_id": int(handle)})

    def _edit_text(self, target: str, handle: str, text: str) -> None:
        try:
            self._api("editMessageText", {"chat_id": target, "message_id": int(handle), "text": text})
        except RateLimited:  # 改得太勤：交给调用方照平台说的等
            raise
        except NotifyError:  # 字没变（message is not modified）、消息没了：这次不改
            pass

    @staticmethod
    def status_gap(target: str) -> float:
        """状态消息多久改一次：官方说单个会话每秒别超过 1 条、群里每分钟 20 条（改消息也算），
        私聊 1.5 秒，群（编号是负数）4 秒，给回答留出余量。"""
        return 4.0 if str(target).startswith("-") else 1.5

    def _send_to(self, target: str, notice: Notice, into: str = "") -> None:
        """按先后发：字（HTML）、图（单张 / 相册）、视频、文件（一个个发，失败的重试一次，不连累后面的）；按钮挂在最后一条字上。
        into：状态消息的编号，第一段字改进它里面（第一样是图就先删掉它）。"""
        body = notice.markdown + (f"\n\n{notice.link}" if notice.link else "")
        seq = sequence(notice, TELEGRAM, body)
        last = last_text(seq)
        skip = -1
        failed: list[str] = []
        uploads = sum(len(w) for k, w in seq if k in ("videos", "files") and isinstance(w, (list, tuple)))
        if into and uploads and seq and seq[0][0] == "text":  # 先传，进度写在状态消息里；它最后换成回答的第一段
            seq = uploads_first(seq)
            last = last_text(seq)
        elif into and (not seq or seq[0][0] != "text"):
            with suppress(NotifyError, ValueError):
                self._api("deleteMessage", {"chat_id": target, "message_id": int(into)})
            into = ""
        up = Uploading(self, target, uploads, into if uploads else "")
        for i, (kind, what) in enumerate(seq):
            if i == skip:
                continue
            if kind == "text":
                pace(what, lambda: self._api("sendChatAction", {"chat_id": target, "action": "typing"}))
                first = into and not any(k == "text" for k, _ in seq[:i])  # 第一段字：改进状态消息
                self._text(target, str(what), notice.buttons if i == last else (), **({"edit": into} if first else {}))
            elif kind == "sticker":
                pace(what, lambda: self._api("sendChatAction", {"chat_id": target, "action": "choose_sticker"}))
                self._sticker(target, str(what))
            elif kind == "images":
                caption = ""
                nxt = seq[i + 1] if i + 1 < len(seq) else None
                if (nxt and nxt[0] == "text" and len(_strip_tags(str(nxt[1]))) <= CAPTION_MAX
                        and not (i + 1 == last and notice.buttons)):  # 图后面紧跟的短字：当图片说明，和图合成一条
                    caption, skip = str(nxt[1]), i + 1
                try:
                    self._photos(target, list(what), caption)  # type: ignore[call-overload]
                except (Unreached, RateLimited):
                    raise
                except NotifyError as e:  # 图没发成：配的字照发，后面的也不受影响
                    failed.append(str(e))
                    if caption:
                        self._text(target, caption)
            elif kind == "videos":
                failed += each(self._split(what, VIDEO_MAX, up), lambda v: self._video(target, v), up)
            else:
                failed += each(what, lambda f: self._document(target, f), up)
        up.close()
        self._done_pieces()
        if failed:  # 有没传上去的：聊天里说一句，再报给工作室记下来
            with suppress(NotifyError):
                self._api("sendMessage", {"chat_id": target, "text": failed_text(failed)})
            raise NotifyError("；".join(failed))

    def _text(self, target: str, chunk: str, buttons: tuple[Button, ...] = (), edit: str = "") -> None:
        """发一段字；edit：改进这条已发的消息（改不了就照常发一条新的）。"""
        msg: dict = {"chat_id": target, "text": chunk, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
        if buttons:
            rows = [buttons] if all(b.quick for b in buttons) else [(b,) for b in buttons]  # 「好」「不用」并排，选项一行一个
            msg["reply_markup"] = {"inline_keyboard": [[self._button(b) for b in row] for row in rows]}
        if edit:
            try:
                return self._edit_or_plain("editMessageText", {**msg, "message_id": int(edit)}, chunk)
            except (Unreached, RateLimited):  # 过一会儿还能改：不另发一条，留下一条停在「思考中」的
                raise
            except (NotifyError, ValueError):
                pass
        try:
            self._edit_or_plain("sendMessage", msg, chunk)
        except NotifyError:
            if not any(b.url for b in buttons):
                raise
            # 不收这个链接（有的版本不认局域网地址）：换成普通按钮，点了再把链接发成文字
            msg["reply_markup"] = {"inline_keyboard": [[self._button(Button(b.label, b.reply, ask=b.ask))] for b in buttons]}
            self._edit_or_plain("sendMessage", msg, chunk)

    def _edit_or_plain(self, method: str, msg: dict, chunk: str) -> None:
        try:
            r = self._api(method, msg)
        except (Unreached, RateLimited):  # 不是排版的事：原样等着再发
            raise
        except NotifyError:  # 排版没被认（少见的标记组合）：退回纯文字再发一次
            msg.pop("parse_mode")
            msg["text"] = _strip_tags(chunk)
            r = self._api(method, msg)
        self._mark(r, _strip_tags(chunk))

    def _video(self, target: str, path: str) -> None:
        got = read_image(path, VIDEO_MAX)
        if got is None:  # 放不下：封面 + 一句说明
            cover = read_image(cover_of(path), PHOTO_MAX) if cover_of(path) else None
            note = TELEGRAM.esc(too_big(path, VIDEO_MAX, " Telegram "))
            if cover:
                multipart(self._url("sendPhoto"), {"chat_id": target, "caption": note, "parse_mode": "HTML"},
                          [("photo", *cover)])
            else:
                self._api("sendMessage", {"chat_id": target, "text": note})
            return
        name, data = got
        fields = {"chat_id": target, "supports_streaming": "true", **{k: str(v) for k, v in video_meta.meta(path, data).items()}}
        if self._captions.get(path):  # 切出来的一段：片名加粗一行，下面一行第几段、整集里的几分到几分
            title, line = self._captions[path]
            fields["caption"], fields["parse_mode"] = f"<b>{html.escape(title)}</b>\n{html.escape(line)}", "HTML"
        files = [("video", name, video_meta.faststart(data))]  # moov 挪到前面：能读出时长、生成预览、边下边播
        thumb = video_meta.thumbnail(path)
        if thumb:
            fields["thumbnail"] = "attach://thumb"
            files.append(("thumb", "thumb.jpg", thumb))
        r = multipart(self._url("sendVideo"), fields, files, timeout=300, progress=self._upload_progress)
        if not r.get("ok", False):
            raise NotifyError(f"Telegram 没收下视频：{r.get('description', '')}")
        self._mark(r, f"[视频：{name}]")

    def _document(self, target: str, path: str) -> None:
        """一个文件（sendDocument，原样不压缩）；放不下就一句说明。"""
        got = read_image(path, VIDEO_MAX)
        if got is None:
            self._api("sendMessage", {"chat_id": target, "text": too_big(path, VIDEO_MAX, " Telegram ")})
            return
        r = multipart(self._url("sendDocument"), {"chat_id": target}, [("document", *got)], timeout=300,
                      progress=self._upload_progress)
        if not r.get("ok", False):
            raise NotifyError(f"Telegram 没收下文件：{r.get('description', '')}")
        self._mark(r, f"[文件：{got[0]}]")

    def delete(self, target: str, msg_id: str) -> None:
        """删掉会话里的一条消息（你回的账号密码：收到就删）。私聊里机器人删得了你 48 小时内发的消息。"""
        self._api("deleteMessage", {"chat_id": target, "message_id": int(msg_id)})

    def _button(self, b: Button) -> dict:
        if b.url:  # 链接按钮：点了直接打开（手机上输密码的局域网链接）
            return {"text": b.label, "url": b.url}
        data = b.reply
        if len(data.encode()) + len(b.ask) + 1 > DATA_MAX or ASK_SEP in data:
            key = f"r{len(self._long)}"
            self._long[key] = b.reply
            data = key
        return {"text": b.label, "callback_data": f"{b.ask}{ASK_SEP}{data}" if b.ask else data}

    def _photos(self, target: str, paths: list[str], caption: str = "") -> None:
        """一张发单图，多张发相册（每组 GROUP 张）；caption 挂在最后一组下面。"""
        whole = [x for x in paths if not as_photo(x)]  # 太长、太大的（长截图）：当文件原样发，不压缩，点开能放大看
        pics = [p for p in (read_image(x, PHOTO_MAX) for x in paths if x not in whole) if p]
        for x in whole:
            self._document(target, x)
        if not pics:
            if caption:
                self._text(target, caption)
            return
        for at in range(0, len(pics), GROUP):
            group = pics[at:at + GROUP]
            note = caption if at + GROUP >= len(pics) else ""
            try:
                r = self._group(target, group, note, "HTML")
            except NotifyError:
                if not note:
                    raise
                r = self._group(target, group, _strip_tags(note), "")  # 说明的排版没被认：退回纯文字
            if not r.get("ok", False):
                raise NotifyError(f"Telegram 没收下图片：{r.get('description', '')}")
            self._mark(r, "\n".join(x for x in ("[图片]", _strip_tags(note)) if x))

    def _sticker(self, target: str, path: str) -> None:
        """表情包：静图转成 WEBP 当贴纸发（不套气泡，和助手窗里一样），动图发成 GIF 动画；不认就当图片发。"""
        got = sticker_upload(path)
        if got is not None:
            method, field, name, data = got
            r = multipart(self._url(method), {"chat_id": target}, [(field, name, data)])
            if r.get("ok", False):
                self._mark(r, "[表情包]")
                return
        self._photos(target, [path])

    def _group(self, target: str, group: list, caption: str, mode: str) -> dict:
        extra = {"caption": caption, **({"parse_mode": mode} if mode else {})} if caption else {}
        if len(group) == 1:
            name, data = group[0]
            return multipart(self._url("sendPhoto"), {"chat_id": target, **extra}, [("photo", name, data)])
        media = [{"type": "photo", "media": f"attach://p{k}", **(extra if k == 0 else {})} for k in range(len(group))]
        return multipart(self._url("sendMediaGroup"), {"chat_id": target, "media": json.dumps(media)},
                         [(f"p{k}", name, data) for k, (name, data) in enumerate(group)])

    # ---------- 收 ----------
    def _listen(self) -> None:
        offset = 0
        while not self._stop.is_set():
            try:
                r = self._api("getUpdates", {"offset": offset, "timeout": POLL,
                                             "allowed_updates": ["message", "callback_query"]}, timeout=POLL + 10)
            except NotifyError as e:
                self._set("error", str(e))
                self._stop.wait(5)
                continue
            for u in r.get("result", []):
                offset = max(offset, u["update_id"] + 1)
                if "callback_query" in u:
                    self._pressed(u["callback_query"])
                    continue
                m = u.get("message") or {}
                chat = str((m.get("chat") or {}).get("id", ""))
                if self.target and chat != self.target:
                    continue
                images = self._images(m)
                text = m.get("text") or m.get("caption") or ""
                quote, by, shown = self._quoted(m)
                if text or images:
                    reply = str((m.get("reply_to_message") or {}).get("message_id") or "") if quote else ""
                    self._heard(text, chat, images + shown, quote, by, str(m.get("message_id") or ""), reply)

    def _quoted(self, m: dict) -> tuple[str, str, tuple[str, ...]]:
        """引用回复（reply_to_message；只选了一段时 quote.text 就是那一段）→ (引的话, 谁的, 引的那条里的图)。"""
        r = m.get("reply_to_message") or {}
        if not r or "forum_topic_created" in r:  # 话题群里每条都「回复」话题开头那条：不算引用
            return "", "", ()
        by = "bot" if (r.get("from") or {}).get("is_bot") else "user"
        part = str((m.get("quote") or {}).get("text") or "")
        if part:
            return part, by, ()
        return quote_text(r), by, self._images(r)

    def _images(self, m: dict) -> tuple[str, ...]:
        """消息里的图（照片取最大的那张；当文件发的图片也算）：下载、存进图片库，回截图编号。"""
        ids = []
        if m.get("photo"):
            ids.append((m["photo"][-1]["file_id"], ".jpg"))
        doc = m.get("document") or {}
        if str(doc.get("mime_type", "")).startswith("image/"):
            ids.append((doc["file_id"], "." + (doc.get("file_name", "x.png").rsplit(".", 1)[-1] or "png")))
        out = []
        for file_id, ext in ids:
            try:
                path = self._api("getFile", {"file_id": file_id})["result"]["file_path"]
                rel = self._keep(fetch(FILE.format(token=self.token, path=path), IN_MAX), ext)
            except (NotifyError, KeyError, TypeError):
                rel = ""
            if rel:
                out.append(rel)
        return tuple(out)

    def _pressed(self, q: dict) -> None:
        """点了消息下面的按钮：先应答（按钮不再转圈），把按钮换成「✓ 选了…」，再当用户回了这句话。"""
        msg = q.get("message") or {}
        chat = str((msg.get("chat") or {}).get("id", ""))
        data = str(q.get("data") or "")
        try:
            self._api("answerCallbackQuery", {"callback_query_id": q.get("id", "")})
        except NotifyError:
            pass
        if data == DONE_MARK or (self.target and chat != self.target):
            return
        ask, _, said = data.rpartition(ASK_SEP)
        reply = self._long.get(said, said)
        label = next((b.get("text", "") for row in (msg.get("reply_markup") or {}).get("inline_keyboard", [])
                      for b in row if b.get("callback_data") == data), reply)
        try:
            self._api("editMessageReplyMarkup", {"chat_id": chat, "message_id": msg.get("message_id"), "reply_markup": {
                "inline_keyboard": [[{"text": f"✓ {label}", "callback_data": DONE_MARK}]]}})
        except NotifyError:
            pass
        self._heard(reply, chat, ask=ask)


def as_photo(path: str) -> bool:
    """这张图 Telegram 收不收（sendPhoto：10 MB 以内、长宽加起来不超过 10000、长宽比不超过 20）。读不了的照旧当图发。"""
    from pathlib import Path

    from PIL import Image
    try:
        if Path(path).stat().st_size > PHOTO_MAX:
            return False
        with Image.open(path) as im:
            w, h = im.size
    except (OSError, ValueError):
        return True
    return w + h <= PHOTO_SIDES and max(w, h) <= PHOTO_RATIO * min(w, h)


def _strip_tags(text: str) -> str:
    import html
    import re
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def quote_text(r: dict) -> str:
    """被引用的那条 → 一段话：字（或图片说明）+ 里面的图、视频、文件写成「[视频：名字]」这样。"""
    marks = []
    if r.get("photo") or str((r.get("document") or {}).get("mime_type", "")).startswith("image/"):
        marks.append("[图片]")
    elif r.get("video"):
        name = (r["video"] or {}).get("file_name", "")
        marks.append(f"[视频：{name}]" if name else "[视频]")
    elif r.get("document"):
        marks.append(f"[文件：{(r['document'] or {}).get('file_name', '')}]")
    elif r.get("voice") or r.get("audio"):
        marks.append("[语音]")
    elif r.get("sticker"):
        marks.append("[表情]")
    return "\n".join(x for x in (str(r.get("text") or r.get("caption") or ""), *marks) if x)
