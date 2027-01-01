"""网页传文件：不弹窗口，程序把文件交给自己的浏览器；没收下、网页跳走了都照实说。"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.automation.io.mac import file_panel, page_upload, web
from cyber_worker.automation.live import LiveError


@pytest.fixture
def folder(tmp_path):
    f = page_upload.folder_of(tmp_path / "bin/浏览器.app", 42)
    f.mkdir(parents=True)
    return f


def ask(folder, id="a1"):
    (folder / "request.json").write_text(json.dumps({"id": id}))


@pytest.fixture
def picture(tmp_path):
    p = tmp_path / "图 1.png"
    p.write_bytes(b"png")
    return p


def test_the_page_gets_a_copy_with_the_same_name(folder, picture):
    ask(folder)
    got = []

    def browser(_):
        got.extend(json.loads((folder / "answer.json").read_text())["paths"])
        (folder / "answer.json").unlink()
        (folder / "request.json").unlink()
    assert "图 1.png" in page_upload.give(folder, str(picture), sleep=browser)
    copy = Path(got[0])
    assert copy.name == picture.name and copy.read_bytes() == b"png" and folder in copy.parents and picture.exists()


def test_not_waiting_not_taken_and_gone_are_told_apart(folder, picture):
    with pytest.raises(LiveError, match="没有在等文件"):
        page_upload.give(folder, str(picture))
    ask(folder)
    with pytest.raises(LiveError, match="没有收下"):
        page_upload.give(folder, str(picture), wait=0)
    assert not (folder / "answer.json").exists(), "下一次要文件时不能收到上一次的"
    with pytest.raises(LiveError, match="换了一页"):
        page_upload.give(folder, str(picture), sleep=lambda _: (folder / "request.json").unlink())


def test_only_our_own_browser_is_asked(folder, picture, monkeypatch):
    app = folder.parent.parent / "bin/浏览器.app"
    monkeypatch.setattr(web, "browser", lambda: (web.OWN_BROWSER, app))
    ask(folder)

    class Driver(file_panel.FilePanelMixin):
        _pid, _now = 42, {"bundle": web.OWN_BROWSER}
    assert Driver().page_wants_file() and Driver().panel_open()
    other = Driver()
    other._now = {"bundle": "com.google.Chrome"}
    assert not other.page_wants_file()


def test_a_click_that_makes_the_page_wait_counts_as_a_change():
    from cyber_worker.automation.io.mac.app_changes import ChangesMixin
    from cyber_worker.automation.io.mac.ax import Look, differs
    before, after = Look(["一", "二"]), Look(["一", "二"])
    before.whole = after.whole = False  # 长网页没读全
    ChangesMixin._with_upload(SimpleNamespace(page_wants_file=lambda: True), after)
    assert differs(before, after)


def test_a_path_is_never_taken_from_an_address_a_page_can_send():
    """cwbrowser:// 网页自己也能打开：里面不能有交文件这一项。"""
    swift = Path("src/cyber_worker/studio/cover/browser.swift").read_text("utf-8")
    orders = swift[swift.index("func order("):swift.index("func handBack(")]
    assert "fileURLWithPath" not in orders and "FileRequest(" not in orders
