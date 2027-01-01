"""macOS 找窗口：失败时的提示（osascript 的报错随系统语言变，按错误码说人话、说怎么办）；开着好几个窗口时挑对那个。"""

import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS")


@pytest.fixture
def osascript(monkeypatch):
    from cyber_worker.automation.io import macos

    def fail(stderr):
        monkeypatch.setattr(macos.subprocess, "run",
                            lambda *a, **k: subprocess.CompletedProcess(a, 1, "", stderr))
        return macos._osascript
    return fail


def test_app_not_open_says_open_it(osascript):
    from cyber_worker.automation.io.base import CalibrationError

    run = osascript("execution error: “System Events”遇到一个错误：不能获得“process \"QQ\"”。 (-1728)")
    with pytest.raises(CalibrationError, match="找不到 QQ 的窗口，请先打开它"):
        run("...", "QQ")


def test_no_permission_points_to_settings(osascript):
    from cyber_worker.automation.io.base import CalibrationError

    run = osascript("execution error: osascript is not allowed assistive access. (-25211)")
    with pytest.raises(CalibrationError, match="键鼠控制"):
        run("...", "QQ")


def test_unknown_error_keeps_the_original_and_says_what_to_do(osascript):
    from cyber_worker.automation.io.base import CalibrationError

    run = osascript("execution error: something odd (-1)")
    with pytest.raises(CalibrationError, match=r"something odd.*再试一次"):
        run("...", "QQ")


# ---- 同一个程序开着好几个窗口：没记标题时挑对那个（和 Windows 的 pick_window 一样） ----

QQ_TWO = "1\tAIGC研究社\t580\t740\n2\tQQ\t320\t740\n3\tmissing value\t200\t40\n"


def test_window_list_is_parsed():
    from cyber_worker.automation.io.macos import parse_windows

    assert parse_windows(QQ_TWO) == [(1, "AIGC研究社", 580.0, 740.0), (2, "QQ", 320.0, 740.0), (3, "", 200.0, 40.0)]
    assert parse_windows("") == []


def test_untitled_window_skips_other_workflow_windows_and_picks_closest_size(monkeypatch):
    """聊天窗口在最前：主窗口（320 宽）不能被当成聊天窗口。"""
    from cyber_worker.automation.io import macos
    from cyber_worker.automation.schema import Window

    monkeypatch.setattr(macos, "_osascript", lambda script, what=None: QQ_TWO)
    main = Window(app="QQ", width=320, height=740)
    assert macos._target(main, avoid=["AIGC研究社"]) == "window 2"
    assert macos._target(main, avoid=()) == "window 2"  # 不避开也按尺寸挑
    assert macos._target(Window(app="QQ", width=580, height=740), avoid=["QQ"]) == "window 1"


