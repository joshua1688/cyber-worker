"""视频下载（video fetch）：一个链接 → 本机上的一个视频文件。

  1. 链接本身就是视频文件（.mp4 / .webm / .mov …）：直接下，服务器支持就分段多连接同时下（segmented），
     断了接着下（HTTP Range + .part）；是 HLS 播放列表（.m3u8）：分片多连接同时下，再封装成 mp4（hls）；
  2. 普通网页：读网页源码里的 og:video、<video> / <source> 的 src、写在脚本里的视频文件地址，按 1 下；
     大站（PARSE_SITES）网页里不会有，不读网页，直接交给解析地址（见 4）；
  3. 有网页引擎时，在后台把网页打开、让视频静音播放，收集它加载的视频地址（sniff；嵌在子页面里的播放器也找得到）；
     找到一个直接下，找到好几个就停下来让用户挑（{"choose": …}，退出码 CHOOSE），挑好的再各开一个子进程下（--referer --title）；
     其他网站（第三方）只靠 2、3 网页抓取，还是没有就报「网页里没找到」；要登录（401 / 403）就报下不了；
  4. 只有大站才交给用户在 设置 › 解析服务 里填的解析地址（parse_service），挑最清楚、再挑最快的那个下；
     交出去的是跟着跳转以后的规范地址（bilibili.com → www.bilibili.com，b23.tv 短链 → 视频页）；
  5. 下完用 PyAV 打开检查：有画面、能解出第一帧，坏的不交出去。

只下公开视频：不绕过登录和权限；不读也不存 Cookie。

下好的视频旁边放同名的 .json（链接、标题、时长、分辨率、大小、时间）和 .jpg（封面：开头第一张有画面的帧），视频页按这两个列出来。

在子进程里跑（python -m cyber_worker.automation.media.video_fetch 链接 输出目录），PyAV 不进工作室进程。
stdout 每行 `@cw {JSON}`：{"step": 文字} 进度，{"progress": {"got", "total"}} 下了多少字节，
{"done": {path, title, url, seconds, height, width, audio, bytes, at}}，{"error": 文字, "blocked": true/false}。
"""
from __future__ import annotations

import datetime as dt
import html as html_lib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from cyber_worker.automation.media import episodes, hls, library, page_origin, page_title, segmented, sniff
from cyber_worker.automation.media.cover import has_content
from cyber_worker.engine.links import complete_links

EVENT = "@cw "
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
              "Version/18.0 Safari/605.1.15")
HEADERS = {"User-Agent": USER_AGENT}  # 下载时带的请求头；从网页里找到的视频再带上 Referer（有的网站不带就不给）
CHOOSE = 3            # 退出码：网页里有好几个视频，等用户挑
SNIFF_DIR = ".sniff"  # 挑视频用的缩略图放在视频目录下这个文件夹里
CHUNK = 1 << 20
TIMEOUT = 30
PAGE_MAX = 4 << 20         # 网页最多读这么多
ORIGIN_WAIT = 2.0          # 名字已经定好、只差原网站信息时，下完最多再等这么久
PROGRESS_EVERY = 1.0       # 进度最多每秒报一次
MEDIA_EXT = (".mp4", ".m4v", ".webm", ".mov", ".mkv", ".flv")
BLOCKED_TEXT = "这个视频要登录或有权限才能看，下不了"
FORBIDDEN_TEXT = "网站拒绝了这个地址（403）：可能是地址不完整或者过期了，也可能要登录才能看。先核对地址"  # 403 分不出是哪一种
REFUSED_CODES = (412,)     # 网站不让程序读网页源码：还可以在后台打开网页抓
NO_VIDEO_TEXT = "这个网页里没找到能下的视频"
NOT_FOUND_TEXT = "解析服务没找到这个视频：可能是解析服务暂时不行，过一会儿再试，或在 设置 › 解析服务 里换一个"
ADD_SERVICE_TEXT = "这个链接里没找到视频，可以在 设置 › 解析服务 里加解析地址再试"
FINDING_TEXT = "正在找视频"
DOWNLOADING_TEXT = "正在下载视频"  # 进度没出来前的小字：标题已经是「下载视频」，别重复
# 网页里拿不到视频地址的大站（加密、要脚本、反爬）：不读网页，直接交给解析地址。按域名后缀匹配
PARSE_SITES = ("bilibili.com", "b23.tv", "douyin.com", "iesdouyin.com", "kuaishou.com", "xiaohongshu.com", "xhslink.com",
               "ixigua.com", "weibo.com", "weibo.cn", "v.qq.com", "iqiyi.com", "youku.com", "youtube.com", "youtu.be",
               "tiktok.com", "instagram.com", "x.com", "twitter.com", "facebook.com", "fb.watch")
