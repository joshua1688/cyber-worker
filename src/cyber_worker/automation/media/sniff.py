"""找网页里的视频（media sniffing）：网页里直接读不到视频地址时，用系统网页引擎在后台把网页打开、让视频静音播放，
收集它加载过的视频地址，再一个个看清楚是什么。

找什么、怎么找写在 sniff.js 里（各平台共用），在后台网页（headless.py，各平台一个薄外壳）里跑；
没有外壳的平台（Windows 还没写）自动退回只读网页源码。
只读公开网页（不带登录状态），不点按钮、不填表；要登录或有版权加密的照旧下不了。

  collect：在后台网页里跑脚本，收集地址（最多等 WAIT 秒；找到以后 SETTLE 秒没有新的就收）；
           后台网页走抓包代理时，这段时间里它（各层子网页、播放器的 worker）请求过的视频也从抓包记录里补进来——
           脚本看不到的（播放器自己 fetch 的播放列表、跨站子网页里的）记录里都有，类型按服务器说的认；
  find：去掉 HLS 的分片、DASH（.mpd，还下不了）、重复的；每个读出时长、清晰度、大小，截一张缩略图（PyAV）；
        短于 MIN_SECONDS 的（广告、片头）不要；同一个播放器里时长差不多的算同一个视频的几种清晰度，留最清楚的；
        按网页上的先后排（一部剧的几集：页面上第一个就是第一集），不按谁先加载出来、也不按长短。
"""
from __future__ import annotations

import hashlib
import io
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from cyber_worker.automation.media import headless

SCRIPT = Path(__file__).with_name("sniff.js")  # 找视频的脚本，在后台网页里跑（headless）
WAIT = 15.0          # 最多等几秒
SETTLE = 4.0         # 找到以后这么久没有新的就收
MIN_SECONDS = 20.0   # 短于这个的不列（广告、片头、动图）
SAME_SECONDS = 1.5   # 时长差这么多以内算同一个视频
MAX_PROBE = 12       # 最多细看几个地址
THUMB_WIDTH = 320
TIMEOUT = 20
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
              "Version/18.0 Safari/605.1.15")


@dataclass
class Found:
    url: str
    page: str    # 在哪一层网页找到的（下载时当 Referer）
    how: str     # net：网络请求；tag：<video> 的地址；og：og:video；page：写在网页里的（播放器设置、属性、参数）；
                 # capture：抓包记录里的
    order: tuple = ()  # 在网页上的位置：(第几个播放器, 里面第几个, …, 找到的先后)；排序用
    mime: str = ""     # 服务器说的类型（抓包记录里才有）：地址没有扩展名时靠它认播放列表


@dataclass
class Candidate:
    url: str
    referer: str
    seconds: float
    width: int
    height: int
    bytes: int     # 大概多大（不知道 = 0）
    hls: bool
    thumb: str = ""  # 缩略图文件名（在 thumb_dir 里）
    order: tuple = ()  # 在网页上的位置（Found.order）

    def public(self) -> dict:
        return asdict(self)


def available(path: str | None = None) -> bool:
    return headless.available(path)


# 抓包记录里查视频请求：(从, 到) 两个时间（time.time）→ [(地址, 发起的网页, 类型)]
CaptureLookup = Callable[[float, float], list[tuple[str, str, str]]]


def collect(url: str, path: str | None = None, wait: float = WAIT, settle: float = SETTLE,
            captured: CaptureLookup | None = None) -> tuple[list[Found], str]:
    """在后台网页里跑找视频的脚本：（找到的地址, 网页标题）。这个平台没有后台网页就是空的。"""
    found: dict[str, Found] = {}
    layouts: dict[str, list[str]] = {}  # 每一层网页里的播放器，按页面上的先后
    title, last = "", None
    began = time.time()
    with closing(headless.run(url, SCRIPT, wait, path)) as rows:
        for row in rows:
            if found and last is not None and time.monotonic() - last >= settle:
                break
            if row is None:
                continue
            if isinstance(row.get("layout"), list) and row.get("page"):
                layouts[str(row["page"])] = [str(x) for x in row["layout"]]
            elif row.get("url") and row["url"] not in found:
                found[row["url"]] = Found(row["url"], row.get("page") or url, row.get("how") or "")
                last = time.monotonic()
            elif row.get("title"):
                title = str(row["title"])
    if captured is not None:
        _add_captured(found, captured, began, url, layouts)
    out = list(found.values())
    for k, f in enumerate(out):
        f.order = (*place(f.page, f.url, layouts), k)
    return out, title


BEYOND = 10**6  # 在页面上找不到位置的：排在找得到的后面