def test_titled_window_is_found_by_title(monkeypatch):
    from cyber_worker.automation.io import macos
    from cyber_worker.automation.schema import Window

    monkeypatch.setattr(macos, "_osascript", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不用列窗口")))
    assert macos._target(Window(app="QQ", title="AIGC研究社", width=580, height=740), ()) == \
        '(first window whose name contains "AIGC研究社")'


def test_held_modifiers_from_event_flags():
    """开始录制时还按着的修饰键（⌥R 的 Option）：从系统的修饰键标志读出来。"""
    import Quartz

    from cyber_worker.automation.io.macos import held_from_flags

    assert held_from_flags(0x100) == set()  # 实机没按时读到的
    assert held_from_flags(Quartz.kCGEventFlagMaskAlternate | 0x100) == {"alt"}
    assert held_from_flags(Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskControl
                           | Quartz.kCGEventFlagMaskShift) == {"cmd", "ctrl", "shift"}


# ---- 打字：逐字粘贴绕过输入法，剪贴板原样还回去 ----

class FakeBoard:
    """假的 NSPasteboard：一个格式一份数据。"""

    def __init__(self, kinds):
        self.kinds = dict(kinds)

    def pasteboardItems(self):
        board = self

        class Item:
            def types(self):
                return list(board.kinds)

            def dataForType_(self, t):
                return board.kinds[t]
        return [Item()] if self.kinds else []

    def clearContents(self):
        self.kinds = {}

    def setString_forType_(self, s, t):
        self.kinds[t] = s

    def writeObjects_(self, items):
        for item in items:
            for t in item.types():
                self.kinds[t] = item.dataForType_(t)


def test_clipboard_is_restored_with_every_format_after_typing():
    from AppKit import NSPasteboardTypeString

    from cyber_worker.automation.io.macos import _Clipboard

    image = b"\x89PNG..."
    board = FakeBoard({"public.png": image, NSPasteboardTypeString: b"you copied this"})
    clip = _Clipboard(board)
    clip.RESTORE_AFTER = 60  # 不让定时器抢先，手动还
    clip.put("你")
    clip.put("好")
    assert board.kinds == {NSPasteboardTypeString: "好"}
    clip.restore()
    assert board.kinds["public.png"] == image and bytes(board.kinds[NSPasteboardTypeString]) == b"you copied this"
    clip._timer.cancel() if clip._timer else None


def test_typing_pastes_letters_but_presses_enter(monkeypatch):
    """字母、汉字都粘贴（不进输入法）；回车、Tab 还是真按键（在 QQ 里回车就是发送）。"""
    from cyber_worker.automation.io import macos

    io = macos.MacScreenIO.__new__(macos.MacScreenIO)
    io._pasted_at = 0.0
    put, combos, keys = [], [], []
    io._clipboard = type("C", (), {"put": lambda self, ch: put.append(ch)})()
    io.press_combo = combos.append
    monkeypatch.setattr(macos.PynputInput, "type_char", lambda self, ch: keys.append(ch))
    monkeypatch.setattr(macos, "PASTE_GAP", 0)
    for ch in "a你\n":
        io.type_char(ch)
    assert put == ["a", "你"] and combos == ["cmd+v", "cmd+v"] and keys == ["\n"]


def test_window_number_finds_the_window_by_place_and_size():
    """按窗口截图：在窗口列表里按程序 + 位置大小找出编号；露在屏幕上的优先，别的程序同样大小的不算。"""
    from cyber_worker.automation.io.base import WindowGeometry
    from cyber_worker.automation.io.macos import window_number

    def w(n, owner, x, y, ww, hh, on=True, layer=0):
        return {"kCGWindowNumber": n, "kCGWindowOwnerName": owner, "kCGWindowLayer": layer, "kCGWindowIsOnscreen": on,
                "kCGWindowBounds": {"X": x, "Y": y, "Width": ww, "Height": hh}}

    geo = WindowGeometry(484, 191, 960, 640, scale=1.0)
    infos = [w(1, "QQ", 0, 0, 1920, 30, layer=25), w(2, "Chrome", 484, 191, 960, 640),
             w(3, "QQ", 484, 191, 960, 640, on=False), w(4, "QQ", 484.5, 191, 960, 640)]
    assert window_number(infos, "QQ", geo) == 4  # 露在屏幕上的那个；差半个点也算
    assert window_number(infos[:3], "QQ", geo) == 3  # 只剩最小化 / 在别的桌面的
    assert window_number(infos[:2], "QQ", geo) == 0
    assert window_number(infos[:2], None, geo) == 2  # 不知道是哪个程序：位置大小对得上就行


def test_window_shot_must_look_like_the_window():
    import numpy as np

    from cyber_worker.automation.io.base import WindowGeometry
    from cyber_worker.automation.io.macos import usable_shot

    geo = WindowGeometry(0, 0, 960, 640, scale=1.0)
    assert usable_shot(np.full((1280, 1920, 3), 200, np.uint8), geo)  # Retina：两倍大小
    assert not usable_shot(np.zeros((640, 960, 3), np.uint8), geo)  # 一片黑
    assert not usable_shot(np.full((300, 960, 3), 200, np.uint8), geo)  # 形状不对
    assert not usable_shot(None, geo)
