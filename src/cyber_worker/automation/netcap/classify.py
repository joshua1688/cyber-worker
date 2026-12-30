"""资源类型：网页 / 接口数据 / 文件下载 / 图片 / 视频音频 / 脚本 / 样式 / 字体 / WebSocket / 其他。
服务器说是附件（Content-Disposition: attachment）、类型是安装包这类的是文件下载；
别的先看浏览器说的用途（Sec-Fetch-Dest），再看服务器说的类型（Content-Type），最后看网址的扩展名。"""

from __future__ import annotations

from urllib.parse import urlsplit

from cyber_worker.automation.netcap.model import Headers, header

KINDS = {"document": "网页", "api": "接口数据", "image": "图片", "media": "视频音频", "script": "脚本", "style": "样式",
         "font": "字体", "file": "文件下载", "ws": "WebSocket", "other": "其他"}
KEEP_BODY = {"document", "api", "other"}  # 正文要留的；图片、视频、脚本这些只记信息（要时再按地址取）

_DEST = {"document": "document", "iframe": "document", "frame": "document", "image": "image", "script": "script",
         "style": "style", "font": "font", "video": "media", "audio": "media", "track": "media",
         "worker": "script", "sharedworker": "script", "serviceworker": "script", "manifest": "api", "empty": "api"}
_EXT = {"html": "document", "htm": "document", "json": "api", "xml": "api", "png": "image", "jpg": "image",
        "jpeg": "image", "gif": "image", "webp": "image", "avif": "image", "svg": "image", "ico": "image",
        "mp4": "media", "m4s": "media", "m4v": "media", "webm": "media", "m3u8": "media", "mpd": "media", "ts": "media",
        "mp3": "media", "m4a": "media", "aac": "media", "flv": "media", "js": "script", "mjs": "script", "css": "style",
        "woff": "font", "woff2": "font", "ttf": "font", "otf": "font",
        **dict.fromkeys(("apk", "xapk", "apks", "aab", "ipa", "exe", "msi", "msix", "dmg", "pkg", "deb", "rpm", "appimage",
                         "zip", "rar", "7z", "gz", "tgz", "xz", "bz2", "tar", "iso", "pdf", "doc", "docx", "xls", "xlsx",
                         "ppt", "pptx", "csv", "epub", "mobi", "srt", "ass", "torrent"), "file")}
# 这些类型本身就是文件。octet-stream 不算：接口的二进制数据也这么写，要看扩展名或附件头
_FILE_MIME = ("vnd.android.package-archive", "x-apple-diskimage", "x-msdownload", "x-msi", "x-ms-installer", "zip", "x-rar",
              "vnd.rar", "x-7z", "x-tar", "gzip", "x-xz", "pdf", "msword", "vnd.openxmlformats", "vnd.ms-", "epub",
              "x-bittorrent")
_BLOB = ("", "application/octet-stream", "binary/octet-stream", "application/x-download", "application/force-download")


def ext_of(url: str) -> str:
    name = urlsplit(url).path.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def is_file(url: str, resp_headers: Headers, mime: str) -> bool:
    """这个响应是拿来存成文件的。"""
    if header(resp_headers, "content-disposition").strip().lower().startswith("attachment"):
        return kind_of_mime(mime) != "api"  # 有的接口给 JSON 也写 attachment（防止被当网页打开）
    if mime.startswith("application/") and any(k in mime for k in _FILE_MIME):
        return True
    return mime in _BLOB and _EXT.get(ext_of(url)) == "file"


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
    mime = header(resp_headers, "content-type").split(";")[0].strip().lower()
    if is_file(url, resp_headers, mime):
        return "file"
    by_mime = kind_of_mime(mime)
    dest = _DEST.get(header(req_headers, "sec-fetch-dest").lower(), "")
    if dest and dest != "api":  # 浏览器说是拿来做什么的最准（图片标签拿的就是图片）
        return "document" if dest == "document" else (by_mime if dest == "script" and by_mime == "api" else dest)
    if dest == "api" and by_mime in ("script", "style", ""):  # fetch / XHR 要来的是数据，网站把类型写成 JS 也一样
        return "api"
    if by_mime:
        return by_mime
    return _EXT.get(ext_of(url)) or dest or "other"
