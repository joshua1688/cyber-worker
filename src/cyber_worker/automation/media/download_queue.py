"""视频下载队列（download queue）：页面上一次贴好几个链接，最多同时下 PARALLEL 个（每个一个 video_fetch 子进程），其余排队。

每一项：queued → running → done / failed / stopped；
网页里有好几个视频时 running → choose（等用户挑），
挑好以后（pick）这一项换成挑中的第一个、其余的接在后面，各自重新排队下。
进度来自子进程的 `@cw {"progress": …}`；状态一变就调 on_change（工作室拿它推事件给页面）。
结束的项留着，直到下一批开始（页面上「下载中 · 1 / 3」看得到整批）。
视频页和助手共用这一个队列：助手下的也排在这里（by = "assistant"），两边看到的是同一个进度，哪边停都停的是同一个。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, fields
from pathlib import Path

from cyber_worker.automation.media import disk, library
from cyber_worker.engine.units import file_size

EVENT = "@cw "
FETCH_CMD = ["-m", "cyber_worker.automation.media.video_fetch"]
ACTIVE = ("queued", "running", "choose")
CHOOSE_EXIT = 3  # 下载子进程的退出码：网页里有好几个视频，等用户挑（video_fetch.CHOOSE）
PARALLEL = 3     # 最多同时下几个（下载器常见的默认值）；每个自己还分段多连接，再多就互相抢带宽


@dataclass
class Item:
    url: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    status: str = "queued"      # queued / running / choose / done / failed / stopped
    got: int = 0
    total: int = 0
    speed: float = 0.0          # 字节 / 秒（最近一段）
    error: str = ""
    file: str = ""              # 下好的文件名（在输出目录里）
    title: str = ""
    seconds: float = 0.0
    height: int = 0
    by: str = "page"            # 谁下的：page 视频页 / assistant 助手
    referer: str = ""           # 从网页里找到的视频：下载时带上原网页
    hint: str = ""              # 起名用的网页标题（挑好的视频）
    group: str = ""             # 同一个网页一起挑中的几项：同一个记号（助手等它们一起下完）
    series: str = ""            # 一次抓了好几个：放进这个剧集文件夹（videos 下面的文件夹名），每个一个小文件夹
    choices: list = field(default_factory=list)  # 等用户挑的视频（sniff.Candidate.public()）
    page_title: str = ""        # 那个网页的标题（挑视频时显示）
    stage: str = ""             # 还没有字节数时在做什么（正在找视频）
    blocked: bool = False       # 要登录、没权限
    nospace: int = 0            # 磁盘放不下停了：这个视频多大（字节）；free = 当时磁盘还剩多少
    free: int = 0
    episode: int = 0  # 第几集：链接是列着很多集的网页时按它挑
    _done: dict = field(default_factory=dict, repr=False)  # 子进程交回的完整结果（助手拿去告诉模型）
    _proc: subprocess.Popen | None = field(default=None, repr=False)
    _mark: tuple[float, int] = field(default=(0.0, 0), repr=False)
    _sized: bool = field(default=False, repr=False)  # 知道多大以后看过一次放不放得下

    @property
    def name(self) -> str:
        """还没下好时的名字：链接最后一段。"""
        if self.title:
            return self.title
        path = urllib.parse.urlparse(self.url)
        return urllib.parse.unquote(path.path.rstrip("/").rsplit("/", 1)[-1]) or path.hostname or self.url

    def public(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self) if not f.name.startswith("_")}  # 子进程对象不拷
        d["name"] = self.name
        d["host"] = urllib.parse.urlparse(self.url).hostname or ""
        return d


class DownloadQueue:
    def __init__(self, out_dir: Path, on_change: Callable[[], None] = lambda: None, cmd: list[str] | None = None,
                 env: dict[str, str] | None = None, free_space: Callable[[Path], int] = disk.free):
        self.out_dir, self.on_change = out_dir, on_change
        self.free_space = free_space  # 磁盘还剩多少（测试里换成假的）
        self.env = env  # 子进程的环境变量（带上解析地址列表在哪）；None = 跟工作室一样
        self.cmd = cmd or [sys.executable, *FETCH_CMD]
        self.items: list[Item] = []
        self._lock = threading.Lock()
        self._workers: list[threading.Thread] = []

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [i.public() for i in self.items]

    def add(self, urls: list[str], by: str = "page") -> list[dict]:
        """加一批链接（去空行、去重）。上一批都结束了就清掉，页面只看这一批。"""
        clean = list(dict.fromkeys(u.strip() for u in urls if u.strip()))
        with self._lock:
            if not any(i.status in ACTIVE for i in self.items):
                self.items = []
            have = {i.url for i in self.items if i.status in ACTIVE}
            added = [Item(u, by=by) for u in clean if u not in have]
            self.items += added
            self._kick()
        self.on_change()
        return [i.public() for i in added]

    def follow(self, url: str, by: str = "assistant", series: str = "", episode: int = 0) -> Item:
        """下这个链接，返回那一项（列表清掉了也照样能看它的结果）；已经在下或在排队就跟着那一项，不再下一份。
        series：同一部剧一次下好几个，放进这个剧集文件夹（没有就建），episode 是第几集（起名「剧名 第01集」）。"""
        url = url.strip()
        with self._lock:
            have = next((i for i in self.items if i.url == url and i.episode == max(0, episode) and i.status in ACTIVE), None)
            if have is None:
                if not any(i.status in ACTIVE for i in self.items):
                    self.items = []
                name = library.series_name(series) if series else ""
                folder = library.make_series(self.out_dir, library.safe_name(name), name).name if name else ""
                have = Item(url, by=by, series=folder, episode=max(0, episode),
                            hint=f"{name} 第{episode:02d}集" if name and episode > 0 else "")
                self.items.append(have)
                self._kick()
        self.on_change()
        return have

    def pick(self, item_id: str, urls: list[str]) -> list[dict]:
        """用户挑好了：这一项换成挑中的第一个，其余的接在它后面，都重新排队下。没在等挑的、一个没挑的抛 ValueError。"""
        with self._lock:
            item = next((i for i in self.items if i.id == item_id), None)
            if item is None or item.status != "choose":
                raise ValueError("这个已经挑过了，或者已经停下了")
            chosen = [c for c in item.choices if c.get("url") in set(urls)]
            if not chosen:
                raise ValueError("先勾一个要下的视频")
            page, title = item.url, item.page_title
            # 挑了几个 = 一次抓了好几个：放进一个剧集文件夹（名字是网页标题去掉「第1-4集」），按卡片上的编号叫「剧名 第01集」
            series = library.series_name(title or "网页视频") if len(chosen) > 1 else ""
            width = max(2, len(str(len(item.choices))))
            names = {c["url"]: (f"{series} 第{item.choices.index(c) + 1:0{width}d}集" if series else title) for c in chosen}
            if series:
                item.series = library.make_series(self.out_dir, library.safe_name(series), series).name
            first, *rest = chosen
            item.url, item.referer, item.hint = first["url"], first.get("referer") or page, names[first["url"]]
            item.group = item.id
            item.status, item.choices, item.error = "queued", [], ""
            at = self.items.index(item) + 1
            more = [Item(c["url"], by=item.by, referer=c.get("referer") or page, hint=names[c["url"]], group=item.id,
                         series=item.series) for c in rest]
            self.items[at:at] = more
            self._kick()
        self.on_change()
        return [i.public() for i in (item, *more)]

    def _kick(self) -> None:
        """排队的有几个就开几个下载线程（最多 PARALLEL 个，正在跑的也算）。调用时已经拿着锁。"""
        self._workers = [t for t in self._workers if t.is_alive()]
        waiting = sum(i.status == "queued" for i in self.items)
        for _ in range(min(waiting, PARALLEL - len(self._workers))):
            t = threading.Thread(target=self._run, daemon=True, name="video-download")
            self._workers.append(t)
            t.start()

    def item(self, item_id: str) -> Item | None:
        with self._lock:
            return next((i for i in self.items if i.id == item_id), None)

    def stop(self, item_id: str | None = None) -> None:
        """停下一项（正在下的结束子进程，排队的直接移出）；不给 id = 全部停下。"""
        with self._lock:
            targets = [i for i in self.items if (item_id is None or i.id == item_id) and i.status in ACTIVE]
            for i in targets:
                was, i.status = i.status, "stopped"  # 跟着它的（助手）看得到是停了
                if was == "queued":
                    self.items.remove(i)
                else:
                    _kill(i._proc)
        self.on_change()

    def _next(self) -> Item | None:
        with self._lock:
            item = next((i for i in self.items if i.status == "queued"), None)
            if item is not None:
                item.status = "running"
                item._mark = (time.monotonic(), 0)
            return item

    def _run(self) -> None:
        while (item := self._next()) is not None:
            self.on_change()
            try:
                self._fetch(item)
            except Exception as e:  # noqa: BLE001 —— 后台线程：一项出错不影响后面的
                item.status, item.error = "failed", f"下载没成功：{e}"
            self.on_change()

    def _fetch(self, item: Item) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        extra = [*(["--referer", item.referer] if item.referer else []), *(["--title", item.hint] if item.hint else []),
                 *(["--episode", str(item.episode)] if item.episode else [])]
        out = self.out_dir / item.series if item.series else self.out_dir  # 剧集里的一集：下进剧集文件夹
        proc = subprocess.Popen([*self.cmd, item.url, str(out), *extra],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1, start_new_session=True, env=self.env)
        item._proc = proc
        last = ""
        for line in proc.stdout:
            if not line.startswith(EVENT):
                last = line.strip() or last
                continue
            try:
                ev = json.loads(line[len(EVENT):])
            except ValueError:
                continue
            if ev.get("step") and not item.got:
                item.stage = str(ev["step"])[:80]
                self.on_change()
            elif p := ev.get("progress"):
                self._progress(item, int(p.get("got") or 0), int(p.get("total") or 0))
            elif d := ev.get("done"):
                p = Path(d["path"])
                item.file, item.title = library.video_id(p), d.get("title") or ""  # 视频编号：相对视频库
                item.seconds, item.height = float(d.get("seconds") or 0), int(d.get("height") or 0)
                item.got = item.total = int(d.get("bytes") or 0)
                item._done = d
            elif ch := ev.get("choose"):
                item.choices, item.page_title = list(ch.get("items") or []), str(ch.get("title") or "")
            elif ev.get("error"):
                item.error, item.blocked = str(ev["error"]), bool(ev.get("blocked"))
        proc.wait()
        if item.status == "stopped":
            return
        if item.choices and proc.returncode == CHOOSE_EXIT:
            item.status = "choose"  # 等用户挑（pick 之后重新排队）
            return
        item.status = "done" if item.file else "failed"
        if item.status == "failed" and not item.error:
            item.error = f"下载没成功：{last or '没有输出'}"

    def _progress(self, item: Item, got: int, total: int) -> None:
        now = time.monotonic()
        t0, g0 = item._mark
        if now - t0 >= 1:
            item.speed, item._mark = (got - g0) / (now - t0), (now, got)
        item.got, item.total = got, total
        if total and not item._sized:
            item._sized = True
            left = self.free_space(self.out_dir)
            if not disk.fits(total - got, left):  # 放不下：现在就停，别写满磁盘；已经下的留着，腾出地方再下接着下
                item.status, item.nospace, item.free = "failed", total, left
                item.error = f"电脑磁盘放不下：这个视频约 {file_size(total)}，磁盘只剩 {file_size(left)}"
                _kill(item._proc)
        self.on_change()

    def close(self) -> None:
        self.stop()


def _kill(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGTERM) if hasattr(os, "killpg") else proc.terminate()
