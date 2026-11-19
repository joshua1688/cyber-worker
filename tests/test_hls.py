import functools
import io
import threading
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import av
import numpy as np
import pytest

from cyber_worker.flow.media import hls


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
    from cyber_worker.flow.media.video_fetch import Fetcher, verify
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
    from cyber_worker.flow.media.adaptive import Limiter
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
    from cyber_worker.flow.media.adaptive import Limiter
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
    from cyber_worker.flow.media.adaptive import Limiter
    now = [0.0]
    lim = Limiter(clock=lambda: now[0])
    for _ in range(4):                               # 还在建连接：一个字节都没到
        now[0] += 2.0
        lim.tick(0)
    assert lim.limit == 8
