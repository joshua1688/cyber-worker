"""HLS 下载（HTTP Live Streaming，RFC 8216；.m3u8 播放列表）。

  1. 读播放列表：主播放列表（#EXT-X-STREAM-INF）里挑一路——分辨率最高，一样高挑码率（BANDWIDTH）最高；
     标准规定各路是同一段内容，有的网站却混进别的视频：时长和多数对不上的几路不挑（choose_variant）；
     这一路的声音单独放着（#EXT-X-MEDIA TYPE=AUDIO 带 URI）时，声音那一路也下；
  2. 媒体播放列表：分片（#EXTINF）、#EXT-X-BYTERANGE 按字节切的分片、#EXT-X-MAP 初始化分片（fMP4）、
     #EXT-X-KEY 加密（只支持 AES-128；没给 IV 时用分片序号）；没有 #EXT-X-ENDLIST 的是直播流，下不了；
  3. 几条连接同时下分片：开几条按实测速度自己调（adaptive.Limiter，最多 CONNECTIONS 条），每条连接一直复用
     （keep-alive：分片小，每片重新握手的时间比下载还长）；每片出错重试 RETRIES 次；下好的分片放在视频旁边的 <名字>.hls/ 里，
     断了、停了再下只补没下完的（还是同一路才接着，_same_source）；
  4. 按顺序拼起来，用 PyAV 不重新编码地封装成 mp4（stream copy），再删掉分片。#EXT-X-DISCONTINUITY 处时间戳会重新算
     （几段视频拼起来的，比如中间插的广告）：按它分段，后一段整体接在前一段末尾，画面和声音一起挪，保持同步。
"""
from __future__ import annotations

import json
import queue
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from cyber_worker.automation.media import adaptive

CONNECTIONS = 32           # 最多同时开几条（实际开几条按速度自己调）
BUSY_CODES = (429, 503)
RETRIES = 3
BACKOFF = 1.0              # 重试等 1、2、4 秒
TICK = 0.2                 # 主线程报进度的间隔
PLAYLIST_MAX = 8 << 20
SAME_SHARE = 0.05          # 各路时长差在 5% 或 SAME_SECONDS 以内算同一段内容（有的一路多插了片头）
SAME_SECONDS = 15.0
LIVE_TEXT = "这是直播流，没有结尾，下不了"
CIPHER_TEXT = "这个视频的加密方式（{0}）不支持，下不了"
EMPTY_TEXT = "播放列表里没有视频分片"
ODD_TEXT = ("这个网站更高清晰度的那几路长 {0} 分钟，和这个视频（{1} 分钟）对不上，放的是别的内容，没有用；"
            "下的是对得上的里面最清楚的")
SOURCE_FILE = "source.json"  # 分片文件夹里记着是哪一路的：接着下时对不上就从头来
_ATTR = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


def is_hls(url: str, content_type: str = "") -> bool:
    ctype = content_type.lower()
    return urllib.parse.urlparse(url).path.lower().endswith(".m3u8") or "mpegurl" in ctype


def attrs(line: str) -> dict[str, str]:
    """#EXT-X-…: 后面的属性表（KEY=VALUE，带引号的去引号）。"""
    return {k: v.strip('"') for k, v in _ATTR.findall(line.partition(":")[2])}


@dataclass
class Variant:
    uri: str
    bandwidth: int = 0
    width: int = 0
    height: int = 0
    audio: str | None = None   # 声音那一组的 GROUP-ID

    def rank(self) -> tuple:
        return -min(self.width, self.height) if self.width else 0, -self.width * self.height, -self.bandwidth


@dataclass
class Key:
    method: str
    uri: str = ""
    iv: bytes | None = None


@dataclass
class Segment:
    uri: str
    seq: int
    duration: float = 0.0
    byterange: tuple[int, int] | None = None   # (起点, 长度)
    key: Key | None = None
    init: bool = False                          # #EXT-X-MAP 的初始化分片
    disc: int = 0                               # 第几段（每个 #EXT-X-DISCONTINUITY 加一）