_TITLE = re.compile(r"""<meta[^>]+property=["']og:title["'][^>]+content=["']([^"']+)["']|<title[^>]*>([^<]+)</title>""", re.I)
THUMB_WIDTH = 640
POSTER_AT = (1.0, 2.0, 3.0, 5.0, 8.0)  # 第一帧看不出东西时往后找封面的几处（秒）
_PAGE_MEDIA = re.compile(
    r"""<meta[^>]+property=["']og:video(?::(?:secure_)?url)?["'][^>]+content=["']([^"']+)["']"""
    r"""|<(?:video|source)[^>]+src=["']([^"']+)["']"""
    r"""|["'](https?://[^"'\s<>]+?\.(?:mp4|webm|mov|m4v|m3u8)(?:\?[^"'\s<>]*)?)["']""", re.I)


def _say(**kw) -> None:
    print(EVENT + json.dumps(kw, ensure_ascii=False), flush=True)


class NeedChoice(Exception):
    """网页里有好几个视频：交给用户挑。"""

    def __init__(self, items: list, title: str, page: str):
        super().__init__("网页里有好几个视频")
        self.items, self.title, self.page = items, title, page


class Blocked(Exception):
    """网站要账号权限才给：下不了，原样报。"""


class Refused(ValueError):
    """网站不让程序读这个网页的源码（412 这类反爬拒绝）：视频本身是公开的，还可以在后台打开网页抓。"""


TRACKING = re.compile(r"^(?:utm_.*|spm.*|track.*|vd_source|share.*|from.*|si|feature|is_story_h5|buvid|mid|"
                       r"timestamp|unique_k)$", re.I)  # 分享、统计用的参数


def link_key(url: str) -> str:
    """同一个视频的链接认成一样：不管 http / https、www / m，去掉分享、统计用的参数（视频编号这类参数留着）。"""
    u = urllib.parse.urlparse(url.strip())
    host = re.sub(r"^(?:www|m)\.", "", (u.hostname or "").lower())
    query = sorted((k, v) for k, v in urllib.parse.parse_qsl(u.query) if not TRACKING.match(k))
    return f"{host}{u.path.rstrip('/')}?{urllib.parse.urlencode(query)}"


def downloaded(folder: Path, url: str) -> tuple[Path, dict] | None:
    """这个链接之前下过、文件还在：(视频文件, 它的 .json)；没有 → None。"""
    key = link_key(url)
    for meta_file in (f / library.INFO for f in library.folders(folder) if (f / library.INFO).is_file()):  # 剧集里的各集也算
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict) or not meta.get("url") or link_key(meta["url"]) != key:
            continue
        video = library.video_in(meta_file.parent)
        if video is not None:
            return video, meta
    return None


safe_name = library.safe_name


# 起名（同浏览器、下载工具的顺序）：服务器给的文件名（Content-Disposition）→ 网页标题 → 链接里有意义的名字
# → 网站名 + 下载时间。链接里这些不算名字：播放列表 / 播放器的通用文件名、日期、清晰度码率、随机编号
GENERIC_NAMES = library.GENERIC_NAMES
_NOT_A_NAME = re.compile(r"^(?:\d+|\d+[pk](?:[_-]\d+)?|\d+x\d+|\d+k_\d+|[0-9a-f]{12,}|v\d+)$", re.I)
_DISPOSITION = re.compile(r"filename\*\s*=\s*[^']*'[^']*'([^;]+)|filename\s*=\s*\"?([^\";]+)", re.I)


def _random_id(seg: str) -> bool:
    """像 nGhuzgHdBw27、BqNpKP3aUZfQ9L4N 这种随机编号：只有字母数字、又长、大小写或数字混着。"""
    if not re.fullmatch(r"[A-Za-z0-9]{8,}", seg):
        return False
    kinds = sum(bool(re.search(p, seg)) for p in (r"[a-z]", r"[A-Z]", r"\d"))
    return kinds >= 2


