import http.server
import json
import threading
from functools import partial

import numpy as np
import pytest

from cyber_worker.automation.media import video_fetch as vf

av = pytest.importorskip("av")









def test_page_media_finds_video_addresses():
    html = """<meta property="og:video" content="/v/a.mp4"><video src="https://cdn.example.com/b.webm"></video>
              <script>var u = "https:\\/\\/cdn.example.com\\/b.webm";</script><video src="blob:xyz"></video>"""
    assert vf.page_media(html, "https://example.com/page") == [
        "https://example.com/v/a.mp4", "https://cdn.example.com/b.webm"]


def _write(path, video=True, audio=True, seconds=1, size=(64, 48)):
    w, h = size
    with av.open(str(path), "w") as o:
        vs = o.add_stream("mpeg4", rate=10) if video else None
        if vs:
            vs.width, vs.height, vs.pix_fmt = w, h, "yuv420p"
        as_ = o.add_stream("aac", rate=48000) if audio else None
        if vs:
            for i in range(10 * seconds):
                f = av.VideoFrame.from_ndarray(np.full((h, w, 3), i * 20, np.uint8), format="rgb24")
                o.mux(vs.encode(f))
            o.mux(vs.encode(None))
        if as_:
            for i in range(48 * seconds):
                f = av.AudioFrame.from_ndarray(np.zeros((1, 1024), np.float32), format="fltp", layout="mono")
                f.sample_rate, f.pts = 48000, i * 1024
                o.mux(as_.encode(f))
            o.mux(as_.encode(None))
    return path




def test_verify_rejects_a_file_without_picture(tmp_path):
    with pytest.raises(ValueError, match="没有画面"):
        vf.verify(_write(tmp_path / "a.m4a", video=False))