@dataclass
class Playlist:
    variants: list[Variant] = field(default_factory=list)
    audio: dict[str, str] = field(default_factory=dict)      # GROUP-ID → 声音那一路的播放列表（默认的优先）
    segments: list[Segment] = field(default_factory=list)
    ended: bool = False

    @property
    def master(self) -> bool:
        return bool(self.variants)

    @property
    def seconds(self) -> float:
        return sum(s.duration for s in self.segments if not s.init)


def _byterange(value: str, last_end: int) -> tuple[int, int]:
    length, _, start = value.partition("@")
    return (int(start) if start else last_end), int(length)


def parse(text: str, base: str) -> Playlist:
    """解析一个播放列表（主播放列表或媒体播放列表），地址都换成绝对地址。"""
    pl = Playlist()
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    if not lines or not lines[0].startswith("#EXTM3U"):
        raise ValueError("不是 m3u8 播放列表")
    seq, key, init_map, pending_inf, pending_range, last_end, disc = 0, None, None, None, None, 0, 0
    stream: dict | None = None
    defaults: dict[str, str] = {}
    for line in lines[1:]:
        if line.startswith("#EXT-X-STREAM-INF"):
            stream = attrs(line)
        elif line.startswith("#EXT-X-MEDIA:"):
            a = attrs(line)
            if a.get("TYPE") == "AUDIO" and a.get("URI"):
                gid = a.get("GROUP-ID", "")
                if gid not in pl.audio or (a.get("DEFAULT") == "YES" and gid not in defaults):
                    pl.audio[gid] = urllib.parse.urljoin(base, a["URI"])
                    if a.get("DEFAULT") == "YES":
                        defaults[gid] = pl.audio[gid]
        elif line.startswith("#EXT-X-MEDIA-SEQUENCE"):
            seq = int(line.partition(":")[2] or 0)
        elif line.startswith("#EXT-X-KEY"):
            a = attrs(line)
            method = a.get("METHOD", "NONE")
            iv = bytes.fromhex(a["IV"][2:].rjust(32, "0")) if a.get("IV", "").lower().startswith("0x") else None
            key = None if method == "NONE" else Key(method, urllib.parse.urljoin(base, a.get("URI", "")), iv)
        elif line.startswith("#EXT-X-MAP"):
            a = attrs(line)
            br = _byterange(a["BYTERANGE"], 0) if a.get("BYTERANGE") else None
            init_map = Segment(urllib.parse.urljoin(base, a["URI"]), -1, byterange=br, key=key, init=True, disc=disc)
            pl.segments.append(init_map)
        elif line.startswith("#EXTINF"):
            pending_inf = float(line.partition(":")[2].split(",")[0] or 0)
        elif line.startswith("#EXT-X-BYTERANGE"):
            pending_range = _byterange(line.partition(":")[2], last_end)
        elif line.startswith("#EXT-X-DISCONTINUITY") and not line.startswith("#EXT-X-DISCONTINUITY-SEQUENCE"):
            disc += 1
        elif line.startswith("#EXT-X-ENDLIST"):
            pl.ended = True
        elif not line.startswith("#"):
            uri = urllib.parse.urljoin(base, line)
            if stream is not None:
                w, _, h = stream.get("RESOLUTION", "").partition("x")
                pl.variants.append(Variant(uri, int(stream.get("BANDWIDTH") or 0), int(w or 0) if w.isdigit() else 0,
                                           int(h or 0) if h.isdigit() else 0, stream.get("AUDIO")))
                stream = None
            elif pending_inf is not None:
                pl.segments.append(Segment(uri, seq, pending_inf, pending_range, key, disc=disc))
                if pending_range:
                    last_end = pending_range[0] + pending_range[1]
                seq, pending_inf, pending_range = seq + 1, None, None
    return pl


def best_variant(pl: Playlist) -> Variant:
    return min(pl.variants, key=Variant.rank)


