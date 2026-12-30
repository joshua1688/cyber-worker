"""浏览器的下载记录：读新的几行、下完的文件挪到该放的地方。"""

import json

from cyber_worker.automation.media import browser_downloads as bd


def write(inbox, *rows):
    inbox.mkdir(parents=True, exist_ok=True)
    with (inbox / bd.EVENTS).open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def test_file_goes_to_downloads_and_clashes_get_a_number(tmp_path):
    data, downloads = tmp_path / "user_data", tmp_path / "Downloads"
    inbox = data / "downloads" / bd.INBOX
    box = bd.Inbox(data, downloads=downloads)
    downloads.mkdir()
    (downloads / "报告.pdf").write_bytes(b"old")
    (inbox / "a1").mkdir(parents=True)
    (inbox / "a1" / "报告.pdf").write_bytes(b"%PDF new")
    write(inbox, {"op": "start", "id": "a1", "name": "报告.pdf", "mime": "application/pdf", "size": 8, "at": 100},
          {"op": "progress", "id": "a1", "got": 4, "size": 8})
    [item] = box.poll()
    assert (item.status, item.got, item.kind) == ("going", 4, "pdf")
    write(inbox, {"op": "done", "id": "a1", "path": str(inbox / "a1" / "报告.pdf"), "got": 8})
    box.poll()
    assert item.status == "done" and item.path == str(downloads / "报告-2.pdf")
    assert (downloads / "报告-2.pdf").read_bytes() == b"%PDF new" and (downloads / "报告.pdf").read_bytes() == b"old"
    assert not (inbox / "a1").exists()
    assert box.since(100) == [item] and box.since(101) == []


def test_video_goes_into_the_library(tmp_path):
    data = tmp_path / "user_data"
    inbox = data / "downloads" / bd.INBOX
    adopted = []
    box = bd.Inbox(data, downloads=tmp_path / "Downloads", adopt=lambda v, url, title: adopted.append((v, title)))
    (inbox / "v").mkdir(parents=True)
    (inbox / "v" / "clip.mp4").write_bytes(b"video")
    write(inbox, {"op": "start", "id": "v", "name": "clip.mp4", "mime": "video/mp4", "url": "https://x/clip.mp4"},
          {"op": "done", "id": "v", "path": str(inbox / "v" / "clip.mp4")})
    box.poll()
    assert box.get("v").path == str(data / "videos" / "clip" / "clip.mp4")
    assert adopted == [(data / "videos" / "clip" / "clip.mp4", "clip")]


def test_failures_in_plain_words_and_old_lines_skipped(tmp_path):
    data = tmp_path / "user_data"
    inbox = data / "downloads" / bd.INBOX
    write(inbox, {"op": "start", "id": "old", "name": "x.zip"})
    box = bd.Inbox(data)  # 启动前写的不算
    write(inbox, {"op": "start", "id": "z", "name": "附件.zip"}, {"op": "fail", "id": "z", "error": "HTTP 403 Forbidden"}, [1])
    with (inbox / bd.EVENTS).open("a") as f:
        f.write('{"op": "start", "id": "half')  # 浏览器还没写完的一行
    box.poll()
    assert box.get("old") is None
    assert box.get("half") is None
    assert (box.get("z").status, box.get("z").error, box.get("z").kind) == ("failed", "网站不让下（要登录或没有权限）", "archive")


def test_rows_for_the_card():
    from types import SimpleNamespace

    from cyber_worker.automation import live
    item = bd.Item(id="a", name="合同.docx", page="https://example.com/a", kind="doc", size=10, got=5)
    assert live.file_row(item) | {} == {"id": "a", "name": "合同.docx", "kind": "doc", "ext": "DOCX", "size": 10, "got": 5,
                                         "status": "going", "path": "", "error": "", "site": "example.com"}
    v = live.video_row(SimpleNamespace(id="q1", status="running", got=3, total=9, url="https://b.com/v"))
    assert (v["id"], v["kind"], v["status"], v["site"]) == ("v-q1", "video", "going", "b.com")
    assert live.kind_word("https://x/a.pdf?x=1") == "PDF" and live.kind_word("https://x/p/?mime_type=video_mp4") == "视频"