class _Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/members"):  # 要登录才给的页面
            self.send_error(403)
            return
        base = f"http://{self.headers['Host']}"
        if self.path.startswith("/svc_hd"):  # 解析地址：回 JSON，里面是清楚的那个
            body = json.dumps({"code": 0, "data": {"title": "高清", "url": f"{base}/hd.mp4"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/svc_sd"):  # 解析地址：直接跳到不那么清楚的视频
            self.send_response(302)
            self.send_header("Location", f"{base}/clip.mp4")
            self.end_headers()
            return
        if self.path.startswith("/broken"):  # 原网站出错
            self.send_error(500)
            return
        if self.path.startswith("/short/"):  # 网站把短地址跳到规范地址
            self.send_response(301)
            self.send_header("Location", f"{base}/robots/{self.path[len('/short/'):]}")
            self.end_headers()
            return
        if self.path.startswith("/robots"):  # 不让程序读网页（反爬）
            self.send_error(412)
            return
        if self.path.startswith("/svc_none"):  # 解析地址：解不出来
            self.send_error(404)
            return
        super().do_GET()

    def do_HEAD(self):
        if self.path.startswith(("/short/", "/robots")):
            self.do_GET()
            return
        super().do_HEAD()


@pytest.fixture
def server(tmp_path):
    handler = partial(_Handler, directory=str(tmp_path))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_direct_link_downloads_and_page_fallback_finds_the_video(tmp_path, server):
    src = _write(tmp_path / "clip.mp4")
    (tmp_path / "page.html").write_text('<html><body><video src="clip.mp4"></video></body></html>')
    out = tmp_path / "out"
    got = vf.Fetcher(out, say=lambda **kw: None).fetch(f"{server}/clip.mp4")
    assert got.read_bytes() == src.read_bytes() and got.name == "clip.mp4"
    page = vf.Fetcher(out, say=lambda **kw: None).fetch(f"{server}/page.html")
    assert vf.verify(page)["height"] == 48 and page != got


def test_direct_download_resumes_a_partial_file(tmp_path, server):
    src = _write(tmp_path / "clip.mp4").read_bytes()
    dest = tmp_path / "dl" / "clip.mp4"
    dest.parent.mkdir()
    dest.with_name("clip.mp4.part").write_bytes(src[:100])
    vf.download_direct(f"{server}/clip.mp4", dest)
    assert dest.read_bytes() == src



def test_a_page_that_refuses_is_reported_not_bypassed(tmp_path, server):
    with pytest.raises(vf.Blocked):
        vf.Fetcher(tmp_path / "out", say=lambda **kw: None).fetch(f"{server}/members/page.html")


def test_download_queue_runs_up_to_three_at_once_and_stops(tmp_path):
    import sys
    import time

    from cyber_worker.automation.media.download_queue import DownloadQueue
    fake = tmp_path / "fake_fetch.py"  # 假的下载子进程：ok 链接「下好」，bad 链接报错，slow 链接一直不结束
    fake.write_text(
        "import json, sys, time\n"
        "url, out = sys.argv[1], sys.argv[2]\n"
        "say = lambda **kw: print('@cw ' + json.dumps(kw, ensure_ascii=False), flush=True)\n"
        "if 'slow' in url: time.sleep(30)\n"
        "if 'bad' in url: say(error='这个链接打不开：网站上没有这个视频了', blocked=False); sys.exit(1)\n"
        "say(progress={'got': 50, 'total': 100})\n"
        "say(done={'path': out + '/a.mp4', 'title': 'A', 'seconds': 3.0, 'height': 720, 'bytes': 100})\n")
    changes = []
    q = DownloadQueue(tmp_path, on_change=lambda: changes.append(1), cmd=[sys.executable, str(fake)])
    q.add(["https://x/ok.mp4", "https://x/bad.mp4", "https://x/ok.mp4", " "])
    deadline = time.monotonic() + 15
    while any(i["status"] in ("queued", "running") for i in q.snapshot()) and time.monotonic() < deadline:
        time.sleep(0.05)
    got = q.snapshot()
    assert [(i["status"], i["name"]) for i in got] == [("done", "A"), ("failed", "bad.mp4")]
    assert got[0]["height"] == 720 and "打不开" in got[1]["error"] and changes
    q.add([f"https://x/slow{n}.mp4" for n in range(4)])  # 上一批结束了：新的一批从头算
    time.sleep(0.5)
    assert [i["status"] for i in q.snapshot()] == ["running"] * 3 + ["queued"]   # 同时下 3 个，第 4 个排队
    q.stop()
    assert [i["status"] for i in q.snapshot()] == ["stopped"] * 3                 # 排队的直接移出


def _parse_list(tmp_path, *services):
    from cyber_worker.automation.media import parse_service
    path = tmp_path / "parse_services.json"
    parse_service.save(path, list(services))
    return path


def test_parse_services_pick_the_clearest_and_remember_it(tmp_path, server):
    from unittest import mock

    from cyber_worker.automation.media import parse_service
    _write(tmp_path / "clip.mp4")
    _write(tmp_path / "hd.mp4", size=(128, 96))
    (tmp_path / "empty.html").write_text("<html><title>没视频</title></html>")
    services = _parse_list(tmp_path, f"{server}/svc_sd?u=", f"{server}/svc_none?u=", f"{server}/svc_hd?url={{url}}",
                           "http://127.0.0.1:9/never?u=")
    with mock.patch.object(vf, "PARSE_SITES", ("127.0.0.1",)):  # 本机测试服务器当大站
        got = vf.Fetcher(tmp_path / "out", say=lambda **kw: None, services=services).fetch(f"{server}/empty.html")
    assert vf.verify(got)["height"] == 96  # 最清楚的那个，不是先排在前面的
    heights = {r["url"]: r.get("height") for r in parse_service.load(services)}
    assert heights == {f"{server}/svc_sd?u=": 48, f"{server}/svc_none?u=": None, f"{server}/svc_hd?url={{url}}": 96,
                       "http://127.0.0.1:9/never?u=": None}


def test_same_clarity_picks_the_faster_one():
    from unittest import mock

    from cyber_worker.automation.media import parse_service as ps
    found = {"a": ("https://x/a.mp4", ""), "b": ("https://x/b.mp4", "")}
    probes = {"https://x/a.mp4": ps.Probe(720, 300), "https://x/b.mp4": ps.Probe(720, 80)}
    with mock.patch.object(ps, "ask", lambda s, link: found[s]), mock.patch.object(ps, "probe", lambda m: probes[m]):
        pick, heights = ps.best("https://site/v", ["a", "b"])
    assert pick.service == "b" and heights == {"a": 720, "b": 720}


def test_same_p_compares_pixels_then_bitrate_before_speed():
    from unittest import mock

    from cyber_worker.automation.media import parse_service as ps
    found = {k: (f"https://x/{k}.mp4", "") for k in "abc"}
    probes = {"https://x/a.mp4": ps.Probe(720, 50, 720 * 1280, 3_000_000),
              "https://x/b.mp4": ps.Probe(720, 300, 720 * 1560, 1_000_000),   # 画面更大：赢
              "https://x/c.mp4": ps.Probe(720, 80, 720 * 1560, 900_000)}
    with mock.patch.object(ps, "ask", lambda s, link: found[s]), mock.patch.object(ps, "probe", lambda m: probes[m]):
        assert ps.best("https://site/v", list("abc"))[0].service == "b"
    probes["https://x/c.mp4"] = ps.Probe(720, 80, 720 * 1560, 2_000_000)      # 一样大，码率更高：赢
    with mock.patch.object(ps, "ask", lambda s, link: found[s]), mock.patch.object(ps, "probe", lambda m: probes[m]):
        assert ps.best("https://site/v", list("abc"))[0].service == "c"


def test_big_site_without_services_says_where_to_add_them(tmp_path, server):
    from unittest import mock
    (tmp_path / "empty.html").write_text("<html></html>")
    services = _parse_list(tmp_path, f"{server}/svc_none?u=")
    with mock.patch.object(vf, "PARSE_SITES", ("127.0.0.1",)):
        with pytest.raises(ValueError, match="设置 › 解析服务"):
            vf.Fetcher(tmp_path / "out", say=lambda **kw: None).fetch(f"{server}/empty.html")
        with pytest.raises(ValueError, match=f"^{vf.NOT_FOUND_TEXT}$"):
            vf.Fetcher(tmp_path / "out", say=lambda **kw: None, services=services).fetch(f"{server}/empty.html")


def test_a_page_that_needs_login_never_goes_to_parse_services(tmp_path, server):
    from unittest import mock

    from cyber_worker.automation.media import parse_service
    services = _parse_list(tmp_path, f"{server}/svc_hd?u=")
    with mock.patch.object(parse_service, "best") as best, pytest.raises(vf.Blocked):
        vf.Fetcher(tmp_path / "out", say=lambda **kw: None, services=services).fetch(f"{server}/members/page.html")
    best.assert_not_called()


def test_parse_service_list_and_check(tmp_path, server):
    from cyber_worker.automation.media import parse_service as ps
    path = tmp_path / "p.json"
    ps.save(path, [f"{server}/svc_sd?u=", " ", f"{server}/svc_sd?u="])
    ps.remember(path, {f"{server}/svc_sd?u=": 720})
    rows = ps.save(path, [f"{server}/svc_hd?u=", f"{server}/svc_sd?u="])  # 换顺序、加一个：留下的保留上次结果
    assert [(r["url"].rsplit("/", 1)[1], r.get("height")) for r in rows] == [("svc_hd?u=", None), ("svc_sd?u=", 720)]
    with pytest.raises(ValueError, match="http"):
        ps.save(path, ["ftp://x"])
    assert ps.check(f"{server}/svc_none?u=")["ok"]  # 回了 404 也算连上：服务器在
    assert ps.check("http://127.0.0.1:9/x", timeout=2) == {"ok": False, "error": "连不上，检查地址"}


def test_third_party_sites_are_only_scraped_never_sent_to_parse_services(tmp_path, server):
    from unittest import mock

    from cyber_worker.automation.media import parse_service
    (tmp_path / "empty.html").write_text("<html><title>没视频</title></html>")
    services = _parse_list(tmp_path, f"{server}/svc_hd?u=")
    for path, said in (("/broken/page", "网站出错了（500）"), ("/gone/page", "网站上没有这个视频了"),
                       ("/robots/page", vf.NO_VIDEO_TEXT), ("/empty.html", vf.NO_VIDEO_TEXT)):
        with mock.patch.object(parse_service, "best") as best, pytest.raises(ValueError, match=said):
            vf.Fetcher(tmp_path / "out", say=lambda **kw: None, services=services).fetch(f"{server}{path}")
        best.assert_not_called()


def test_the_same_video_link_is_found_again_whatever_tracking_it_carries(tmp_path):
    a = "https://www.bilibili.com/video/BV1x/?spm_id_from=333&vd_source=abc&p=2"
    assert vf.link_key(a) == vf.link_key("http://m.bilibili.com/video/BV1x?p=2&trackid=9")
    assert vf.link_key(a) != vf.link_key("https://www.bilibili.com/video/BV1x/?p=3")
    assert vf.link_key("https://youtube.com/watch?v=A&si=1") != vf.link_key("https://youtube.com/watch?v=B")
    (tmp_path / "徒步").mkdir()
    (tmp_path / "徒步" / "徒步.mp4").write_bytes(b"x")
    (tmp_path / "徒步" / "info.json").write_text(json.dumps({"url": a, "seconds": 60, "height": 720}), encoding="utf-8")
    (tmp_path / "没了").mkdir()
    (tmp_path / "没了" / "info.json").write_text(json.dumps({"url": "https://example.com/v"}), encoding="utf-8")
    got = vf.downloaded(tmp_path, "https://bilibili.com/video/BV1x?p=2")
    assert got is not None and got[0].name == "徒步.mp4" and got[1]["height"] == 720
    assert vf.downloaded(tmp_path, "https://example.com/v") is None  # 文件不在了


def test_parse_services_get_the_address_after_redirects(tmp_path, server):
    from unittest import mock

    from cyber_worker.automation.media import parse_service
    services = _parse_list(tmp_path, f"{server}/svc_hd?u=")
    with mock.patch.object(vf, "PARSE_SITES", ("127.0.0.1",)), \
            mock.patch.object(parse_service, "best", return_value=(None, {})) as best, pytest.raises(ValueError):
        vf.Fetcher(tmp_path / "out", say=lambda **kw: None, services=services).fetch(f"{server}/short/v1?p=1")
    assert best.call_args[0][0] == f"{server}/robots/v1?p=1"  # 解析服务拿到的是跳转以后的规范地址


def test_big_sites_skip_the_page(tmp_path, server):
    from unittest import mock

    from cyber_worker.automation.media import parse_service
    assert vf.on_site("www.bilibili.com", vf.PARSE_SITES) and vf.on_site("b23.tv", vf.PARSE_SITES)
    assert not vf.on_site("notbilibili.com", vf.PARSE_SITES)
    services = _parse_list(tmp_path, f"{server}/svc_hd?u=")
    with mock.patch.object(vf, "PARSE_SITES", ("127.0.0.1",)), mock.patch.object(vf.Fetcher, "_from_page") as page, \
            mock.patch.object(parse_service, "best", return_value=(None, {})) as best, pytest.raises(ValueError):
        vf.Fetcher(tmp_path / "out", say=lambda **kw: None, services=services).fetch(f"{server}/robots/other")
    page.assert_not_called()
    best.assert_called_once()


def test_assistant_downloads_go_through_the_page_queue(tmp_path):
    """助手下的视频排进视频页的下载队列：两边同一项、同一个进度；视频页上停下，助手那边也停。"""
    import sys
    import time
    from types import SimpleNamespace

    from cyber_worker.automation.live import LiveRunner, Run
    from cyber_worker.automation.media.download_queue import DownloadQueue
    fake = tmp_path / "fake_fetch.py"
    fake.write_text(
        "import json, sys, time\n"
        "url, out = sys.argv[1], sys.argv[2]\n"
        "say = lambda **kw: print('@cw ' + json.dumps(kw, ensure_ascii=False), flush=True)\n"
        "say(progress={'got': 25, 'total': 100}); time.sleep(0.6)\n"
        "if 'slow' in url: time.sleep(30)\n"
        "say(done={'path': out + '/a/a.mp4', 'title': 'a', 'seconds': 75.0, 'height': 1080, 'bytes': 100})\n")
    q = DownloadQueue(tmp_path, cmd=[sys.executable, str(fake)])
    r = LiveRunner(None)
    r.video_dir, r.downloads = tmp_path, lambda: q
    run = Run("r1", "https://x/ok.mp4")
    r._start_fetch(run, SimpleNamespace(think="", args={"url": "https://x/ok.mp4"}))
    deadline = time.monotonic() + 10
    while not q.items and time.monotonic() < deadline:
        time.sleep(0.02)
    item = q.items[0]
    assert item.by == "assistant" and q.follow("https://x/ok.mp4") is item     # 视频页再下同一个：跟着这一项
    while run.steps[-1].progress.get("pct") != 25 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert run.steps[-1].progress["pct"] == 25 and q.snapshot()[0]["got"] == 25    # 两边一样
    while r._running_jobs() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert "下好了" in r._job_situation([])["notices"][0]
    run2 = Run("r2", "https://x/slow.mp4")
    r._start_fetch(run2, SimpleNamespace(think="", args={"url": "https://x/slow.mp4"}))
    time.sleep(0.3)
    q.stop()                                                                         # 在视频页点了停下
    while r._running_jobs() and time.monotonic() < deadline + 5:
        time.sleep(0.05)
    assert "停掉了" in r._job_situation([])["notices"][0]


def test_names_skip_generic_playlist_words_and_fall_back_to_site_and_time():
    import datetime as dt

    from cyber_worker.automation.media.video_fetch import disposition_name, fallback_name, url_name
    assert url_name("https://v14.wsyzym3u8.com/202611/17/nGhuzgHdBw27/video/2000k_1080/hls/index.m3u8") == ""
    assert url_name("https://cdn.example.com/media/周末徒步_第一天/playlist.m3u8") == "周末徒步 第一天"
    assert url_name("https://cdn.example.com/files/hiking-trip.mp4?x=1") == "hiking-trip"
    when = dt.datetime(2026, 11, 18, 16, 51)
    assert fallback_name("https://v14.wsyzym3u8.com/a/index.m3u8", when) == "wsyzym3u8 2026-11-18 16.51"
    assert fallback_name("https://www.example.com.cn/v.mp4", when) == "example 2026-11-18 16.51"
    assert disposition_name({"Content-Disposition": "attachment; filename*=UTF-8''%E5%BE%92%E6%AD%A5.mp4"}) == "徒步"
    assert disposition_name({"Content-Disposition": 'attachment; filename="index.mp4"'}) == ""


def test_found_addresses_keep_playlists_and_files_but_not_segments_or_pictures():
    from cyber_worker.automation.media.sniff import Found, usable
    found = [Found(u, "https://x.com/p", "net") for u in (
        "https://cdn.x.com/v/abc/index.m3u8", "https://cdn.x.com/v/abc/seg1.mp4", "https://cdn.x.com/v/abc/poster.jpg",
        "https://cdn.x.com/v/abc/a.m4s", "https://cdn.x.com/v/manifest.mpd", "https://other.x.com/movie.mp4")]
    assert [f.url for f in usable(found)] == ["https://cdn.x.com/v/abc/index.m3u8", "https://other.x.com/movie.mp4"]


def test_a_page_with_several_videos_waits_for_a_pick_then_downloads_the_chosen(tmp_path):
    import sys
    import time

    from cyber_worker.automation.media.download_queue import DownloadQueue
    fake = tmp_path / "fake_fetch.py"  # 网页链接：交回两个可挑的视频（退出码 3）；挑好的视频链接：下好
    fake.write_text(
        "import json, sys\n"
        "url, out = sys.argv[1], sys.argv[2]\n"
        "say = lambda **kw: print('@cw ' + json.dumps(kw, ensure_ascii=False), flush=True)\n"
        "if url.endswith('/page'):\n"
        "    say(choose={'title': '周末徒步专题', 'page': url, 'items': [\n"
        "        {'url': 'https://x/a.mp4', 'referer': url, 'seconds': 40},\n"
        "        {'url': 'https://x/b.m3u8', 'referer': url, 'seconds': 30}]})\n"
        "    sys.exit(3)\n"
        "assert sys.argv[3:5] == ['--referer', 'https://x/page'], sys.argv\n"
        "assert sys.argv[5:] in (['--title', '周末徒步专题 第01集'], ['--title', '周末徒步专题 第02集']), sys.argv\n"
        "assert out.endswith('/周末徒步专题'), out\n"
        "say(done={'path': out + '/' + url[-5:] + '/v.mp4', 'title': 'v', 'seconds': 40, 'height': 720, 'bytes': 9})\n")
    q = DownloadQueue(tmp_path, cmd=[sys.executable, str(fake)])
    item = q.follow("https://x/page", by="page")
    deadline = time.monotonic() + 10
    while item.status != "choose" and time.monotonic() < deadline:
        time.sleep(0.05)
    assert item.status == "choose" and [c["url"] for c in item.choices] == ["https://x/a.mp4", "https://x/b.m3u8"]
    q.pick(item.id, ["https://x/a.mp4", "https://x/b.m3u8"])            # 两个都要：第二个接在后面
    while any(i.status != "done" for i in q.items) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert [(i.url, i.status) for i in q.items] == [("https://x/a.mp4", "done"), ("https://x/b.m3u8", "done")]
    assert (tmp_path / "周末徒步专题" / "series.json").is_file()   # 一次抓了两个：放进一个剧集文件夹
    assert [i.file for i in q.items] == ["周末徒步专题/a.mp4/v.mp4", "周末徒步专题/.m3u8/v.mp4"]


def test_several_videos_picked_from_one_page_get_their_own_names(tmp_path):
    import sys

    from cyber_worker.automation.media.download_queue import DownloadQueue, Item
    q = DownloadQueue(tmp_path, cmd=[sys.executable, "-c", "import time; time.sleep(30)"])
    page = Item("https://x/page", status="choose", page_title="徒步记录 第1-3集",
                choices=[{"url": "https://x/1.mp4"}, {"url": "https://x/2.mp4"}, {"url": "https://x/3.mp4"}])
    q.items.append(page)
    q.pick(page.id, ["https://x/1.mp4", "https://x/3.mp4"])
    picked = [i for i in q.items if i.group == page.id]
    assert [i.hint for i in picked] == ["徒步记录 第01集", "徒步记录 第03集"]   # 按卡片编号起名，剧名去掉「第1-3集」
    assert {i.series for i in picked} == {"徒步记录"}
    q.stop()


def test_page_media_reads_addresses_written_in_base64():
    """播放页把视频地址 base64 编码后写在脚本里：解得开、是视频地址的也找得到；不是地址的长串不管。"""
    import base64

    from cyber_worker.automation.media.video_fetch import page_media
    hidden = base64.b64encode(b"https://cdn.example.com/v/1-192.mp4?e=abc&deadline=1").decode()
    noise = base64.b64encode(b"https://example.com/about").decode()
    html = f'<script>var raw = "{hidden}"; var other = "{noise}"; var x = "aHR0cHM6bm90LWJhc2U2NCEhIQ";</script>'
    assert page_media(html, "https://parse.example.com/") == ["https://cdn.example.com/v/1-192.mp4?e=abc&deadline=1"]


def test_a_player_page_hiding_the_address_is_played_in_the_background_page(tmp_path, server):
    """解析服务回的播放页源码里读不出地址（脚本拼出来的）：让它在后台网页里跑一遍，用播放器真正加载的那个。"""
    from unittest import mock

    from cyber_worker.automation.media import parse_service as ps
    (tmp_path / "player.html").write_text('<html><title>player</title><script>var u = ["h","ttps://x/v.mp4"].join("")</script></html>')
    seen = []
    with mock.patch.object(ps, "played", lambda page: seen.append(page) or "https://cdn.example.com/v.mp4"):
        assert ps.ask(f"{server}/player.html?u=", "https://site/v") == ("https://cdn.example.com/v.mp4", "player")
    assert seen and seen[0].startswith(f"{server}/player.html")
    with mock.patch.object(ps, "played", lambda page: None):
        assert ps.ask(f"{server}/player.html?u=", "https://site/v") is None


def test_a_parse_page_is_filled_in_the_background_and_only_links_after_the_click_count(monkeypatch):
    """要填链接、点按钮的解析网页：后台网页填表、点「解析」，点之前加载的（背景视频）不算，挑读得出画面的那个。"""
    from cyber_worker.automation.media import headless, parse_service, sniff
    assert parse_service.is_page("https://parse.example.com/")
    assert not parse_service.is_page("https://parse.example.com/api?url=") and not parse_service.is_page("https://p.example.com/{url}")
    rows = [{"url": "https://cdn.example.com/bg.mp4", "how": "net"}, None, {"filled": True, "button": "解析"},
            {"url": "https://www.example.com/app.exe", "how": "link"}, {"url": "https://cdn.example.com/v.mp4", "how": "net"}]
    monkeypatch.setattr(sniff, "available", lambda: True)
    monkeypatch.setattr(headless, "run", lambda url, script, wait, path=None: (r for r in rows))
    monkeypatch.setattr(parse_service, "probe", lambda u, timeout=0: parse_service.Probe(720, 50, 1280 * 720, 0)
                        if u.endswith("v.mp4") else None)
    assert parse_service.filled("https://parse.example.com/", "https://v.example.com/1") == "https://cdn.example.com/v.mp4"
    rows[:] = [{"fill_failed": "没找到能填链接的输入框"}]
    assert parse_service.filled("https://parse.example.com/", "https://v.example.com/1") is None


def test_a_parse_page_blocked_by_a_human_check_is_handed_on(monkeypatch):
    """点了解析没出地址、网页上有人机验证：不算「没找到」，报是哪个解析网页挡了，助手换浏览器去做（验证交给用户）。"""
    from cyber_worker.automation import live
    from cyber_worker.automation.media import headless, parse_service, sniff
    rows = [{"check_lib": "https://www.example.com/js/captcha.min.js"}, {"filled": True, "button": "解析"}]
    monkeypatch.setattr(sniff, "available", lambda: True)
    monkeypatch.setattr(headless, "run", lambda url, script, wait, path=None: (r for r in rows))
    checks: list[str] = []
    pick, _ = parse_service.best("https://v.example.com/1", ["https://parse.example.com/"], checks=checks)
    assert pick is None and checks == ["https://parse.example.com/"]
    rows[:] = [{"filled": True, "button": "解析"}]  # 没有人机验证的迹象：就是没找到
    assert parse_service.filled("https://parse.example.com/", "https://v.example.com/1") is None
    assert live.HUMAN_CHECK == parse_service.HUMAN_CHECK


def test_what_a_parse_page_says_is_reported_instead_of_guessing_a_human_check(monkeypatch):
    """点了以后网站弹了一句「次数用完」：照实报，不当成人机验证（网页带着验证脚本也一样）。"""
    from cyber_worker.automation.media import headless, parse_service, sniff
    rows = [{"check_lib": "https://www.example.com/js/captcha.min.js"}, {"filled": True, "button": "解析"},
            {"said": "每日免费次数已用完"}]
    monkeypatch.setattr(sniff, "available", lambda: True)
    monkeypatch.setattr(headless, "run", lambda url, script, wait, path=None: (r for r in rows))
    checks, said = [], []
    parse_service.best("https://v.example.com/1", ["https://parse.example.com/"], checks=checks, said=said)
    assert checks == [] and said == ["解析网站（https://parse.example.com/）说：每日免费次数已用完"]


def test_capture_lookup_lists_media_requests_with_the_page_that_asked(tmp_path):
    import time as _t

    from cyber_worker.automation.media import video_fetch
    from cyber_worker.automation.netcap.model import Captured, Exchange
    from cyber_worker.infra.sqlite.netcap_store import SqliteExchangeStore
    store = SqliteExchangeStore(tmp_path / "netcap")
    now = _t.time()
    for i, (url, kind, status) in enumerate([("https://cdn.example.com/p?id=1", "media", 200),
                                             ("https://cdn.example.com/api", "api", 200),
                                             ("https://cdn.example.com/gone.mp4", "media", 404)]):
        ex = Exchange(id=f"e{i}", started=now, method="GET", url=url, status=status,
                      req_headers=[("Referer", "https://example.com/v")], ended=now)
        store.put(Captured(ex, None, "cdn.example.com", "example.com", "", "example.com", kind,
                           "application/x-mpegurl" if kind == "media" else "application/json"))
    store.close()
    lookup = video_fetch._capture_lookup(tmp_path)
    assert lookup is not None and video_fetch._capture_lookup(tmp_path / "nothing") is None
    assert lookup(now - 5, now + 5) == [("https://cdn.example.com/p?id=1", "https://example.com/v", "application/x-mpegurl")]
