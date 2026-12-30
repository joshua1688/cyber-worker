"""助手的浏览器下载下来的文件（browser downloads）：浏览器（studio/cover/browser.swift）把网页发起的下载存进
user_data/downloads/.inbox/<编号>/，开始、进度、完成、失败按行写进 .inbox/events.jsonl；这里读这份记录，
下完的挪到该放的地方：视频进视频库（自己的文件夹 + info.json + 封面，和下载视频一样），别的文件进系统的「下载」文件夹，
同名的加 -2。助手每做完一步看有没有新的下载（since），聊天里的「下载的文件」卡片按这里的进度画。
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from cyber_worker.automation.media import library

INBOX = ".inbox"
EVENTS = "events.jsonl"
VIDEO_EXT = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".flv", ".avi", ".ts"}
ADOPT_TIMEOUT = 120  # 下下来的视频交给子进程检查、做封面最多等多久
# 类型 → 卡片上的色块（文件后缀照原样写在上面）
KINDS = {
    "pdf": {".pdf"}, "doc": {".doc", ".docx", ".rtf", ".odt", ".pages", ".txt", ".md"},
    "sheet": {".xls", ".xlsx", ".csv", ".numbers", ".ods"}, "slides": {".ppt", ".pptx", ".key", ".odp"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".dmg", ".pkg"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".svg", ".bmp"},
    "audio": {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg"}, "video": VIDEO_EXT,
}


def kind_of(name: str, mime: str = "") -> str:
    """文件是什么：按后缀，没有后缀看类型（video/…、image/…）。"""
    ext = Path(name).suffix.lower()
    found = next((k for k, exts in KINDS.items() if ext in exts), "")
    if found:
        return found
    top = mime.split("/")[0]
    return {"video": "video", "audio": "audio", "image": "image"}.get(top, "pdf" if mime == "application/pdf" else "other")


def unique(folder: Path, name: str) -> Path:
    """folder 里放 name：同名的已经有了就加 -2、-3（和浏览器一样）。"""
    path, stem, ext, n = folder / name, Path(name).stem, Path(name).suffix, 2
    while path.exists():
        path, n = folder / f"{stem}-{n}{ext}", n + 1
    return path


@dataclass
class Item:
    """一个下载：going 在下 / done 下好了 / failed 没下成 / stopped 你停了。"""

    id: str
    name: str
    url: str = ""
    page: str = ""
    title: str = ""  # 从哪个网页下的（网页标题）
    mime: str = ""
    size: int = -1   # 一共多少字节，-1 = 不知道
    got: int = 0
    status: str = "going"
    path: str = ""   # 下好以后放在哪（挪过以后的位置）
    error: str = ""
    started: float = 0.0
    kind: str = "other"

    def public(self) -> dict:
        return asdict(self)


class Inbox:
    """读浏览器的下载记录。poll() 读新写的那几行、更新每个下载，下完的挪走；线程安全。"""

    def __init__(self, user_data: Path, video_dir: Path | None = None, downloads: Path | None = None,
                 adopt=None) -> None:
        self.root = user_data / "downloads" / INBOX
        self.video_dir = video_dir or user_data / "videos"
        self.downloads = downloads or Path.home() / "Downloads"
        self.items: dict[str, Item] = {}
        self.found: dict[str, dict] = {}  # 浏览器嗅探到的视频地址（网址 → {url, how, page, at}），先到的在前
        self._titles: dict[str, str] = {}  # 网址 → 视频在网页上的标题：文件名是 1.mp4 这种时，存的名字用它
        self._offset = 0
        self._lock = threading.Lock()
        self._adopt = adopt or adopt_video
        self.version = 0
        self._skip_old()

    def _skip_old(self) -> None:
        """工作室启动前写的不算（上次的下载早就处理过了）。"""
        try:
            self._offset = (self.root / EVENTS).stat().st_size
        except OSError:
            self._offset = 0

    def title_for(self, url: str, title: str) -> None:
        """这个网址要是下来是视频，就叫这个名字（开始下之前说）。"""
        with self._lock:
            self._titles[url] = title

    def poll(self) -> list[Item]:
        """读新的记录，返回这次有变化的下载。"""
        with self._lock:
            try:
                with (self.root / EVENTS).open("rb") as f:
                    f.seek(self._offset)
                    data = f.read()
            except OSError:
                return []
            end = data.rfind(b"\n") + 1  # 写到一半的那行下次再读
            self._offset += end
            changed: dict[str, Item] = {}
            for line in data[:end].splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                item = self._apply(row) if isinstance(row, dict) else None
                if item is not None:
                    changed[item.id] = item
            if changed:
                self.version += 1
            return list(changed.values())

    def _apply(self, row: dict) -> Item | None:
        op, key = row.get("op"), str(row.get("id") or "")
        if op == "found":  # 嗅探到的视频地址：不是下载，记下来给助手挑
            url = str(row.get("url") or "")
            if url.startswith(("http://", "https://")) and url not in self.found:
                self.found[url] = {"url": url, "how": str(row.get("how") or ""), "page": str(row.get("page") or ""),
                                   "at": float(row.get("at") or time.time())}
            return None
        if op == "start":
            name = str(row.get("name") or "download")
            item = Item(id=key, name=name, url=str(row.get("url") or ""), page=str(row.get("page") or ""),
                        title=str(row.get("title") or ""), mime=str(row.get("mime") or ""),
                        size=int(row.get("size") or -1), started=float(row.get("at") or time.time()),
                        kind=kind_of(name, str(row.get("mime") or "")))
            if (title := self._titles.pop(item.url, "")) and item.kind == "video":
                item.name = f"{library.safe_name(title)}{Path(name).suffix or '.mp4'}"
            self.items[key] = item
            return item
        item = self.items.get(key)
        if item is None:
            return None
        if op == "progress":
            item.got = int(row.get("got") or item.got)
            if int(row.get("size") or -1) > 0:
                item.size = int(row["size"])
        elif op == "done":
            item.got = int(row.get("got") or item.got)
            item.size = item.got
            try:
                item.path = str(self._place(item, Path(str(row.get("path") or ""))))
                item.status = "done"
            except (OSError, ValueError) as e:
                item.status, item.error = "failed", str(e)[:200]
        elif op in ("fail", "stopped"):
            item.status = "stopped" if op == "stopped" else "failed"
            item.error = "" if op == "stopped" else plain_error(str(row.get("error") or ""))
        return item

    def _place(self, item: Item, got: Path) -> Path:
        """下好的文件挪过去：视频进视频库，别的进「下载」文件夹。"""
        if not got.is_file():
            raise ValueError("下下来的文件找不到了")
        if item.kind == "video":
            stem = item.name.removesuffix(Path(item.name).suffix)
            folder = library.folder_for(self.video_dir, library.safe_name(stem))
            folder.mkdir(parents=True, exist_ok=True)
            to = folder / f"{folder.name}{got.suffix.lower()}"
            got.replace(to)
            self._adopt(to, item.url or item.page, Path(item.name).stem)
        else:
            self.downloads.mkdir(parents=True, exist_ok=True)
            to = unique(self.downloads, item.name)
            got.replace(to)
        try:
            got.parent.rmdir()
        except OSError:
            pass
        return to

    def since(self, at: float) -> list[Item]:
        """这个时刻以后开始的下载（助手一步做完看这一步下了什么）。"""
        with self._lock:
            return [i for i in self.items.values() if i.started >= at]

    def found_since(self, at: float) -> list[dict]:
        """这个时刻以后嗅探到的视频地址。"""
        with self._lock:
            return [f for f in self.found.values() if f["at"] >= at]

    def get(self, key: str) -> Item | None:
        return self.items.get(key)

    def path_of(self, key: str) -> Path | None:
        item = self.items.get(key)
        return Path(item.path) if item is not None and item.path else None


def plain_error(text: str) -> str:
    """系统给的错误换成一句人话。"""
    low = text.lower()
    if "403" in low or "401" in low or "forbidden" in low or "http 451" in low:
        return "网站不让下（要登录或没有权限）"
    if "404" in low or "410" in low or "not found" in low:
        return "文件不在了"
    if "offline" in low or "network" in low or "connection" in low or "timed out" in low:
        return "网断了或网站没响应"
    if low.startswith("http 5"):
        return "网站出错了，过一会儿再试"
    return text[:80] or "下载没成功"


def adopt_video(video: Path, url: str, title: str) -> None:
    """浏览器下好的视频照下载视频的样子收进视频库：检查能播、做封面、写 info.json。PyAV 只在子进程里用。"""
    try:
        subprocess.run([sys.executable, "-m", __name__, "adopt", str(video), url, title],
                       capture_output=True, timeout=ADOPT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        pass
    info = library.info_of(video)
    if not info.exists():  # 检查不了（不是视频、坏了）：也写一份，视频页才列得出来
        info.write_text(json.dumps({"title": title, "url": url, "bytes": video.stat().st_size,
                                    "at": dt.datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False))


def _adopt_main(video: Path, url: str, title: str) -> int:
    from cyber_worker.automation.media.video_fetch import verify
    meta = verify(video)
    library.info_of(video).write_text(json.dumps({"title": title, "url": url, "bytes": video.stat().st_size,
                                                  "at": dt.datetime.now().isoformat(timespec="seconds"), **meta},
                                                 ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "adopt":
        sys.exit(_adopt_main(Path(sys.argv[2]), sys.argv[3], sys.argv[4]))
    sys.exit(2)
