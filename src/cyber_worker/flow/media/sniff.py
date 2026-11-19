"""找网页里的视频（media sniffing）：网页里直接读不到视频地址时，用系统网页引擎在后台把网页打开、让视频静音播放，
收集它加载过的视频地址，再一个个看清楚是什么。

找什么、怎么找写在 sniff.js 里（各平台共用），在后台网页（headless.py，各平台一个薄外壳）里跑；
没有外壳的平台（Windows 还没写）自动退回只读网页源码。
只读公开网页（不带登录状态），不点按钮、不填表；要登录或有版权加密的照旧下不了。

  collect：在后台网页里跑脚本，收集地址（最多等 WAIT 秒；找到以后 SETTLE 秒没有新的就收）；
  find：去掉 HLS 的分片、DASH（.mpd，还下不了）、重复的；每个读出时长、清晰度、大小，截一张缩略图（PyAV）；
        短于 MIN_SECONDS 的（广告、片头）不要；时长差不多的算同一个视频的几种清晰度，留最清楚的；长的排前面。
"""
from __future__ import annotations

import hashlib
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from cyber_worker.flow.media import headless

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
    how: str     # net：网络请求；tag：<video> 的地址；og：og:video；page：写在网页里的（播放器设置、属性、参数）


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

    def public(self) -> dict:
        return asdict(self)


def available(path: str | None = None) -> bool:
    return headless.available(path)


def collect(url: str, path: str | None = None, wait: float = WAIT, settle: float = SETTLE) -> tuple[list[Found], str]:
    """在后台网页里跑找视频的脚本：（找到的地址, 网页标题）。这个平台没有后台网页就是空的。"""
    found: dict[str, Found] = {}
    title, last = "", None
    with closing(headless.run(url, SCRIPT, wait, path)) as rows:
        for row in rows:
            if found and last is not None and time.monotonic() - last >= settle:
                break
            if row is None:
                continue
            if row.get("url") and row["url"] not in found:
                found[row["url"]] = Found(row["url"], row.get("page") or url, row.get("how") or "")
                last = time.monotonic()
            elif row.get("title"):
                title = str(row["title"])
    return list(found.values()), title


def _kind(url: str) -> str:
    path = urllib.parse.urlparse(url).path.lower()
    for ext, kind in ((".m3u8", "hls"), (".mpd", "dash"), (".ts", "seg"), (".m4s", "seg"),
                      (".jpg", "image"), (".jpeg", "image"), (".png", "image"), (".webp", "image"), (".gif", "image")):
        if path.endswith(ext):
            return kind
    return "file"


def usable(found: list[Found]) -> list[Found]:
    """能下的那几个：HLS 播放列表和视频文件；HLS 旁边同一个目录里的 .mp4 多半是它的分片，不要；DASH 还下不了。"""
    lists = [f for f in found if _kind(f.url) == "hls"]
    dirs = {f.url.rsplit("/", 1)[0] for f in lists}
    files = [f for f in found if _kind(f.url) == "file" and f.url.rsplit("/", 1)[0] not in dirs]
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

    from cyber_worker.flow.media import hls
    thumb = thumb_dir / (hashlib.sha1(f.url.encode()).hexdigest()[:16] + ".jpg")
    is_hls = _kind(f.url) == "hls"
    media, bandwidth = f.url, 0
    try:
        if is_hls:
            def opener(req):
                return urllib.request.urlopen(req, timeout=TIMEOUT)
            top = hls.Hls(_headers(f.page), opener).playlist(f.url)
            if top.master:
                v = hls.best_variant(top)
                media, bandwidth = v.uri, v.bandwidth
        with av.open(media, options=_av_options(f.page)) as c:
            v = next((s for s in c.streams if s.type == "video"), None)
            if v is None:
                return None
            w, h = v.codec_context.width, v.codec_context.height
            seconds = c.duration / 1e6 if c.duration else float(v.duration * v.time_base) if v.duration else 0.0
            ok = _thumb(c, v, seconds, thumb)
        if not ok:  # 服务器不支持跳着读：重新打开，取开头那一帧
            with av.open(media, options=_av_options(f.page)) as c:
                ok = _thumb(c, c.streams.video[0], 0, thumb)
    except Exception:  # noqa: BLE001 —— 打不开就不列
        return None
    size = int(bandwidth * seconds / 8) if is_hls else _size(f.url, f.page)
    return Candidate(f.url, f.page, round(seconds, 1), w, h, size, is_hls, thumb.name if ok else "")


def find(url: str, thumb_dir: Path, path: str | None = None, say=lambda **kw: None) -> tuple[list[Candidate], str]:
    """网页里能下的视频（长的在前）和网页标题。"""
    found, title = collect(url, path)
    return candidates(found, thumb_dir, say), title


def candidates(found: list[Found], thumb_dir: Path, say=lambda **kw: None) -> list[Candidate]:
    """一堆视频地址 → 能挑的视频：去掉分片、短片，同一个视频的几种清晰度留最清楚的，长的在前。"""
    picks = usable(found)
    if not picks:
        return []
    thumb_dir.mkdir(parents=True, exist_ok=True)
    _prune(thumb_dir)
    say(step=f"找到 {len(picks)} 个视频地址，正在看清楚")
    with ThreadPoolExecutor(max_workers=min(6, len(picks))) as pool:
        got = [c for c in pool.map(lambda f: describe(f, thumb_dir), picks) if c and c.seconds >= MIN_SECONDS]
    kept: list[Candidate] = []
    for c in sorted(got, key=lambda c: (-min(c.width, c.height), -c.bytes)):  # 同一个视频：留最清楚的
        if not any(abs(c.seconds - k.seconds) <= SAME_SECONDS for k in kept):
            kept.append(c)
    return sorted(kept, key=lambda c: -c.seconds)


def _prune(folder: Path, age: float = 86400) -> None:
    """一天前的缩略图删掉（只在挑视频的时候用）。"""
    now = time.time()
    for p in folder.glob("*.jpg"):
        try:
            if now - p.stat().st_mtime > age:
                p.unlink()
        except OSError:
            pass
