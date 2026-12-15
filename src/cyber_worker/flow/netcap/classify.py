"""资源类型：网页 / 接口数据 / 图片 / 视频音频 / 脚本 / 样式 / 字体 / WebSocket / 其他。
先看浏览器说的用途（Sec-Fetch-Dest），再看服务器说的类型（Content-Type），最后看网址的扩展名。"""

from __future__ import annotations

from urllib.parse import urlsplit

from cyber_worker.flow.netcap.model import Headers, header

KINDS = {"document": "网页", "api": "接口数据", "image": "图片", "media": "视频音频", "script": "脚本", "style": "样式",
         "font": "字体", "ws": "WebSocket", "other": "其他"}
KEEP_BODY = {"document", "api", "other"}  # 正文要留的；图片、视频、脚本这些只记信息（要时再按地址取）

_DEST = {"document": "document", "iframe": "document", "frame": "document", "image": "image", "script": "script",
         "style": "style", "font": "font", "video": "media", "audio": "media", "track": "media",
         "worker": "script", "sharedworker": "script", "serviceworker": "script", "manifest": "api", "empty": "api"}
_EXT = {"html": "document", "htm": "document", "json": "api", "xml": "api", "png": "image", "jpg": "image",
        "jpeg": "image", "gif": "image", "webp": "image", "avif": "image", "svg": "image", "ico": "image",
        "mp4": "media", "m4s": "media", "m4v": "media", "webm": "media", "m3u8": "media", "mpd": "media", "ts": "media",
        "mp3": "media", "m4a": "media", "aac": "media", "flv": "media", "js": "script", "mjs": "script", "css": "style",
        "woff": "font", "woff2": "font", "ttf": "font", "otf": "font"}


def kind_of_mime(mime: str) -> str:
    m = mime.lower()
    if not m:
        return ""
    if "html" in m:
        return "document"
    if "mpegurl" in m or "dash+xml" in m or m.startswith(("video/", "audio/")):
        return "media"
    if m.startswith("image/"):
        return "image"
    if "javascript" in m or "ecmascript" in m:
        return "script"
    if "css" in m:
        return "style"
    if m.startswith("font/") or "woff" in m or "opentype" in m or "truetype" in m:
        return "font"
    if any(k in m for k in ("json", "xml", "protobuf", "grpc", "event-stream", "x-www-form-urlencoded", "text/plain",
                            "msgpack")):
        return "api"
    return ""


def kind_of(url: str, req_headers: Headers, resp_headers: Headers, websocket: bool = False) -> str:
    if websocket:
        return "ws"
    mime = header(resp_headers, "content-type").split(";")[0].strip()
    by_mime = kind_of_mime(mime)
    dest = _DEST.get(header(req_headers, "sec-fetch-dest").lower(), "")
    if dest and dest != "api":  # 浏览器说是拿来做什么的最准（图片标签拿的就是图片）
        return "document" if dest == "document" else (by_mime if dest == "script" and by_mime == "api" else dest)
    if dest == "api" and by_mime in ("script", "style", ""):  # fetch / XHR 要来的是数据，网站把类型写成 JS 也一样
        return "api"
    if by_mime:
        return by_mime
    ext = urlsplit(url).path.rsplit(".", 1)[-1].lower() if "." in urlsplit(url).path.rsplit("/", 1)[-1] else ""
    return _EXT.get(ext) or dest or "other"
