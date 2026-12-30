"""后台网页（headless）：Python 这边只认外壳的命令行和按行输出，用一个假外壳测，哪个平台都能跑。"""
from __future__ import annotations

import json
import sys

from cyber_worker.automation.media import headless, page_title, sniff


def _shell(tmp_path, rows, pause=0.0):
    """假外壳：照命令行（链接 等几秒 脚本路径）把要说的行打出来，说完等 pause 秒。"""
    path = tmp_path / "shell"
    body = "\n".join(f"print({json.dumps(json.dumps(r, ensure_ascii=False))}, flush=True)" for r in rows)
    path.write_text(f"#!{sys.executable}\nimport sys, time\nassert len(sys.argv) == 4 and sys.argv[3].endswith('.js')\n"
                    f"{body}\ntime.sleep({pause})\n")
    path.chmod(0o755)
    return str(path)


def test_no_shell_on_this_platform_gives_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv(headless.ENV, raising=False)
    assert not headless.available()
    assert sniff.collect("https://example.com/v") == ([], "")
    assert page_title.read("https://example.com/v") == ""


def test_video_addresses_and_title_come_back_from_the_shell(tmp_path):
    shell = _shell(tmp_path, [{"title": "徒步记录"}, {"url": "https://cdn.example.com/a.m3u8", "how": "page", "page": "p"},
                              {"url": "https://cdn.example.com/a.m3u8", "how": "net"}, {"oops": 1}])
    found, title = sniff.collect("https://example.com/v", path=shell, wait=3, settle=0.3)
    assert [(f.url, f.how, f.page) for f in found] == [("https://cdn.example.com/a.m3u8", "page", "p")] and title == "徒步记录"


def test_title_prefers_og_title(tmp_path):
    shell = _shell(tmp_path, [{"title": "加载中"}, {"title": "家庭聚会 - 某视频网", "og": "家庭聚会", "site": "某视频网"}])
    assert page_title.read("https://example.com/v", path=shell, wait=3) == "家庭聚会"


def test_a_shell_that_hangs_is_stopped_at_the_deadline(tmp_path):
    import time
    shell = _shell(tmp_path, [], pause=30)
    t = time.monotonic()
    assert [r for r in headless.run("https://example.com/v", sniff.SCRIPT, 0.5, shell) if r] == []
    assert time.monotonic() - t < 0.5 + headless.SPARE + 1


def test_several_videos_are_numbered_by_where_they_sit_on_the_page(tmp_path, monkeypatch):
    """一部剧四集各在一个播放器（子页面）里：先加载出来的、长的都不算第一个，页面上第一个播放器才是第一集。"""
    top = "https://example.com/show"
    frames = [f"https://player.example.com/e/{k}" for k in ("ep1", "ep2", "ep3", "ep4")]
    rows = [{"layout": frames, "page": top}]
    for k in (4, 1, 3, 2):                                                      # 加载出来的先后是乱的
        rows.append({"url": f"https://cdn.example.com/v/{k}.mp4", "how": "net", "page": frames[k - 1] + "/"})
    found, _ = sniff.collect(top, path=_shell(tmp_path, rows), wait=3, settle=0.3)
    length = {1: 250.4, 2: 226.7, 3: 242.4, 4: 252.5}                            # 第四集最长，第一、四集只差 2 秒
    monkeypatch.setattr(sniff, "describe", lambda f, d: sniff.Candidate(
        f.url, f.page, length[int(f.url[-5])], 1280, 720, 1, False, "", f.order))
    got = sniff.candidates(found, tmp_path / "thumbs")
    assert [c.url[-5] for c in got] == ["1", "2", "3", "4"]


def test_same_player_near_same_length_is_one_video_in_two_qualities(tmp_path, monkeypatch):
    found = [sniff.Found("https://cdn.example.com/a-720.mp4", "https://p/e/1", "net", (0, 0)),
             sniff.Found("https://cdn.example.com/a-1080.mp4", "https://p/e/1", "net", (0, 1)),
             sniff.Found("https://cdn.example.com/b.mp4", "https://p/e/2", "net", (1, 0))]
    monkeypatch.setattr(sniff, "describe", lambda f, d: sniff.Candidate(
        f.url, f.page, 100.0, 1920 if "1080" in f.url else 1280, 1080 if "1080" in f.url else 720, 1, False, "", f.order))
    assert [c.url for c in sniff.candidates(found, tmp_path / "t")] == ["https://cdn.example.com/a-1080.mp4",
                                                                         "https://cdn.example.com/b.mp4"]


def test_capture_records_add_what_the_script_never_saw(tmp_path):
    """播放器自己请求的播放列表（地址没有 .m3u8）脚本看不到，抓包记录里有：按类型认成播放列表；别的网页同时请求的不算。"""
    top = "https://example.com/v"
    frame = "https://player.example.com/embed/9"
    rows = [{"layout": [frame], "page": top}, {"url": "https://cdn.example.com/a.mp4", "how": "tag", "page": frame}]
    seen = [("https://cdn.example.com/a.mp4", frame, "video/mp4"),
            ("https://cdn.example.com/play?id=9", frame + "/", "application/vnd.apple.mpegurl"),
            ("https://other.example.org/x.m3u8", "https://other.example.org/", "application/x-mpegurl")]
    found, _ = sniff.collect(top, path=_shell(tmp_path, rows), wait=3, settle=0.3, captured=lambda a, b: seen)
    got = {f.url: (f.how, f.mime) for f in found}
    assert got == {"https://cdn.example.com/a.mp4": ("tag", "video/mp4"),
                   "https://cdn.example.com/play?id=9": ("capture", "application/vnd.apple.mpegurl")}
    assert next(f.url for f in sniff.usable(found)) == "https://cdn.example.com/play?id=9"


def test_broken_capture_records_fall_back_to_the_script(tmp_path):
    def broken(a, b):
        raise OSError("db locked")
    rows = [{"url": "https://cdn.example.com/a.mp4", "how": "net", "page": "https://example.com/v"}]
    found, _ = sniff.collect("https://example.com/v", path=_shell(tmp_path, rows), wait=3, settle=0.3, captured=broken)
    assert [f.url for f in found] == ["https://cdn.example.com/a.mp4"]
