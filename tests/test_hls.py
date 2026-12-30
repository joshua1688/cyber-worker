import functools
import io
import threading
import time
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import av
import numpy as np
import pytest

from cyber_worker.automation.media import adaptive, hls, sniff


def _make_hls(folder):
    """3 秒、带声音的 HLS（每秒一个关键帧，分成几个 .ts 分片）。"""
    with av.open(str(folder / "v.m3u8"), "w", format="hls",
                 options={"hls_time": "1", "hls_list_size": "0", "hls_playlist_type": "vod"}) as c:
        s = c.add_stream("libx264" if "libx264" in av.codecs_available else "mpeg4", rate=10)
        s.width, s.height, s.pix_fmt = 64, 48, "yuv420p"
        s.codec_context.gop_size = 10
        a = c.add_stream("aac", rate=48000)
        for i in range(30):
            f = av.VideoFrame.from_ndarray(np.full((48, 64, 3), i * 8, np.uint8), format="rgb24")
            f.pts = i
            for p in s.encode(f):
                c.mux(p)
        for i in range(3 * 48000 // 1024):
            af = av.AudioFrame.from_ndarray(np.zeros((1, 1024), np.float32), format="fltp", layout="mono")
            af.sample_rate, af.pts = 48000, i * 1024
            for p in a.encode(af):
                c.mux(p)
        for st in (s, a):
            for p in st.encode():
                c.mux(p)
    (folder / "master.m3u8").write_text("#EXTM3U\n"
                                        "#EXT-X-STREAM-INF:BANDWIDTH=100000,RESOLUTION=32x24\nlow.m3u8\n"
                                        "#EXT-X-STREAM-INF:BANDWIDTH=300000,RESOLUTION=64x48\nv.m3u8\n")


def _encrypt(folder):
    """同样的分片用 AES-128 加密一份（没给 IV：按分片序号）。"""
    from Crypto.Cipher import AES
    key = bytes(range(16))
    (folder / "k.key").write_bytes(key)
    lines, seq = [], 0
    for line in (folder / "v.m3u8").read_text().splitlines():
        if line.endswith(".ts"):
            data = (folder / line).read_bytes()
            pad = 16 - len(data) % 16
            cipher = AES.new(key, AES.MODE_CBC, seq.to_bytes(16, "big"))
            (folder / f"e{line}").write_bytes(cipher.encrypt(data + bytes([pad]) * pad))
            line, seq = f"e{line}", seq + 1
        elif line.startswith("#EXT-X-MEDIA-SEQUENCE"):
            line += '\n#EXT-X-KEY:METHOD=AES-128,URI="k.key"'
        lines.append(line)
    (folder / "enc.m3u8").write_text("\n".join(lines) + "\n")


def _twice(folder):
    """同一段视频接两遍，中间 #EXT-X-DISCONTINUITY：第二遍的时间戳又从头算（拼进来的广告就是这样）。"""
    lines = (folder / "v.m3u8").read_text().splitlines()
    body = [x for x in lines if x.startswith("#EXTINF") or x.endswith(".ts")]
    head = [x for x in lines if x.startswith(("#EXTM3U", "#EXT-X-VERSION", "#EXT-X-TARGETDURATION", "#EXT-X-MEDIA-SEQUENCE"))]
    (folder / "twice.m3u8").write_text("\n".join([*head, *body, "#EXT-X-DISCONTINUITY", *body, "#EXT-X-ENDLIST"]) + "\n")


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    folder = tmp_path_factory.mktemp("hls")
    _make_hls(folder)
    _encrypt(folder)
    _twice(folder)
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(folder))
    handler.log_message = lambda *a: None
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def _opener(req):
    return urllib.request.urlopen(req, timeout=10)


def _check(path):
    with av.open(str(path)) as c:
        kinds = sorted(s.type for s in c.streams)
        assert kinds == ["audio", "video"]
        assert 2.5 <= c.duration / 1e6 <= 3.6
        assert next(c.decode(video=0)).width == 64


