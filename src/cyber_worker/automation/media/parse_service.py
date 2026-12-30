"""公开视频解析（video parse service）：用户在 设置 › 解析服务 里填的解析地址。

一个解析地址收一个视频链接，回一个视频文件地址：
  - 地址里有 {url} 就把编码后的链接填进去，没有就接在末尾（`https://parse.example.com/api?url=` + 链接）；
  - 回来的可以是视频本身（跳转到视频文件）、带视频地址的 JSON，或放着视频的网页，三种都认；
  - 地址既没有 {url}、也不以 = 结尾的，是要填链接、点按钮的解析网页：在后台网页里自动填表、点「解析」（fill.js），
    看点了以后出来的视频地址（sniff.js 报的、结果区的下载链接）。

下载时（video_fetch 子进程里）所有地址一起解析：每个解出来的视频只读开头一小段，测连接时间（到第一个字节的毫秒数），
用 PyAV 读分辨率；先挑最清楚的（按短边），一样清楚挑连接最快的。每个地址这次解出的清晰度记下来，设置页显示「上次解出」。
只用于公开视频：原链接要登录或没权限（401 / 403）时不会走到这里（video_fetch 先报「下不了」）。

列表和每个地址上次的结果存在 user_data/parse_services.json：[{"url", "height", "at"}]，顺序就是设置页上的顺序。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

FILE = "parse_services.json"
ENV = "CW_PARSE_FILE"          # 下载子进程从这里找解析地址列表
CHECK_TIMEOUT = 8              # 设置页检测：连不上 8 秒就说
PARSE_TIMEOUT = 20             # 下载时一个地址最多等这么久
PLAY_WAIT = 12.0               # 源码里读不出时，播放页在后台网页里最多跑这么久
PLAY_SETTLE = 2.0              # 播放器加载了视频以后这么久没有新的就收
FILL_WAIT = 30.0               # 解析网页：填表、点解析、等结果，最多这么久
FILL_SETTLE = 3.0              # 点了以后出来视频地址，这么久没有新的就收
PROBE_FILLED = 8               # 点出来的地址读开头看是不是视频、多清楚，一个最多等这么久
FILL_PROBES = 8                # 最多看几个（文件在前，再 m3u8，再没扩展名的链接）
FILL_SCRIPT = Path(__file__).with_name("fill.js")
NO_RESULT = 12.0               # 点了解析以后这么久还没出视频地址：不再等满 FILL_WAIT，看是不是被人机验证挡了
HUMAN_CHECK = "解析网站要人机验证，后台过不去"  # 交给助手时它认这句话，换浏览器打开（验证那一步请用户来）


class PageSaid(Exception):
    """解析网页点了以后没出视频，只弹了一句提示（次数用完、链接不对）：原样报给用户。"""

    def __init__(self, page: str, said: str):
        super().__init__(f"解析网站（{page}）说：{said}")
        self.page, self.said = page, said


class HumanCheck(Exception):
    """解析网页点了以后被人机验证挡住（后台网页里过不去）：page 是那个解析网页。"""

    def __init__(self, page: str):
        super().__init__(f"{HUMAN_CHECK}：{page}")
        self.page = page
PROBE_BYTES = 1 << 20          # 读视频开头这么多字节来测速度、读分辨率
URL_MAX = 500
_LOCK = threading.Lock()


@dataclass
class Candidate:
    """一个解析地址解出来的视频。"""
    service: str
    media: str
    height: int        # 短边（竖屏 1080×1920 也算 1080）
    ms: int            # 连接时间：发出请求到收到第一个字节
    title: str = ""
    pixels: int = 0    # 宽 × 高
    bitrate: int = 0   # 每秒多少比特（文件大小 ÷ 时长）；算不出来 = 0

    def rank(self) -> tuple:
        """越小越好：先比短边（多少 p），再比总像素、码率，都一样选连得快的。"""
        return -self.height, -self.pixels, -self.bitrate, self.ms


@dataclass(frozen=True)
class Probe:
    """读视频开头一小段得到的画面信息。"""
    short: int         # 短边
    ms: int            # 连接毫秒
    pixels: int = 0
    bitrate: int = 0


# ---------------- 列表 ----------------

def load(path: Path) -> list[dict]:
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("url"), str)] if isinstance(rows, list) else []


def _write(path: Path, rows: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def clean_url(url: str) -> str:
    """检查一个解析地址；不合格抛 ValueError（原话给用户看）。"""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("解析地址要以 http:// 或 https:// 开头")
    if len(url) > URL_MAX or any(c in url for c in " \n\r\t"):
        raise ValueError("解析地址里不能有空格或换行")
    return url


def save(path: Path, urls: list[str]) -> list[dict]:
    """存新的列表（去空、去重，按给的顺序）；留下来的地址保留它上次的结果。"""
    with _LOCK:
        old = {r["url"]: r for r in load(path)}
        rows, seen = [], set()
        for u in urls:
            if not (u or "").strip():
                continue
            u = clean_url(u)
            if u not in seen:
                seen.add(u)
                rows.append(old.get(u) or {"url": u})
        _write(path, rows)
        return rows


def remember(path: Path, results: dict[str, int]) -> None:
    """记下每个地址这次解出的清晰度（短边）；不在列表里的不管。"""
    if not results:
        return
    with _LOCK:
        rows = load(path)
        at = dt.datetime.now().isoformat(timespec="seconds")
        for r in rows:
            if r["url"] in results:
                r["height"], r["at"] = results[r["url"]], at
        _write(path, rows)


def env_for(path: Path) -> dict[str, str]:
    """下载子进程的环境变量：带上解析地址列表在哪、读网页标题的小程序在哪（都在 user_data 里）。"""
    from cyber_worker.automation.media import headless
    return {**os.environ, ENV: str(path), **headless.env_for(path.parent)}


# ---------------- 设置页检测 ----------------

def check(url: str, timeout: float = CHECK_TIMEOUT) -> dict:
    """连一下解析地址本身：服务器回了话（哪怕说缺参数）就算连上，给出毫秒数。"""
    try:
        url = clean_url(url)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    req = urllib.request.Request(_fill(url, ""), headers={"User-Agent": _ua()})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read(1)
    except urllib.error.HTTPError:
        pass  # 有回应：服务器在
    except (urllib.error.URLError, TimeoutError, OSError):
        return {"ok": False, "error": "连不上，检查地址"}
    return {"ok": True, "ms": int((time.monotonic() - start) * 1000)}


# ---------------- 下载时解析 ----------------

def _ua() -> str:
    from cyber_worker.automation.media.video_fetch import USER_AGENT
    return USER_AGENT


def _fill(service: str, link: str) -> str:
    q = urllib.parse.quote(link, safe="")
    return service.replace("{url}", q) if "{url}" in service else service + q


def _json_media(data, is_media: Callable[[str], bool]) -> str | None:
    """JSON 里的视频地址：先找像视频文件的，再找叫 url / video / src 之类的字段。"""
    found: list[tuple[int, str]] = []

    def walk(x, key=""):
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, str(k).lower())
        elif isinstance(x, list):
            for v in x:
                walk(v, key)
        elif isinstance(x, str) and x.startswith(("http://", "https://")):
            rank = 0 if is_media(x) else 1 if key in ("url", "video", "video_url", "src", "play", "playurl", "mp4") else 9
            found.append((rank, x))

    walk(data)
    found = [f for f in found if f[0] < 9]
    return min(found, key=lambda f: f[0])[1] if found else None


def is_page(service: str) -> bool:
    """解析服务是一个要填链接、点按钮的网页（不是「地址后面接上链接」的接口）：没写 {url}，也不以 = 结尾。"""
    return "{url}" not in service and not service.rstrip().endswith("=")


def filled(service: str, link: str, wait: float = FILL_WAIT) -> str | None:
    """解析网页在后台网页里自动填表：把链接填进输入框、点「解析」，看点了以后出来的视频地址（sniff.js 报的、
    结果区的下载链接），挑最清楚的那个。这个平台没有后台网页、没找到输入框 → None；
    点了以后没出地址、网页上有人机验证 → HumanCheck（交给助手换浏览器打开）。"""
    from cyber_worker.automation.media import headless, hls, sniff
    from cyber_worker.automation.media.video_fetch import is_media_url
    if not sniff.available():
        return None
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as script:
        script.write(f"window.__cwFill = {json.dumps(link)};\n{FILL_SCRIPT.read_text(encoding='utf-8')}\n"
                     f"{sniff.SCRIPT.read_text(encoding='utf-8')}")
    found: list[str] = []
    went, last, check, lib, said = None, None, "", "", ""
    said_at: float | None = None
    try:
        with closing(headless.run(service, Path(script.name), wait)) as rows:
            for row in rows:
                if found and last is not None and time.monotonic() - last >= FILL_SETTLE:
                    break
                if not found and went is not None and time.monotonic() - went >= NO_RESULT:
                    break
                if not found and said_at is not None and time.monotonic() - said_at >= FILL_SETTLE:
                    break  # 网站说了原因，又没出地址：不用等满
                if row is None:
                    continue
                if row.get("fill_failed"):
                    return None
                check = check or str(row.get("check") or "")
                lib = lib or str(row.get("check_lib") or "")
                if went is not None and row.get("said"):
                    said, said_at = str(row["said"]), time.monotonic()  # 以最后一句为准
                if row.get("filled"):
                    went = time.monotonic()  # 点之前加载的（网页自己的背景视频、广告）不算
                elif went is not None and row.get("url") and row["url"] not in found and row["url"] != link:
                    found.append(str(row["url"]))
                    last = time.monotonic()
    finally:
        Path(script.name).unlink(missing_ok=True)
    files = [u for u in found if is_media_url(u) and not hls.is_hls(u)]
    order = (files + [u for u in found if hls.is_hls(u)] + [u for u in found if not is_media_url(u)])[:FILL_PROBES]
    if not order:
        if went is not None and check:  # 真看到了验证框 / 滑块
            raise HumanCheck(service)
        if went is not None and said:  # 网站自己说了为什么（次数用完、链接不对）：照实说，不换浏览器白跑一趟
            raise PageSaid(service, said)
        if went is not None and lib:  # 什么都没弹，网页带着验证脚本：多半是它不声不响挡了
            raise HumanCheck(service)
        return None
    with ThreadPoolExecutor(max_workers=len(order)) as pool:  # 好几个清晰度一起列出来：都读开头，挑最清楚的
        probes = list(pool.map(lambda u: probe(u, timeout=PROBE_FILLED), order))
    got = [(p, k, u) for k, (u, p) in enumerate(zip(order, probes, strict=True)) if p is not None]
    return max(got, key=lambda x: (x[0].short, x[0].pixels, x[0].bitrate, -x[1]))[2] if got else None


def ask(service: str, link: str, timeout: float = PARSE_TIMEOUT) -> tuple[str, str] | None:
    """问一个解析地址：(视频文件地址, 标题)；解不出来 → None。解析网页（要填链接点按钮）在后台自动填表。"""
    from cyber_worker.automation.media.video_fetch import PAGE_MAX, is_media_url, page_media, title_of
    if is_page(service):
        media = filled(service, link)
        return (media, "") if media else None
    req = urllib.request.Request(_fill(service, link), headers={"User-Agent": _ua()})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            final, ctype = r.geturl(), (r.headers.get_content_type() or "").lower()
            if ctype.startswith("video/") or "mpegurl" in ctype or is_media_url(final):
                return final, ""
            body = r.read(PAGE_MAX).decode(r.headers.get_content_charset() or "utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    try:
        media = _json_media(json.loads(body), is_media_url)
        title = ""
    except ValueError:
        media = next((u for u in page_media(body, final) if is_media_url(u)), None)
        title = title_of(body)
        if not media:  # 源码里读不出（地址被脚本加密、拼出来）：让播放页在后台网页里跑一遍，看播放器真正加载了哪个
            media = played(final)
    return (media, title) if media else None


def played(page: str, wait: float = PLAY_WAIT) -> str | None:
    """解析服务的播放页在后台网页里跑起来以后，播放器加载的视频地址（文件优先，再 m3u8）；这个平台没有后台网页就 None。"""
    from cyber_worker.automation.media import hls, sniff
    from cyber_worker.automation.media.video_fetch import is_media_url
    if not sniff.available():
        return None
    try:
        found, _title = sniff.collect(page, wait=wait, settle=PLAY_SETTLE)
    except (OSError, ValueError):
        return None
    urls = [f.url for f in sniff.usable(found) if is_media_url(f.url)]
    return next((u for u in urls if not hls.is_hls(u)), urls[0] if urls else None)


def probe(media: str, timeout: float = PARSE_TIMEOUT) -> Probe | None:
    """读视频开头一小段：短边、连接毫秒、总像素、码率；读不出画面 → None。"""
    from cyber_worker.automation.media import hls
    if hls.is_hls(media):
        return _probe_hls(media, timeout)
    req = urllib.request.Request(media, headers={"User-Agent": _ua(), "Range": f"bytes=0-{PROBE_BYTES - 1}"})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            first = r.read(1)
            ms = int((time.monotonic() - start) * 1000)
            head = first + r.read(PROBE_BYTES - 1)
            size = _total_size(r.headers)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    w, h, seconds = _picture(head) if head else (0, 0, 0.0)
    if not (w and h):
        w, h, seconds = _picture_remote(media, timeout)
    if not (w and h):
        return None
    bitrate = int(size * 8 / seconds) if size and seconds > 0 else 0
    return Probe(min(w, h), ms, w * h, bitrate)


def _probe_hls(media: str, timeout: float) -> Probe | None:
    """m3u8：主播放列表写着分辨率和码率就用它（挑下载时会挑的那一路）；没写就读第一个分片的画面。"""
    from cyber_worker.automation.media import hls

    def get(url: str, limit: int) -> bytes:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": _ua()}), timeout=timeout) as r:
            return r.read(limit)

    def load(url: str) -> hls.Playlist:
        return hls.parse(get(url, hls.PLAYLIST_MAX).decode("utf-8", "replace"), url)

    start = time.monotonic()
    try:
        top = hls.parse(get(media, hls.PLAYLIST_MAX).decode("utf-8", "replace"), media)
        ms = int((time.monotonic() - start) * 1000)
        v = hls.choose_variant(top, load)[0] if top.master else None
        if v is not None and v.width and v.height:
            return Probe(min(v.width, v.height), ms, v.width * v.height, v.bandwidth)
        pl = hls.parse(get(v.uri, hls.PLAYLIST_MAX).decode("utf-8", "replace"), v.uri) if v else top
        seg = next((s for s in pl.segments if not s.init and s.key is None), None)
        head = get(seg.uri, PROBE_BYTES) if seg else b""
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    w, h, _ = _picture(head) if head else (0, 0, 0.0)
    return Probe(min(w, h), ms, w * h, v.bandwidth if v else 0) if w and h else None


def _total_size(headers) -> int:
    """整个文件多大：Range 回的 Content-Range 「bytes 0-N/总数」，不支持 Range 时就是 Content-Length。"""
    m = re.search(r"/(\d+)\s*$", headers.get("Content-Range") or "")
    if m:
        return int(m.group(1))
    return int(headers.get("Content-Length") or 0) if not headers.get("Content-Range") else 0


def _dims(c) -> tuple[int, int, float]:
    v = next((s for s in c.streams if s.type == "video"), None)
    w, h = (v.codec_context.width, v.codec_context.height) if v else (0, 0)
    seconds = c.duration / 1e6 if c.duration else (float(v.duration * v.time_base) if v and v.duration else 0.0)
    return w, h, seconds


def _picture(head: bytes) -> tuple[int, int, float]:
    """开头这一段里的画面大小和时长（moov 在前面的 mp4、webm、flv 都能读）。"""
    import av
    with tempfile.NamedTemporaryFile(suffix=".bin") as f:
        f.write(head)
        f.flush()
        try:
            with av.open(f.name) as c:
                return _dims(c)
        except Exception:  # noqa: BLE001 —— 半截文件读不出来很正常
            return 0, 0, 0.0


def _picture_remote(media: str, timeout: float) -> tuple[int, int, float]:
    """moov 在文件末尾的 mp4：让 FFmpeg 自己按需跳着读。"""
    import av
    try:
        with av.open(media, options={"timeout": str(int(timeout * 1e6)), "user_agent": _ua()}) as c:
            return _dims(c)
    except Exception:  # noqa: BLE001
        return 0, 0, 0.0


def best(link: str, services: list[str], say=lambda **kw: None,
         checks: list[str] | None = None, said: list[str] | None = None) -> tuple[Candidate | None, dict[str, int]]:
    """所有解析地址一起解析，按 Candidate.rank 挑最清楚的（短边 → 总像素 → 码率 → 连接快）。返回 (选中的, 每个地址解出的短边)。
    被人机验证挡住的解析网页记进 checks，网站自己说了原因的记进 said。"""
    def one(service: str) -> Candidate | None:
        try:
            got = ask(service, link)
        except HumanCheck as e:
            if checks is not None:
                checks.append(e.page)
            return None
        except PageSaid as e:
            if said is not None:
                said.append(str(e))
            return None
        if not got:
            return None
        p = probe(got[0])
        return Candidate(service, got[0], p.short, p.ms, got[1], p.pixels, p.bitrate) if p else None

    if not services:
        return None, {}
    say(step="正在找视频")
    with ThreadPoolExecutor(max_workers=min(8, len(services))) as pool:
        found = [c for c in pool.map(one, services) if c]
    heights = {c.service: c.height for c in found}
    return (min(found, key=Candidate.rank) if found else None), heights