def test_which_links_count_as_downloads():
    import sys

    import pytest
    if sys.platform != "darwin":
        pytest.skip("macOS")
    from cyber_worker.automation.io.mac_live import downloadable
    assert downloadable("https://a.com/x/report.pdf")
    assert downloadable("https://v.douyinvod.com/x/?a=1&mime_type=video_mp4")
    assert downloadable("https://www.douyin.com/aweme/v1/play/?video_id=1", "下载 3")
    assert not downloadable("https://peanutdl.com/zh/app", "花生下载器APP")
    assert not downloadable("https://x.com/page.html", "下载页")
    assert not downloadable("https://peanutdl.com/zh/tools", "所有工具")


def test_same_link_downloaded_twice_in_one_task_keeps_one(tmp_path):
    from cyber_worker.automation.live import LiveRunner, Run
    data, downloads = tmp_path / "user_data", tmp_path / "Downloads"
    inbox = data / "downloads" / bd.INBOX
    r = LiveRunner(None)
    r.inbox = bd.Inbox(data, downloads=downloads)
    run = Run(id="x", text="下载报告")
    for key in ("a", "b"):
        (inbox / key).mkdir(parents=True)
        (inbox / key / "报告.pdf").write_bytes(b"%PDF")
        write(inbox, {"op": "start", "id": key, "name": "报告.pdf", "url": "https://e.com/r.pdf", "at": run.born + 1},
              {"op": "done", "id": key, "path": str(inbox / key / "报告.pdf"), "got": 4})
    done: list[str] = []
    r._note_downloads(run, done, (), None)
    assert [x["name"] for x in run.files["items"]] == ["报告.pdf"]
    assert sorted(p.name for p in downloads.iterdir()) == ["报告.pdf"]  # 多出来的「报告-2.pdf」删了
    assert any("已经下过了" in x for x in done)


def test_sniffed_addresses_are_numbered_for_the_model(tmp_path):
    from cyber_worker.automation.live import LiveRunner, Run
    data = tmp_path / "user_data"
    inbox = data / "downloads" / bd.INBOX
    r = LiveRunner(None)
    r.inbox = bd.Inbox(data)
    run = Run(id="x", text="下载这个视频")
    write(inbox, {"op": "found", "url": "https://v.cdn.com/a.mp4?x=1", "how": "api", "at": run.born + 1},
          {"op": "found", "url": "https://v.cdn.com/a.mp4?x=1", "how": "net", "at": run.born + 2},
          {"op": "found", "url": "https://v.cdn.com/list.m3u8", "how": "net", "at": run.born + 3})
    done: list[str] = []
    r._note_downloads(run, done, (), None)
    assert run.sniffed == ["https://v.cdn.com/a.mp4?x=1", "https://v.cdn.com/list.m3u8"]
    assert "s1（视频" in done[0] and "s2（视频播放列表 m3u8" in done[0]
    r._note_downloads(run, done, (), None)
    assert len(done) == 1  # 说过的不再说


def test_a_video_is_named_after_its_title_on_the_page(tmp_path):
    from cyber_worker.automation.agent.tools.web import video_title
    data = tmp_path / "user_data"
    inbox = data / "downloads" / bd.INBOX
    box = bd.Inbox(data, downloads=tmp_path / "Downloads", adopt=lambda v, url, title: None)
    box.title_for("https://x/1.mp4", video_title("▶ 第1.5版：开箱"))
    box.title_for("https://x/a.pdf", "说明书")
    for key, name in (("v", "1.mp4"), ("p", "a.pdf")):
        (inbox / key).mkdir(parents=True)
        (inbox / key / name).write_bytes(b"x")
        write(inbox, {"op": "start", "id": key, "name": name, "url": f"https://x/{name}"},
              {"op": "done", "id": key, "path": str(inbox / key / name)})
    box.poll()
    assert box.get("v").path.endswith("/第1.5版：开箱/第1.5版：开箱.mp4") and box.get("v").name == "第1.5版：开箱.mp4"
    assert box.get("p").path.endswith("/a.pdf")  # 不是视频：文件名不动
    assert video_title("下载视频") == video_title("https://x/1.mp4") == video_title("page1.mp4") == ""