def _add_captured(found: dict[str, Found], captured: CaptureLookup, began: float, url: str,
                  layouts: dict[str, list[str]]) -> None:
    """抓包记录里这段时间的视频请求：只要由这个网页（或它里面的子网页、脚本找到的视频所在网页）发起的，
    别的窗口同时在看的网页不算。脚本已经找到的地址补上类型。"""
    # 跨站请求浏览器默认只带来源网站（https://站点/）当 Referer：按完整地址或来源网站认
    pages = {key for p in [url, *layouts, *(f.page for f in found.values())] for key in (_same(p), _origin(p))}
    try:
        rows = captured(began - 1, time.time() + 1)
    except Exception:  # noqa: BLE001 - 记录读不了：只用脚本找到的
        return
    for media, page, mime in rows:
        if not page or (_same(page) not in pages and _origin(page) not in pages):
            continue
        if media in found:
            found[media].mime = found[media].mime or mime
        else:
            found[media] = Found(media, page, "capture", mime=mime)


def _same(url: str) -> str:
    """比地址用：不管 http / https、结尾的斜杠。"""
    u = urllib.parse.urlparse(url)
    return (u.netloc + u.path).rstrip("/") + (f"?{u.query}" if u.query else "")


def _origin(url: str) -> str:
    return urllib.parse.urlparse(url).netloc + "/"


def place(page: str, url: str, layouts: dict[str, list[str]]) -> tuple:
    """一个视频地址在最外层网页上的位置：它所在的那层网页在上一层里是第几个播放器，一层层往外数，最后是它在自己那层里第几个。
    不在任何一层的列表里 = 最外层（空）。"""
    def frame_at(p: str, depth: int) -> tuple:
        if depth > 5:
            return ()
        for parent, items in layouts.items():
            keys = [_same(x) for x in items]
            if _same(p) in keys and _same(parent) != _same(p):
                return (*frame_at(parent, depth + 1), keys.index(_same(p)))
        return ()
    own = [_same(x) for x in layouts.get(page, [])]
    return (*frame_at(page, 0), own.index(_same(url)) if _same(url) in own else BEYOND)


def _kind(url: str, mime: str = "") -> str:
    path = urllib.parse.urlparse(url).path.lower()
    for ext, kind in ((".m3u8", "hls"), (".mpd", "dash"), (".ts", "seg"), (".m4s", "seg"),
                      (".jpg", "image"), (".jpeg", "image"), (".png", "image"), (".webp", "image"), (".gif", "image")):
        if path.endswith(ext):
            return kind
    m = mime.lower()
    for part, kind in (("mpegurl", "hls"), ("dash+xml", "dash"), ("mp2t", "seg"), ("iso.segment", "seg"),
                       ("image/", "image"), ("audio/", "audio")):
        if part in m:
            return kind
    return "file"


def usable(found: list[Found]) -> list[Found]:
    """能下的那几个：HLS 播放列表和视频文件；HLS 旁边同一个目录里的 .mp4 多半是它的分片，不要；DASH 还下不了。"""
    lists = [f for f in found if _kind(f.url, f.mime) == "hls"]
    dirs = {f.url.rsplit("/", 1)[0] for f in lists}
    files = [f for f in found if _kind(f.url, f.mime) == "file" and f.url.rsplit("/", 1)[0] not in dirs]
    return (lists + files)[:MAX_PROBE]


def _headers(referer: str) -> dict:
    return {"User-Agent": USER_AGENT, **({"Referer": referer} if referer else {})}


def _av_options(referer: str) -> dict:
    return {"user_agent": USER_AGENT, "timeout": str(TIMEOUT * 1_000_000),
            **({"headers": f"Referer: {referer}\r\n"} if referer else {})}


def _thumb(container, stream, seconds: float, dest: Path) -> bool:
    """截一张缩略图：往后跳一点（片头常是黑的），存 JPEG。"""
    try:
        if seconds > 6:
            container.seek(int(min(seconds * 0.1, 5) * 1_000_000))
        frame = next(container.decode(stream), None)
        if frame is None:
            return False
        img = frame.to_image()
        img.thumbnail((THUMB_WIDTH, THUMB_WIDTH))
        img.convert("RGB").save(dest, quality=80)
        return True
    except Exception:  # noqa: BLE001 —— 截不到就没有缩略图
        return False


def _size(url: str, referer: str) -> int:
    req = urllib.request.Request(url, method="HEAD", headers=_headers(referer))
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return int(r.headers.get("Content-Length") or 0)
    except Exception:  # noqa: BLE001
        return 0