def url_name(url: str) -> str:
    """链接路径里有意义的名字（从后往前找）；找不到就空。"""
    for seg in reversed([urllib.parse.unquote(x) for x in urllib.parse.urlparse(url).path.split("/") if x]):
        stem = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", seg)
        if not stem or stem.lower() in GENERIC_NAMES or _NOT_A_NAME.match(stem) or _random_id(stem):
            continue
        return re.sub(r"[_+]+", " ", stem).strip()
    return ""


def site_name(url: str) -> str:
    """网站名：v14.wsyzym3u8.com → wsyzym3u8，www.example.com.cn → example。"""
    host = host_of(url)
    if re.fullmatch(r"[\d.]+|.*:.*", host):  # IP 地址：整个用
        return host
    labels = [x for x in host.split(".") if x]
    if len(labels) >= 3 and labels[-2] in ("com", "net", "org", "gov", "edu", "co", "ac") and len(labels[-1]) == 2:
        labels = labels[:-1]
    return labels[-2] if len(labels) >= 2 else (labels[0] if labels else "视频")


def fallback_name(url: str, now: dt.datetime | None = None) -> str:
    return f"{site_name(url)} {(now or dt.datetime.now()).strftime('%Y-%m-%d %H.%M')}"


def disposition_name(headers) -> str:
    """响应头 Content-Disposition 里服务器给的文件名（RFC 6266；filename* 优先），去掉扩展名。"""
    m = _DISPOSITION.search((headers.get("Content-Disposition") if headers else "") or "")
    if not m:
        return ""
    raw = urllib.parse.unquote(m[1]) if m[1] else m[2]
    stem = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", raw.strip().strip('"'))
    return "" if stem.lower() in GENERIC_NAMES or _NOT_A_NAME.match(stem) or _random_id(stem) else stem


def is_media_url(url: str) -> bool:
    """视频文件或 HLS 播放列表（.m3u8）的地址。"""
    return urllib.parse.urlparse(url).path.lower().endswith(MEDIA_EXT) or hls.is_hls(url)


def _file_first(urls: list[str]) -> str | None:
    """网页里同一个视频常同时给文件和 m3u8：先要文件（一个请求就完），没有再要 m3u8。"""
    media = [u for u in urls if is_media_url(u)]
    return next((u for u in media if not hls.is_hls(u)), media[0] if media else None)


def page_media(html: str, base: str) -> list[str]:
    """网页源码里的视频文件地址（og:video、<video>/<source> 的 src、写在脚本里的地址），按出现顺序、去重。
    播放页常把地址 base64 编码后写在脚本里（var url = "aHR0cHM6…"）：解得开、解出来是视频地址的也算。"""
    out: list[str] = []
    text = html.replace("\\/", "/")  # 脚本里的 JSON 常把 / 写成 \/
    for m in _PAGE_MEDIA.finditer(text + "".join(f'\n"{u}"' for u in _decoded(text))):  # 解开的地址按写在引号里的认
        raw = next(g for g in m.groups() if g)
        url = urllib.parse.urljoin(base, raw.replace("&amp;", "&"))
        if url.startswith(("http://", "https://")) and url not in out:
            out.append(url)
    return out


_B64 = re.compile(r"[\"'](aHR0c[A-Za-z0-9+/_-]{20,}={0,2})[\"']")  # 引号里、以「http」编码开头的 base64