def choose_variant(top: Playlist, load: Callable[[str], Playlist]) -> tuple[Variant, str]:
    """主播放列表里挑一路：（挑中的, 给用户的说明）。load(地址) 读一路的播放列表。
    各路按时长分组，路数最多的那组才是这个视频（一样多就用排在最前面那路所在的组：播放器从它开播），在组里挑最清楚的。
    有更清楚的因为时长对不上没挑时才有说明；读不到的、直播的那路不参加比较。"""
    best = best_variant(top)
    if len({v.uri for v in top.variants}) < 2:
        return best, ""

    def seconds(v: Variant) -> float:
        try:
            pl = load(v.uri)
        except (OSError, ValueError):
            return 0.0
        return pl.seconds if pl.ended else 0.0

    with ThreadPoolExecutor(max_workers=min(4, len(top.variants))) as pool:
        lengths = list(pool.map(seconds, top.variants))
    groups: list[list[tuple[Variant, float]]] = []
    for v, sec in zip(top.variants, lengths, strict=True):
        if not sec:
            continue
        home = next((g for g in groups if abs(g[0][1] - sec) <= max(SAME_SECONDS, SAME_SHARE * g[0][1])), None)
        if home is None:
            groups.append([(v, sec)])
        else:
            home.append((v, sec))
    if not groups:
        return best, ""
    same = max(groups, key=len)  # 一样多时 max 取先出现的那组
    picked = min((v for v, _ in same), key=Variant.rank)
    odd = next((sec for g in groups if g is not same for v, sec in g if v is best), 0.0)
    if not odd:
        return picked, ""
    return picked, ODD_TEXT.format(round(odd / 60), round(same[0][1] / 60))


