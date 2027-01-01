"""系统选文件窗口：照路径一层层打开（只用辅助功能），在假的控件树上走一遍。"""

import os
import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.automation.io.mac import file_panel
from cyber_worker.automation.live import LiveError


class El:
    def __init__(self, get, actions=()):
        self.get, self.actions = get, actions


class Panel:
    """假的打开文件窗口：左边侧边栏，右边分栏显示；打开文件夹多一栏，打开文件窗口关掉。"""

    def __init__(self, places: dict[str, str]):
        self.columns: list[str] = []
        self.picked = None
        self.open = True
        self.rows = [El(lambda k, n=n, p=p: {"AXRole": "AXRow", "AXChildren": [self._text(n)], "path": p}.get(k))
                     for n, p in places.items()]
        self.side = El(lambda k: {"AXRole": "AXOutline", "AXRows": self.rows, "AXChildren": self.rows}.get(k))
        self.browser = El(lambda k: {"AXRole": "AXBrowser", "AXChildren": self._lists()}.get(k))
        self.window = El(lambda k: {"AXIdentifier": "open-panel", "AXChildren": [self.side, self.browser]}.get(k))
        self.app = El(lambda k: {"AXWindows": [self.window] if self.open else []}.get(k))

    @staticmethod
    def _text(name):
        return El(lambda k: {"AXRole": "AXStaticText", "AXValue": name}.get(k))

    def _item(self, path):
        return El(lambda k: {"AXRole": "AXGroup", "AXChildren": [self._text(os.path.basename(path))], "path": path}.get(k),
                  ("AXOpen",))

    def _lists(self):
        return [El(lambda k, d=d: {"AXRole": "AXList",
                                   "AXChildren": [self._item(os.path.join(d, n)) for n in sorted(os.listdir(d))]}.get(k))
                for d in self.columns]

    def select(self, row):
        self.columns = [row.get("path")]

    def open_item(self, item):
        path = item.get("path")
        if os.path.isdir(path):
            parent = os.path.dirname(path)
            self.columns = [*self.columns[:self.columns.index(parent) + 1], path]
        else:
            self.picked, self.open = path, False


@pytest.fixture
def panel(monkeypatch, tmp_path):
    p = Panel({"Macintosh HD": "/", "home": str(tmp_path)})

    class FakeAX:
        @staticmethod
        def AXUIElementCopyActionNames(el, _):
            return 0, el.actions

        @staticmethod
        def AXUIElementPerformAction(el, action):
            p.open_item(el)
            return -25205  # 真的也这么报，照样做成了

        @staticmethod
        def AXUIElementSetAttributeValue(el, name, value):
            p.select(el)
            return 0

    monkeypatch.setattr(file_panel.ax, "attr", lambda el, k: el.get(k) if isinstance(el, El) else None)
    monkeypatch.setattr(file_panel.ax, "AX", FakeAX)
    monkeypatch.setattr(file_panel, "CFEqual", lambda a, b: a is b)
    places = {"/": "Macintosh HD", str(tmp_path): "home"}
    monkeypatch.setattr(file_panel, "display_name", lambda path: places.get(path, os.path.basename(path)))
    return p


def test_opens_folder_by_folder_from_the_nearest_place(panel, tmp_path):
    target = tmp_path / "视频" / "第二层" / "选我 a.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"x")
    (tmp_path / "第二层").mkdir()  # 前一栏里有同名的文件夹：不能点错
    said = file_panel.choose(panel.app, str(target), sleep=lambda s: None, wait=0.2)
    assert panel.picked == str(target) and "选我 a.mp4" in said


def test_missing_level_says_where_it_stopped(panel, tmp_path, monkeypatch):
    (tmp_path / "视频").mkdir()
    real = tmp_path / "视频" / "a.mp4"
    real.write_bytes(b"x")
    every = file_panel.items
    monkeypatch.setattr(file_panel, "items", lambda p, s: [e for e in every(p, s) if file_panel.name_of(e) != "a.mp4"])
    with pytest.raises(LiveError, match=r"视频.*a\.mp4"):
        file_panel.choose(panel.app, str(real), sleep=lambda s: None, wait=0.2)
    assert panel.picked is None


def test_no_panel_or_no_file(panel, tmp_path):
    with pytest.raises(LiveError, match="没有这个文件"):
        file_panel.choose(panel.app, str(tmp_path / "nope.mp4"))
    (tmp_path / "a.txt").write_text("x")
    panel.open = False
    with pytest.raises(LiveError, match="没有开着的选文件窗口"):
        file_panel.choose(panel.app, str(tmp_path / "a.txt"))


def test_system_folders_are_found_under_the_name_the_program_shows(tmp_path):
    """窗口跟着那个程序的语言走：「下载」和「Downloads」是同一个文件夹；自己建的文件夹不翻译。"""
    for name in ("Downloads", "Pictures"):
        (tmp_path / name).mkdir()
    (tmp_path / "Downloads" / ".localized").touch()
    assert {"Downloads", "下载"} <= file_panel.names_for(str(tmp_path / "Downloads"))
    assert "图片" not in file_panel.names_for(str(tmp_path / "Pictures"))
