"""渠道共用的 HTTP JSON 调用（标准库 urllib）；错误统一成 NotifyError，消息是给用户看的一句话。"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from contextlib import suppress

from cyber_worker.engine.ports.notify import NotifyError, RateLimited, Unreached
from cyber_worker.engine.units import file_size

TIMEOUT = 10
UA = "cyber-worker"
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v")  # 平台当视频发（能在聊天里直接播）的


def as_uri(url: str) -> str:
    """地址里的中文等非 ASCII 字符按 UTF-8 百分号编码（IRI → URI）；已有的 %xx 和分隔符不动。"""
    return urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")


def retry_after_of(detail: str, headers=None) -> float:
    """429 里平台说要等几秒：Telegram parameters.retry_after，Discord retry_after，或者 Retry-After 头。"""
    try:
        got = json.loads(detail)
        wait = (got.get("parameters") or {}).get("retry_after", got.get("retry_after"))
        if wait is not None:
            return float(wait)
    except (ValueError, AttributeError, TypeError):
        pass
    try:
        return float((headers or {}).get("Retry-After") or 0)
    except (TypeError, ValueError):
        return 0.0


def call(method: str, url: str, body: dict | None = None, headers: dict | None = None, timeout: float = TIMEOUT) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(as_uri(url), data=data, method=method,
                                 headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "replace")
        if e.code in (401, 403):
            raise NotifyError("密钥不对或没有权限：检查填的几项是不是复制全了") from e
        if e.code == 404:
            raise NotifyError("地址不对（404）：检查填的地址或 ID") from e
        if e.code == 429:
            raise RateLimited("平台嫌发得太勤，过一会儿再发", retry_after_of(detail, e.headers)) from e
        raise NotifyError(f"平台返回错误 {e.code}：{detail}") from e
    except urllib.error.URLError as e:  # 请求没送出去
        raise Unreached("连不上这个平台：检查网络") from e
    except (TimeoutError, OSError) as e:  # 送出去了、没等到回话：可能已经收下了，不自动重发
        raise NotifyError("连不上这个平台：检查网络") from e
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        return {}


UPLOAD_BLOCK = 256 << 10  # 上传时一块多大（每送完一块报一次进度）


class _Sending:
    """要上传的内容，按块交给 http.client 送出去，每送一块报一次 (已送字节, 总字节)。"""

    def __init__(self, body: bytes, progress: Callable[[int, int], None]):
        self.body, self.at, self.progress = memoryview(body), 0, progress

    def read(self, n: int = -1) -> bytes:
        size = UPLOAD_BLOCK if n is None or n < 0 else max(n, UPLOAD_BLOCK)
        chunk = bytes(self.body[self.at:self.at + size])
        self.at += len(chunk)
        with suppress(Exception):  # 进度显示不了不影响上传
            self.progress(self.at, len(self.body))
        return chunk


def multipart(url: str, fields: dict[str, str], files: list[tuple[str, str, bytes]], headers: dict | None = None,
              timeout: float = 60, progress: Callable[[int, int], None] | None = None) -> dict:
    """multipart/form-data 上传（图片、视频、文件）：files 是 [(字段名, 文件名, 内容)]。返回同 call。
    progress(已送字节, 总字节)：边送边报（大文件的上传进度）。"""
    import uuid
    boundary = uuid.uuid4().hex
    body = bytearray()
    for k, v in fields.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode()
    for name, filename, data in files:
        import mimetypes
        kind = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
                 f"Content-Type: {kind}\r\n\r\n").encode() + data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    sending: _Sending | bytes = _Sending(bytes(body), progress) if progress is not None else bytes(body)
    req = urllib.request.Request(as_uri(url), data=sending, method="POST", headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}", "User-Agent": UA,
        "Content-Length": str(len(body)), **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "replace")
        if e.code == 429:
            raise RateLimited("平台嫌发得太勤，过一会儿再发", retry_after_of(detail, e.headers)) from e
        raise NotifyError(f"没传上去（{e.code}）：{detail}") from e
    except urllib.error.URLError as e:
        raise Unreached("没传上去：网络断了，或者连不上这个平台") from e
    except (TimeoutError, OSError) as e:
        raise NotifyError(f"没传上去：网络断了或太慢（{type(e).__name__}）") from e
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def fetch(url: str, limit: int = 20 << 20, headers: dict | None = None, method: str = "GET",
          body: dict | None = None) -> bytes:
    """下载一个文件（收用户发来的图）；超过 limit 字节或下不了抛 NotifyError。"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(as_uri(url), data=data, method=method, headers={"User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read(limit + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise NotifyError("发来的图没下下来：检查网络") from e
    if len(raw) > limit:
        raise NotifyError(f"发来的图太大（超过 {limit >> 20} MB）")
    return raw


def read_image(path: str, limit: int) -> tuple[str, bytes] | None:
    """读一个本地文件（文件名, 内容）；读不到或超过 limit 字节就跳过（先看大小，大视频不整个读进来）。"""
    from pathlib import Path
    try:
        if not 0 < Path(path).stat().st_size <= limit:
            return None
        return Path(path).name, Path(path).read_bytes()
    except OSError:
        return None


STICKER_SIDE = 512  # Telegram 贴纸：长边 512


def sticker_upload(path: str) -> tuple[str, str, str, bytes] | None:
    """表情包 → Telegram 怎么发：(方法, 字段, 文件名, 内容)。静图转 WEBP 贴纸（长边 512），
    动图原样发成 GIF 动画（sendAnimation）。读不了回 None（调用方当图片发）。"""
    import io
    from pathlib import Path

    from PIL import Image
    try:
        with Image.open(path) as im:
            if getattr(im, "is_animated", False):
                return "sendAnimation", "animation", Path(path).name, Path(path).read_bytes()
            pic = im.convert("RGBA")
            pic.thumbnail((STICKER_SIDE, STICKER_SIDE))
            out = io.BytesIO()
            pic.save(out, "WEBP")
            return "sendSticker", "sticker", Path(path).stem + ".webp", out.getvalue()
    except (OSError, ValueError):
        return None


def cover_of(video: str) -> str:
    """视频的封面：同一个文件夹里的 cover.jpg（视频库、剪好的视频都这么放），没有就空。"""
    from pathlib import Path
    c = Path(video).with_name("cover.jpg")
    return str(c) if c.is_file() else ""


def too_big(path: str, limit: int, where: str) -> str:
    """放不下的视频 / 文件：一句说明（多大、上限多少、去哪看）。limit 0 = 这个平台发不了这种。"""
    from pathlib import Path
    p = Path(path)
    what, name = ("视频", p.stem) if p.suffix.lower() in VIDEO_SUFFIXES else ("文件", p.name)
    if not limit:
        return f"{what}「{name}」{where}发不了，在电脑上的助手里看"
    try:
        size = p.stat().st_size
    except OSError:
        return f"{what}「{name}」没找到"
    return f"{what}「{name}」有 {file_size(size)}，超过{where}的 {file_size(limit)}，在电脑上的助手里看"


RETRY_NOTE = "回「重发」再试一次"


def each(paths, send, on_start=None) -> list[str]:
    """一个个发（视频、文件）：失败的再试一次，还不行记下来接着发下一个，不连累后面的。回失败的说明（一个一句）。
    on_start(path)：开始传一个之前（聊天里那条「上传中」跟着改字）。"""
    from pathlib import Path
    failed = []
    for p in paths:
        if on_start is not None:
            on_start(p)
        for tries in (1, 2):
            try:
                send(p)
                break
            except NotifyError as e:
                if tries == 2:
                    failed.append(f"「{Path(p).name}」{e}")
    return failed


def failed_text(failed: list[str]) -> str:
    """发给用户的一句：哪几个没传上去、为什么、怎么再试。"""
    return "\n".join(failed) + "\n\n" + RETRY_NOTE