@pytest.mark.parametrize("name", ["master.m3u8", "enc.m3u8"])
def test_downloads_best_variant_or_encrypted_playlist_into_mp4(served, tmp_path, name):
    seen = []
    out = hls.Hls({}, _opener, lambda got, total: seen.append((got, total))).download(f"{served}/{name}", tmp_path / "v.mp4")
    _check(out)
    assert seen and seen[-1][0] == seen[-1][1] > 0
    assert not (tmp_path / "v.mp4.hls").exists()                 # 分片用完就删


def test_parse_reads_map_byterange_key_and_audio_rendition():
    master = hls.parse('#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",DEFAULT=YES,URI="audio/a.m3u8"\n'
                       '#EXT-X-STREAM-INF:BANDWIDTH=5,RESOLUTION=1920x1080,AUDIO="a"\nhd/v.m3u8\n'
                       '#EXT-X-STREAM-INF:BANDWIDTH=9,RESOLUTION=1280x720,AUDIO="a"\nsd/v.m3u8\n', "https://x.com/p/m.m3u8")
    v = hls.best_variant(master)
    assert v.uri == "https://x.com/p/hd/v.m3u8" and master.audio[v.audio] == "https://x.com/p/audio/a.m3u8"
    media = hls.parse('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:7\n#EXT-X-KEY:METHOD=AES-128,URI="k",IV=0x01\n'
                      '#EXT-X-MAP:URI="init.mp4"\n#EXTINF:2,\n#EXT-X-BYTERANGE:100@0\nall.m4s\n'
                      '#EXTINF:2,\n#EXT-X-BYTERANGE:50\nall.m4s\n#EXT-X-ENDLIST\n', "https://x.com/v/p.m3u8")
    init, a, b = media.segments
    assert init.init and (a.seq, a.byterange, b.byterange) == (7, (0, 100), (100, 50))
    assert a.key.iv == (1).to_bytes(16, "big") and media.ended and media.seconds == 4


def test_live_playlist_is_refused(served, tmp_path):
    live = tmp_path / "live.m3u8"
    live.write_text("#EXTM3U\n#EXTINF:1,\na.ts\n")
    with pytest.raises(ValueError, match="直播流"):
        hls.Hls({}, lambda req: io.BytesIO(live.read_bytes()), None).media_playlists("https://x.com/live.m3u8")


def test_fetch_takes_an_m3u8_link_and_saves_an_mp4(served, tmp_path):
    from cyber_worker.automation.media.video_fetch import Fetcher, verify
    path = Fetcher(tmp_path, say=lambda **kw: None).fetch(f"{served}/master.m3u8")
    assert path.suffix == ".mp4" and path.parent.name.startswith("127.0.0.1 20")   # master 是通用名：网站名 + 下载时间
    assert verify(path)["height"] == 48


def test_discontinuities_are_joined_end_to_end(served, tmp_path):
    out = hls.Hls({}, _opener, None).download(f"{served}/twice.m3u8", tmp_path / "v.mp4")
    with av.open(str(out)) as c:
        v, a = c.streams.video[0], c.streams.audio[0]
        assert 5.5 <= float(v.duration * v.time_base) <= 6.6          # 两遍接起来，不是倒回去
        assert abs(float(v.duration * v.time_base) - float(a.duration * a.time_base)) < 0.3   # 画面和声音一起挪


def test_concurrency_steps_through_tiers_while_it_helps_and_backs_off_when_busy():
    from cyber_worker.automation.media.adaptive import Limiter
    now = [0.0]
    lim = Limiter(clock=lambda: now[0])
    got = [0]

    def window(rate_per_conn, cap):                 # 每条线程这么快，总速度最多 cap
        now[0] += 2.0
        got[0] += int(min(cap, lim.limit * rate_per_conn) * 2.0)
        lim.tick(got[0])

    assert lim.limit == 8
    lim.tick(0)
    for _ in range(6):
        window(1e6, 12e6)                            # 总共 12 MB/s、每条 1 MB/s：升到 16 有用，升到 32 没用
    assert lim.limit == 16
    for _ in range(3):
        window(1e6, 12e6)
    assert lim.limit == 16                           # 到顶了就停住
    lim.busy()
    assert lim.limit == 8                            # 服务器嫌忙：降一档
    lim.busy()
    assert lim.limit == 4                            # 最低档以下减半