class Hls:
    """一个 m3u8 地址 → 一个 mp4。opener(req) 打开请求（出错换成用户看得懂的说法），progress(got, total) 报字节数。"""

    def __init__(self, headers: dict, opener, progress=None):
        self.headers, self.opener, self.progress = headers, opener, progress
        self._keys: dict[str, bytes] = {}
        self.note = ""  # 挑清晰度时要告诉用户的话（choose_variant）

    def _get(self, url: str, byterange: tuple[int, int] | None = None, limit: int | None = None) -> bytes:
        h = dict(self.headers)
        if byterange:
            h["Range"] = f"bytes={byterange[0]}-{byterange[0] + byterange[1] - 1}"
        for n in range(RETRIES):
            try:
                with self.opener(urllib.request.Request(url, headers=h)) as r:
                    return r.read(limit) if limit else r.read()
            except (ValueError, OSError) as e:  # 服务器限速：等它说的时间再要；别的错、最后一次照样抛
                refused = e if isinstance(e, urllib.error.HTTPError) else e.__cause__
                if not isinstance(refused, urllib.error.HTTPError) or refused.code not in BUSY_CODES or n == RETRIES - 1:
                    raise
                time.sleep(adaptive.retry_after(refused, BACKOFF * 2 ** n))
        raise AssertionError("走不到这里")

    def sample(self, pl: Playlist, at: float = 0.0) -> bytes:
        """第 at 秒那一片（fMP4 带上它的初始化分片、加密的解开）：单独打得开，截图、看画面大小用，不用读别的分片。"""
        init, now = b"", 0.0
        last = max((i for i, s in enumerate(pl.segments) if not s.init), default=-1)
        for i, s in enumerate(pl.segments):
            if s.init:
                init = self._decrypt(s, self._get(s.uri, s.byterange))
                continue
            now += s.duration
            if now > at or i == last:
                return init + self._decrypt(s, self._get(s.uri, s.byterange))
        return b""

    def playlist(self, url: str) -> Playlist:
        return parse(self._get(url, limit=PLAYLIST_MAX).decode("utf-8", "replace"), url)

    def media_playlists(self, url: str) -> list[Playlist]:
        top = self.playlist(url)
        if not top.master:
            out = [top]
        else:
            v, self.note = choose_variant(top, self.playlist)
            out = [self.playlist(v.uri)]
            if v.audio and v.audio in top.audio:
                out.append(self.playlist(top.audio[v.audio]))
        for pl in out:
            if not pl.ended:
                raise ValueError(LIVE_TEXT)
            if not any(not s.init for s in pl.segments):
                raise ValueError(EMPTY_TEXT)
            for s in pl.segments:
                if s.key and s.key.method != "AES-128":
                    raise ValueError(CIPHER_TEXT.format(s.key.method))
        return out

    def _decrypt(self, seg: Segment, data: bytes) -> bytes:
        if seg.key is None:
            return data
        from Crypto.Cipher import AES
        k = self._keys.get(seg.key.uri)
        if k is None:
            k = self._keys[seg.key.uri] = self._get(seg.key.uri)[:16]
        iv = seg.key.iv or max(seg.seq, 0).to_bytes(16, "big")
        out = AES.new(k, AES.MODE_CBC, iv).decrypt(data)
        pad = out[-1] if out else 0
        return out[:-pad] if 0 < pad <= 16 else out   # PKCS7

    def download(self, url: str, path: Path) -> Path:
        """下完封装成 path（.mp4）。分片放在 <path>.hls/，下好的再下时跳过。"""
        lists = self.media_playlists(url)
        work = path.with_name(path.name + ".hls")
        self._same_source(work, lists)
        jobs = [(t, i, s) for t, pl in enumerate(lists) for i, s in enumerate(pl.segments)]
        done = {(t, i): f.stat().st_size for t, i, _ in jobs if (f := work / f"{t}-{i:06d}.seg").exists()}
        lock = threading.Lock()
        todo: queue.Queue = queue.Queue()
        for t, i, s in jobs:
            if (t, i) not in done:
                todo.put((t, i, s))
        limiter, busy = adaptive.Limiter(top=CONNECTIONS), {}

        def fetch(job, session: adaptive.KeepAlive) -> None:
            t, i, s = job
            last: BaseException | None = None
            for n in range(RETRIES + 1):
                try:
                    h = dict(self.headers)
                    if s.byterange:
                        h["Range"] = f"bytes={s.byterange[0]}-{s.byterange[0] + s.byterange[1] - 1}"
                    with session.open(s.uri, h) as r:
                        data = self._decrypt(s, r.read())
                    tmp = work / f"{t}-{i:06d}.part"
                    tmp.write_bytes(data)
                    tmp.replace(work / f"{t}-{i:06d}.seg")
                    with lock:
                        done[(t, i)] = len(data)
                    return
                except urllib.error.HTTPError as e:
                    if e.code not in BUSY_CODES:
                        raise
                    with lock:
                        busy[(t, i)] = busy.get((t, i), 0) + 1
                        if busy[(t, i)] > RETRIES * 2:
                            raise
                    limiter.busy(adaptive.retry_after(e, BACKOFF))  # 少开几条，等到服务器说的时间；这片放回队列
                    todo.put(job)
                    return
                except (ValueError, urllib.error.URLError, OSError) as e:
                    last = e
                if n < RETRIES:
                    time.sleep(BACKOFF * 2 ** n)
            raise last

        def got() -> int:
            with lock:
                return sum(done.values())

        errors = adaptive.run_pool(todo, fetch, limiter, got, lambda: self._report(done, len(jobs), lock))
        if errors:
            raise errors[0]
        self._report(done, len(jobs), lock)
        remux([self._join(work, t, pl) for t, pl in enumerate(lists)], path)
        shutil.rmtree(work, ignore_errors=True)
        return path

    @staticmethod
    def _same_source(work: Path, lists: list[Playlist]) -> None:
        """准备分片文件夹：里面是另一路（别的清晰度、别的内容）的分片就清掉，混着拼出来是坏的。
        只比路径和分片数，不比 ? 后面的（常是会过期的签名）。"""
        key = [[urllib.parse.urlparse(pl.segments[0].uri).path, len(pl.segments)] for pl in lists]
        mark = work / SOURCE_FILE
        try:
            same = json.loads(mark.read_text()) == key
        except (OSError, ValueError):
            same = False
        if not same:
            shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True, exist_ok=True)
        mark.write_text(json.dumps(key))

    @staticmethod
    def _join(work: Path, t: int, pl: Playlist) -> list[Path]:
        """一路的分片按段（#EXT-X-DISCONTINUITY 之间）拼成几个文件；fMP4 的段没有自己的初始化分片就沿用上一个。"""
        groups: dict[int, list[int]] = {}
        for i, s in enumerate(pl.segments):
            groups.setdefault(s.disc, []).append(i)
        files, init = [], None
        fmp4 = any(s.init for s in pl.segments)
        for g, idx in groups.items():
            out_path = work / f"track{t}-{g:04d}{'.mp4' if fmp4 else '.ts'}"
            own_init = pl.segments[idx[0]].init
            with open(out_path, "wb") as out:
                if fmp4 and not own_init and init is not None:
                    with open(init, "rb") as f:
                        shutil.copyfileobj(f, out)
                for i in idx:
                    seg = work / f"{t}-{i:06d}.seg"
                    if pl.segments[i].init:
                        init = seg
                    with open(seg, "rb") as f:
                        shutil.copyfileobj(f, out)
            if any(not pl.segments[i].init for i in idx):
                files.append(out_path)
        return files

    def _report(self, done: dict, count: int, lock) -> None:
        if not self.progress:
            return
        with lock:
            got, n = sum(done.values()), len(done)
        total = round(got / n * count) if n else 0   # 分片大小差不多：按已下的平均值估总大小
        self.progress(got, max(total, got))