def _decoded(text: str) -> list[str]:
    """网页里 base64 编码的地址解开（只解以 http 开头的，解不开、不是字的跳过）。"""
    import base64
    out = []
    for m in _B64.finditer(text):
        raw = m.group(1).replace("-", "+").replace("_", "/")
        try:
            out.append(base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
    return out


def title_of(html: str) -> str:
    """网页的标题（og:title 优先），没有就空。"""
    m = _TITLE.search(html)
    return html_lib.unescape(next(g for g in m.groups() if g)).strip() if m else ""


def _http_error(e: urllib.error.HTTPError, url: str) -> Exception:
    """HTTP 错误换成用户看得懂的说法。"""
    if e.code in (401, 403, *REFUSED_CODES):
        said = {401: BLOCKED_TEXT, 403: FORBIDDEN_TEXT}.get(e.code)
        err = Blocked(said) if said else Refused(f"这个网站不让程序直接读网页（{e.code}）")
        err.url = e.url or url  # 跟着跳转以后的最终地址（规范地址）
        return err
    if e.code in (404, 410):
        return ValueError("这个链接打不开：网站上没有这个视频了")
    return ValueError(f"网站出错了（{e.code}），过一会儿再试")


def _open(req: urllib.request.Request):
    try:
        return urllib.request.urlopen(req, timeout=TIMEOUT)
    except urllib.error.HTTPError as e:
        raise _http_error(e, req.full_url) from e
    except urllib.error.URLError as e:
        raise ValueError("连不上这个网站：检查一下链接和网络") from e


def _playlist_without_ext(url: str) -> bool:
    """地址没有视频扩展名时看一眼开头：播放列表（抓包记录里按类型认出来的）要按 HLS 下。"""
    if urllib.parse.urlparse(url).path.lower().endswith(MEDIA_EXT):
        return False
    try:
        req = urllib.request.Request(url, headers={**HEADERS, "Range": "bytes=0-63"})
        with _open(req) as r:
            return hls.is_hls(url, r.headers.get("Content-Type", "")) or r.read(64).lstrip().startswith(b"#EXTM3U")
    except Exception:  # noqa: BLE001 - 看不了就当普通文件下
        return False


def download_direct(url: str, path: Path, progress=None, on_note=None) -> Path:
    """直链下载：服务器支持按范围下就分段多连接同时下（segmented），不支持就单连接；断了都能接着下（.part）。
    HLS 播放列表：分片多连接同时下，封装成 mp4（地址没有 .m3u8 的按服务器说的类型、内容开头认）。"""
    if hls.is_hls(url) or _playlist_without_ext(url):
        try:
            stream = hls.Hls(dict(HEADERS), _open, progress)
            stream.download(url, path)
            if on_note and stream.note:
                on_note(stream.note)
            return path
        except OSError as e:
            raise ValueError("下载断了：检查一下网络，再下一次会接着下") from e
    part = path.with_name(path.name + ".part")
    headers = dict(HEADERS)
    try:
        if segmented.download(url, part, headers, _open, progress, timeout=TIMEOUT):
            part.replace(path)
            return path
    except segmented.Unsupported:
        part.unlink(missing_ok=True)  # 分段的半截文件单连接接不上：从头来
        segmented.forget(part)
    except urllib.error.HTTPError as e:
        raise _http_error(e, url) from e
    except urllib.error.URLError as e:
        raise ValueError("连不上这个网站：检查一下链接和网络") from e
    except OSError as e:  # 超时、断网、服务器一直嫌忙：下好的块留着，再下一次接着下
        raise ValueError("下载断了：检查一下网络，再下一次会接着下") from e
    return _download_single(url, path, progress)


def _download_single(url: str, path: Path, progress=None) -> Path:
    """单连接下载，断了接着下（.part + Range）。"""
    part = path.with_name(path.name + ".part")
    if segmented.started(part):  # 分段下了一半又不支持了：这个半截文件中间有空洞，不能接着下
        part.unlink(missing_ok=True)
        segmented.forget(part)
    got = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={**HEADERS, **({"Range": f"bytes={got}-"} if got else {})})
    with _open(req) as r:
        if got and r.status != 206:  # 服务器不支持接着下：从头来
            got = 0
        total = got + int(r.headers.get("Content-Length") or 0)
        with open(part, "ab" if got else "wb") as f:
            while chunk := r.read1(CHUNK):  # 到多少读多少：进度跟着走，不用凑满一块
                f.write(chunk)
                got += len(chunk)
                if progress:
                    progress(got, total)
    part.replace(path)
    return path


def verify(path: Path) -> dict:
    """打开检查：有画面、能解出第一帧、有时长。坏的抛 ValueError。"""
    import av
    with av.open(str(path)) as c:
        v = next((s for s in c.streams if s.type == "video"), None)
        if v is None:
            raise ValueError("下下来的文件里没有画面")
        frame = next(c.decode(v), None)
        if frame is None:
            raise ValueError("下下来的视频解不出画面，文件坏了")
        seconds = c.duration / 1e6 if c.duration else float(v.duration * v.time_base) if v.duration else 0.0
        size = {"seconds": round(seconds, 1), "height": frame.height, "width": frame.width,
                "audio": any(s.type == "audio" for s in c.streams)}
        image = _poster(c, v, seconds, frame.to_image())
        image.thumbnail((THUMB_WIDTH, THUMB_WIDTH))
        image.convert("RGB").save(library.cover_of(path), quality=82)
        return size