def describe(f: Found, thumb_dir: Path) -> Candidate | None:
    """看清楚一个地址：时长、画面大小、大概多大、缩略图。打不开、没有画面的返回 None。"""
    import av

    thumb = thumb_dir / (hashlib.sha1(f.url.encode()).hexdigest()[:16] + ".jpg")
    if _kind(f.url, f.mime) == "hls":
        return _describe_hls(f, thumb)
    try:
        with av.open(f.url, options=_av_options(f.page)) as c:
            v = next((s for s in c.streams if s.type == "video"), None)
            if v is None:
                return None
            w, h = v.codec_context.width, v.codec_context.height
            seconds = c.duration / 1e6 if c.duration else float(v.duration * v.time_base) if v.duration else 0.0
            ok = _thumb(c, v, seconds, thumb)
        if not ok:  # 服务器不支持跳着读：重新打开，取开头那一帧
            with av.open(f.url, options=_av_options(f.page)) as c:
                ok = _thumb(c, c.streams.video[0], 0, thumb)
    except Exception:  # noqa: BLE001 —— 打不开就不列
        return None
    return Candidate(f.url, f.page, round(seconds, 1), w, h, _size(f.url, f.page), False, thumb.name if ok else "", f.order)


def _describe_hls(f: Found, thumb: Path) -> Candidate | None:
    """播放列表：时长、清晰度、码率列表里写着，只取开头附近的一片来截图（整个交给 FFmpeg 打开，
    服务器限速时它会一片片试下去，卡好几分钟）。那一片取不到，列表里写了清晰度的照样列，只是没有缩略图。"""
    import av

    from cyber_worker.automation.media import hls
    w = h = bandwidth = 0
    reader = hls.Hls(_headers(f.page), lambda req: urllib.request.urlopen(req, timeout=TIMEOUT))
    try:
        pl = reader.playlist(f.url)
        if pl.master:
            v, _ = hls.choose_variant(pl, reader.playlist)
            w, h, bandwidth = v.width, v.height, v.bandwidth
            pl = reader.playlist(v.uri)
        seconds = pl.seconds
    except Exception:  # noqa: BLE001 —— 列表读不了就不列
        return None
    ok = False
    try:
        with av.open(io.BytesIO(reader.sample(pl, min(seconds * 0.1, 5) if seconds > 6 else 0))) as c:
            s = c.streams.video[0]
            w, h = s.codec_context.width or w, s.codec_context.height or h
            ok = _thumb(c, s, 0, thumb)
    except Exception:  # noqa: BLE001 —— 没有画面、取不到那一片
        ok = False
    if not (w and h):
        return None
    return Candidate(f.url, f.page, round(seconds, 1), w, h, int(bandwidth * seconds / 8), True,
                     thumb.name if ok else "", f.order)


def find(url: str, thumb_dir: Path, path: str | None = None, say=lambda **kw: None,
         captured: CaptureLookup | None = None) -> tuple[list[Candidate], str]:
    """网页里能下的视频（长的在前）和网页标题。"""
    found, title = collect(url, path, captured=captured)
    return candidates(found, thumb_dir, say), title


def candidates(found: list[Found], thumb_dir: Path, say=lambda **kw: None) -> list[Candidate]:
    """一堆视频地址 → 能挑的视频：去掉分片、短片，同一个视频的几种清晰度留最清楚的，按网页上的先后排。
    没有位置的（读网页源码找到的）照给进来的先后。"""
    picks = usable(found)
    if not picks:
        return []
    thumb_dir.mkdir(parents=True, exist_ok=True)
    _prune(thumb_dir)
    say(step=f"找到 {len(picks)} 个视频，正在读取每个视频的时长和清晰度")
    with ThreadPoolExecutor(max_workers=min(6, len(picks))) as pool:
        got = [c for c in pool.map(lambda f: describe(f, thumb_dir), picks) if c and c.seconds >= MIN_SECONDS]
    kept: list[Candidate] = []
    # 同一个视频的几种清晰度：同一个播放器（同一层网页）里时长差不多的，留最清楚的；不同播放器里长度相近的是不同的几集
    for c in sorted(got, key=lambda c: (-min(c.width, c.height), -c.bytes)):
        if not any(abs(c.seconds - k.seconds) <= SAME_SECONDS and c.referer == k.referer for k in kept):
            kept.append(c)
    first = {id(c): k for k, c in enumerate(got)}
    return sorted(kept, key=lambda c: (c.order or (BEYOND,), first[id(c)]))


def _prune(folder: Path, age: float = 86400) -> None:
    """一天前的缩略图删掉（只在挑视频的时候用）。"""
    now = time.time()
    for p in folder.glob("*.jpg"):
        try:
            if now - p.stat().st_mtime > age:
                p.unlink()
        except OSError:
            pass