def remux(tracks: list[list[Path]], out: Path) -> None:
    """几路（第一路的画面和声音，后面几路只取声音），每路是按段分开的几个文件，不重新编码地封装进一个 mp4（stream copy）。
    每段的时间戳接在上一段末尾（段内相对位置不变），几路按时间交错写；时间戳往回走的坏包丢掉。"""
    import heapq

    import av
    tmp = out.with_name(out.name + ".mux")
    with av.open(str(tmp), "w", format="mp4") as dst:
        outs: dict[tuple[int, str], object] = {}
        for t, files in enumerate(tracks):
            with av.open(str(files[0])) as c:
                for s in c.streams:
                    if (s.type == "audio" or (t == 0 and s.type == "video")) and (t, s.type) not in outs:
                        outs[(t, s.type)] = dst.add_stream_from_template(s)

        def packets(t: int, files: list[Path]):
            end = 0.0  # 已经接上的时间线到哪了（秒）
            for path in files:
                with av.open(str(path)) as c:
                    picked = [s for s in c.streams if (t, s.type) in outs]
                    first: dict[int, object] = {}
                    for s in picked:  # 每路只取这一种的第一条流
                        first.setdefault(s.type, s)
                    picked = list(first.values())
                    if not picked:
                        continue
                    start, top = None, end
                    for pkt in c.demux(picked):
                        if pkt.dts is None:
                            continue
                        tb = pkt.time_base
                        sec = float(pkt.dts * tb)
                        start = sec if start is None else start
                        shift = round((end - start) / tb)
                        pkt.dts += shift
                        if pkt.pts is not None:
                            pkt.pts += shift
                        at = float(pkt.dts * tb)
                        top = max(top, at + float((pkt.duration or 0) * tb))
                        yield at, t, pkt, outs[(t, pkt.stream.type)]
                    end = top

        last: dict[int, float] = {}
        for at, _, pkt, o in heapq.merge(*(packets(t, f) for t, f in enumerate(tracks) if f), key=lambda x: (x[0], x[1])):
            if at <= last.get(id(o), -1.0):
                continue  # 时间戳往回走（坏包）：mp4 不收，丢掉
            last[id(o)] = at
            pkt.stream = o
            dst.mux(pkt)
    tmp.replace(out)
