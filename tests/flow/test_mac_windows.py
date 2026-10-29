"""macOS 找窗口：失败时的提示（osascript 的报错随系统语言变，按错误码说人话、说怎么办）；开着好几个窗口时挑对那个。"""

import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS")


@pytest.fixture
def osascript(monkeypatch):
    from cyber_worker.flow.io import macos

    def fail(stderr):
        monkeypatch.setattr(macos.subprocess, "run",
                            lambda *a, **k: subprocess.CompletedProcess(a, 1, "", stderr))
        return macos._osascript
    return fail


def test_app_not_open_says_open_it(osascript):
    from cyber_worker.flow.io.base import CalibrationError

    run = osascript("execution error: “System Events”遇到一个错误：不能获得“process \"QQ\"”。 (-1728)")
    with pytest.raises(CalibrationError, match="找不到 QQ 的窗口，请先打开它"):
        run("...", "QQ")


def test_no_permission_points_to_settings(osascript):
    from cyber_worker.flow.io.base import CalibrationError

    run = osascript("execution error: osascript is not allowed assistive access. (-25211)")
    with pytest.raises(CalibrationError, match="辅助功能"):
        run("...", "QQ")


def test_unknown_error_keeps_the_original_and_says_what_to_do(osascript):
    from cyber_worker.flow.io.base import CalibrationError

    run = osascript("execution error: something odd (-1)")
    with pytest.raises(CalibrationError, match=r"something odd.*再试一次"):
        run("...", "QQ")


# ---- 同一个程序开着好几个窗口：没记标题时挑对那个（和 Windows 的 pick_window 一样） ----

QQ_TWO = "1\tAIGC研究社\t580\t740\n2\tQQ\t320\t740\n3\tmissing value\t200\t40\n"


def test_window_list_is_parsed():
    from cyber_worker.flow.io.macos import parse_windows

    assert parse_windows(QQ_TWO) == [(1, "AIGC研究社", 580.0, 740.0), (2, "QQ", 320.0, 740.0), (3, "", 200.0, 40.0)]
    assert parse_windows("") == []


def test_untitled_window_skips_other_flow_windows_and_picks_closest_size(monkeypatch):
    """聊天窗口在最前：主窗口（320 宽）不能被当成聊天窗口。"""
    from cyber_worker.flow.io import macos
    from cyber_worker.flow.schema import Window

    monkeypatch.setattr(macos, "_osascript", lambda script, what=None: QQ_TWO)
    main = Window(app="QQ", width=320, height=740)
    assert macos._target(main, avoid=["AIGC研究社"]) == "window 2"
    assert macos._target(main, avoid=()) == "window 2"  # 不避开也按尺寸挑
    assert macos._target(Window(app="QQ", width=580, height=740), avoid=["QQ"]) == "window 1"


def test_titled_window_is_found_by_title(monkeypatch):
    from cyber_worker.flow.io import macos
    from cyber_worker.flow.schema import Window

    monkeypatch.setattr(macos, "_osascript", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不用列窗口")))
    assert macos._target(Window(app="QQ", title="AIGC研究社", width=580, height=740), ()) == \
        '(first window whose name contains "AIGC研究社")'


def test_held_modifiers_from_event_flags():
    """开始录制时还按着的修饰键（⌥R 的 Option）：从系统的修饰键标志读出来。"""
    import Quartz

    from cyber_worker.flow.io.macos import held_from_flags

    assert held_from_flags(0x100) == set()  # 实机没按时读到的
    assert held_from_flags(Quartz.kCGEventFlagMaskAlternate | 0x100) == {"alt"}
    assert held_from_flags(Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskControl
                           | Quartz.kCGEventFlagMaskShift) == {"cmd", "ctrl", "shift"}