def _poster(c, v, seconds: float, first):
    """封面：第一帧有画面就用它，否则往后跳几处（片头黑屏、淡入），取第一张有画面的；都没有就用第一帧。"""
    if has_content(first):
        return first
    for t in sorted({t for t in (*POSTER_AT, seconds * 0.05, seconds * 0.1) if 0 < t < seconds}):
        try:
            c.seek(int(t * 1_000_000))
            frame = next(c.decode(v), None)
        except Exception:  # noqa: BLE001 —— 跳不过去就用第一帧
            break
        if frame is not None and has_content(image := frame.to_image()):
            return image
    return first


def host_of(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower()


def on_site(host: str, sites) -> bool:
    """host 是不是这些网站（域名本身或它的子域名）。"""
    return any(host == s or host.endswith("." + s) for s in sites)


def final_url(url: str) -> str:
    """跟着跳转以后的最终地址（只发 HEAD，不读网页）；连不上就原样返回。"""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.geturl() or url
    except urllib.error.HTTPError as e:
        return e.url or url
    except (urllib.error.URLError, OSError, ValueError):
        return url


class Fetcher:
    def __init__(self, out_dir: Path, say=_say, services: Path | None = None):
        self.out_dir, self.say = out_dir, say
        self.services = services  # 解析地址列表（parse_services.json）；None = 没有
        self._said = 0.0
        self.title = ""  # 网页上的标题：下下来的文件用它起名
        self.link = ""
        self.origin: dict = {}  # 视频在原网站上的作者、发布时间、播放量……（page_origin），写进 info.json
        self.notes: list[str] = []  # 下载时要告诉用户的话（清晰度怎么挑的），写进 info.json
        self.page_media: list[str] = []  # 网页源码里读到的视频地址
        self.listed: dict[int, str] = {}  # 网页上列着的各集 {第几集: 地址}
        self.source = ""  # 按集数挑出来的那一集自己的地址（记进 info.json，网页地址分不出是哪集）
        self.episode = 0  # 要第几集：网页上列着很多集时按它挑；0 = 没说
        self.captured: sniff.CaptureLookup | None = None  # 抓包记录里查后台网页请求过的视频（没开抓包是 None）

    def progress(self, got: int, total: int) -> None:
        now = time.monotonic()
        if now - self._said < PROGRESS_EVERY:
            return
        self._said = now
        self._began = getattr(self, "_began", None) or (now, got)  # 从这一次开始算速度（接着下的不算进来）
        t0, g0 = self._began
        speed = (got - g0) / (now - t0) if now > t0 else 0
        eta = round((total - got) / speed) if total and speed > 0 else None
        self.say(progress={"got": got, "total": total, "eta": eta})
        done = library.size_text(got)
        self.say(step=f"下载视频 {got * 100 // total}%（{done}）" if total else f"下载视频（{done}）")

    def _served_name(self, url: str) -> str:
        """服务器在 Content-Disposition 里给的文件名（只问响应头，不下内容）。"""
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return disposition_name(r.headers)
        except (urllib.error.URLError, OSError, ValueError):
            return ""

    def fetch(self, url: str) -> Path:
        self.link = url  # 用户给的链接（起名找不到时用它的网站名）
        self.out_dir.mkdir(parents=True, exist_ok=True)
        lookup, given = None, bool(self.title)  # 名字已经定好的：网页标题不盖掉它
        if not is_media_url(url):
            self.say(step=FINDING_TEXT)
            if not on_site(host_of(url), PARSE_SITES):  # 分享出来的短链接（各家常换域名）：跳过去落在大站上就按大站办
                landed = final_url(url)
                if on_site(host_of(landed), PARSE_SITES):
                    url = landed
            if on_site(host_of(url), PARSE_SITES):  # 大站网页里不会有：不读，直接交给解析地址
                url = final_url(url)
                lookup = page_title.Lookup(url)  # 网页引擎在后台读标题和原网站信息，和下载同时跑
                url = self._parsed(url)
            else:
                # 第三方网站只抓网页：视频没了、网站出错、连不上、要登录，直接报
                try:
                    found, url = self._from_page(url)
                    if self.listed:
                        found = self._episode(url)
                except Refused as e:  # 不让读源码：还可以在后台打开网页抓
                    found, url = None, e.url
                if self.listed:  # 已经按集数挑好了
                    pass
                elif sniff.available():  # 网页打开、视频播起来再看：嵌在子页面里的播放器源码里看不到
                    found = self._sniffed(url) or found
                elif len(self.page_media) > 1:  # 没有网页引擎：源码里读到好几个就看清楚再说（广告短片去掉，剩几个让用户挑）
                    found = self._sniffed(url, self.page_media) or found
                if not found:
                    raise ValueError(NO_VIDEO_TEXT)
                if not self.title:
                    lookup = page_title.Lookup(url)
                url = found
        self.say(step=DOWNLOADING_TEXT)
        path = urllib.parse.urlparse(url).path
        named = self.title or (self._served_name(url) if not hls.is_hls(url) else "") or url_name(url) or url_name(self.link)
        stem = safe_name(named or fallback_name(self.link or url))
        ext = Path(path).suffix.lower() if path.lower().endswith(MEDIA_EXT) else ".mp4"  # m3u8 封装成 mp4
        folder = library.folder_for(self.out_dir, stem)  # 每个视频一个文件夹，文件夹名就是视频名
        folder.mkdir(parents=True, exist_ok=True)
        # 文件跟文件夹同名（同名的文件夹有 -2）：一个名字只认一个视频
        got = download_direct(url, folder / f"{folder.name}{ext}", self.progress, self.notes.append)
        title = lookup.result(ORIGIN_WAIT if given else page_title.WAIT) if lookup else ""
        self.origin = self.origin or (lookup.origin if lookup else {})
        if given:
            title = ""
        if title and safe_name(title) != stem:  # 下完再用网页标题起名（解析服务给的名字常是 player 之类）：文件夹和视频一起改
            named = library.folder_for(self.out_dir, safe_name(title))
            folder.rename(named)
            got = (named / got.name).replace(named / f"{named.name}{got.suffix}")
        return got

    def _episode(self, page: str) -> str:
        """网页上列着一部剧的很多集：要的那一集的视频地址。没说要哪集、没有这一集就直说，不拿第一个顶替。"""
        have = episodes.span(self.listed)
        if not self.episode:
            raise ValueError(f"这个网页是一整部剧，列了{have}，没说要下哪一集")
        url = self.listed.get(self.episode)
        if url is None:
            raise ValueError(f"这个网页上没有第 {self.episode} 集，只有{have}")
        HEADERS["Referer"] = page
        if not is_media_url(url):  # 那一集的播放页：里面的视频才是
            title, found = self.title, self._from_page(url)[0]
            self.title = title
            found = (self._sniffed(url) if sniff.available() else None) or found
            if not found:
                raise ValueError(NO_VIDEO_TEXT)
            url = found
        self.source = url
        return url

    def _sniffed(self, url: str, urls: list[str] | None = None) -> str | None:
        """网页源码里读不到：在后台把网页打开、让视频播起来，看它加载了哪些视频。一个就下它，好几个就交给用户挑。
        urls：网页源码里已经读到的好几个地址（不用再打开网页，直接看清楚、去掉短片再说）。"""
        if urls:
            found = sniff.candidates([sniff.Found(u, url, "page") for u in urls], self.out_dir / SNIFF_DIR, self.say)
        else:
            self.say(step="正在打开网页找视频")
            found, title = sniff.find(url, self.out_dir / SNIFF_DIR, say=self.say, captured=self.captured)
            self.title = self.title or page_title.clean(title, url)
        if len(found) > 1:
            raise NeedChoice(found, self.title, url)
        if found:
            HEADERS["Referer"] = found[0].referer
            return found[0].url
        return None

    def _parsed(self, url: str) -> str:
        """网页里没有：所有解析地址一起解析，挑最清楚的（一样清楚挑最快的）。"""
        from cyber_worker.automation.media import parse_service
        services = [r["url"] for r in parse_service.load(self.services)] if self.services else []
        if not services:
            raise ValueError(ADD_SERVICE_TEXT)
        checks: list[str] = []
        said: list[str] = []
        pick, heights = parse_service.best(url, services, self.say, checks, said)
        parse_service.remember(self.services, heights)
        if pick is None and said and not checks:  # 解析网站自己说了为什么没解出来（次数用完、链接不对）
            raise ValueError("；".join(said))
        if pick is None and checks:  # 只有被人机验证挡住的：说清楚是哪个解析网页，助手换浏览器打开
            raise ValueError(f"{parse_service.HUMAN_CHECK}：{checks[0]}")
        if pick is None:
            raise ValueError(NOT_FOUND_TEXT)
        self.title = self.title or pick.title
        return pick.media

    def _from_page(self, url: str) -> tuple[str | None, str]:
        """(网页里的视频地址或 None, 跟着跳转以后的最终地址)：解析服务常只认规范地址（bilibili.com → www.bilibili.com）。"""
        with _open(urllib.request.Request(url, headers={"User-Agent": USER_AGENT})) as r:
            final = r.geturl() or url
            html = r.read(PAGE_MAX).decode(r.headers.get_content_charset() or "utf-8", "replace")
        self.title = self.title or page_title.clean(title_of(html), final)  # 定好的名字（「剧名 第01集」）不被网页标题盖掉
        self.origin = page_origin.of_html(html) or self.origin
        self.listed = self._listed(html, final)
        self.page_media = [u for u in page_media(html, final) if is_media_url(u)]
        return _file_first(self.page_media), final


    def _listed(self, html: str, page: str) -> dict[int, str]:
        """网页列着的各集。只有一集、或者打开的就是某一集自己的播放页，不算（照普通网页找视频）。"""
        found = episodes.episodes_of(html, page)
        here = link_key(page)
        if len(found) < 2 or any(link_key(u) == here for u in found.values()):
            return {}
        if not self.episode and not all(is_media_url(u) for u in found.values()):
            return {}  # 没说要哪集、列的又只是别的网页：多半是播放页旁边的选集栏
        return found


def _capture_lookup(user_data: Path) -> sniff.CaptureLookup | None:
    """抓包记录（工作室开着抓包时后台网页的请求都在里面）：查一段时间里的视频请求。没有记录就不查。"""
    db = user_data / "netcap"
    if not (db / "netcap.db").exists():
        return None

    def lookup(since: float, until: float) -> list[tuple[str, str, str]]:
        from cyber_worker.automation.netcap.query import Query
        from cyber_worker.infra.sqlite.netcap_store import SqliteExchangeStore
        store = SqliteExchangeStore(db)
        try:
            rows = store.rows(Query(kinds={"media"}, since=since, until=until, limit=500))
        finally:
            store.close()
        return [(r.url, r.page_url, r.mime) for r in reversed(rows) if r.status < 400 and r.method == "GET"]
    return lookup


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("用法：python -m cyber_worker.automation.media.video_fetch 链接 输出目录", file=sys.stderr)
        return 2
    url, out_dir = complete_links(argv[0].strip()), Path(argv[1]).expanduser()
    opts = dict(zip(argv[2::2], argv[3::2]))  # 挑好的视频：--referer 原网页、--title 网页标题
    if opts.get("--referer"):
        HEADERS["Referer"] = opts["--referer"]
    if not url.startswith(("http://", "https://")):
        _say(error="这不是网页链接（要 http:// 或 https:// 开头）", blocked=False)
        return 1
    path = None
    try:
        services = os.environ.get("CW_PARSE_FILE")  # parse_service.ENV
        fetcher = Fetcher(out_dir, services=Path(services) if services else None)
        fetcher.title = opts.get("--title", "")
        fetcher.episode = int(opts.get("--episode") or 0)
        fetcher.captured = _capture_lookup(Path(services).parent) if services else None
        path = fetcher.fetch(url)
        meta = verify(path)
    except NeedChoice as e:
        _say(choose={"title": e.title, "page": e.page, "items": [c.public() for c in e.items]})
        return CHOOSE
    except Blocked as e:
        _say(error=str(e), blocked=True)
        return 1
    except Exception as e:  # noqa: BLE001 —— 子进程：任何错都要说出来
        if path is not None:  # 下下来却是坏的：不留
            for f in (path, library.cover_of(path)):
                f.unlink(missing_ok=True)
        _say(error=str(e)[:300] if isinstance(e, ValueError) else f"下载没成功：{e}"[:300], blocked=False)
        return 1
    done = {"path": str(path), "title": path.stem, "url": fetcher.source or url, "bytes": path.stat().st_size,
            "at": dt.datetime.now().isoformat(timespec="seconds"), **meta,
            **({"origin": fetcher.origin} if fetcher.origin else {}),
            **({"note": "；".join(fetcher.notes)} if fetcher.notes else {})}
    library.info_of(path).write_text(json.dumps({k: v for k, v in done.items() if k != "path"}, ensure_ascii=False))
    _say(done=done)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