def test_concurrency_reaches_top_tier_when_bandwidth_allows():
    from cyber_worker.automation.media.adaptive import Limiter
    now = [0.0]
    lim = Limiter(clock=lambda: now[0])
    got = [0]
    lim.tick(0)
    for _ in range(6):
        now[0] += 2.0
        got[0] += int(lim.limit * 3e6 * 2.0)         # 每条 3 MB/s，带宽不封顶
        lim.tick(got[0])
    assert lim.limit == 32
    assert Limiter(top=2).limit == 2                 # 上限比最低档还小：就用上限


def test_concurrency_waits_for_data_before_measuring():
    from cyber_worker.automation.media.adaptive import Limiter
    now = [0.0]
    lim = Limiter(clock=lambda: now[0])
    for _ in range(4):                               # 还在建连接：一个字节都没到
        now[0] += 2.0
        lim.tick(0)
    assert lim.limit == 8


def _lasting(*seconds):
    """load：按名字里的序号给一路那么长的播放列表。"""
    def load(url):
        n = float(seconds[int(url.rsplit("/", 1)[-1].split(".")[0])])
        if not n:
            raise OSError("404")
        return hls.Playlist(segments=[hls.Segment("a.ts", 0, n)], ended=True)
    return load


@pytest.mark.parametrize(("seconds", "picked", "noted"), [
    ((1225, 1225, 1225, 6740, 6740), 2, True),   # 高清那几路是另一部片子
    ((1225, 1226, 1225, 1224, 1235), 4, False),  # 差几秒是正常的
    ((6740, 1225, 1225, 1225, 1225), 4, False),  # 不清楚的那路才是别的：照样用最清楚的
    ((1225, 1225, 1225, 1225, 0), 3, False),     # 最清楚的那路读不到：用读得到的里面最清楚的
])
def test_variants_holding_another_video_are_not_picked(seconds, picked, noted):
    top = hls.Playlist(variants=[hls.Variant(f"https://x.com/{i}.m3u8", height=h, width=h * 2)
                                 for i, h in enumerate((240, 360, 720, 1080, 2160))])
    v, note = hls.choose_variant(top, _lasting(*seconds))
    assert (v.uri, bool(note)) == (f"https://x.com/{picked}.m3u8", noted)


def test_segments_of_another_variant_are_not_resumed(served, tmp_path):
    work = tmp_path / "v.mp4.hls"
    work.mkdir()
    (work / "0-000000.seg").write_bytes(b"another movie")
    _check(hls.Hls({}, _opener).download(f"{served}/v.m3u8", tmp_path / "v.mp4"))


def test_waits_as_long_as_the_server_asks(served, tmp_path, monkeypatch):
    """服务器限速（429 + Retry-After）：所有线程停到它说的时间，再接着下完，不算失败。"""
    real, start, refused = adaptive.KeepAlive.open, time.monotonic(), []

    def limited(self, url, headers):
        if time.monotonic() - start < 1.5:
            refused.append(url)
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {"Retry-After": "2"}, None)
        return real(self, url, headers)

    monkeypatch.setattr(adaptive.KeepAlive, "open", limited)
    _check(hls.Hls({}, _opener).download(f"{served}/v.m3u8", tmp_path / "v.mp4"))
    assert time.monotonic() - start >= 2 and len(refused) <= adaptive.TIERS[0]


@pytest.mark.parametrize("name", ["master.m3u8", "enc.m3u8"])
def test_a_playlist_is_described_from_one_segment(served, tmp_path, name):
    """时长、清晰度读播放列表，只取一片截图（加密的也行）。"""
    got = sniff.describe(sniff.Found(f"{served}/{name}", served, "net"), tmp_path)
    assert (got.width, got.height, got.hls) == (64, 48, True) and 2.5 <= got.seconds <= 3.6
    assert (tmp_path / got.thumb).is_file()


def test_playlist_requests_wait_when_limited(served):
    """读播放列表被限速：等服务器说的时间再要一次。"""
    tries = []

    def opener(req):
        tries.append(time.monotonic())
        if len(tries) == 1:
            raise ValueError("太忙") from urllib.error.HTTPError(req.full_url, 429, "busy", {"Retry-After": "1"}, None)
        return _opener(req)

    assert hls.Hls({}, opener).playlist(f"{served}/v.m3u8").ended
    assert tries[1] - tries[0] >= 1
