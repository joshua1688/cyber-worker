"""借用用户开着的窗口（MacApp.borrow）：不碰真程序，AX 全换成假的。"""

import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.flow.io import mac_live as m
from cyber_worker.flow.io.mac import app_input as mac_app_input
from cyber_worker.flow.io.mac import app_windows as mac_windows
from cyber_worker.flow.io.mac import ax as mac_ax
from cyber_worker.flow.io.mac import programs as mac_programs

FRAME = (0.0, 0.0, 10.0, 10.0)  # 假的 frame_of 对每个窗口都这么答


class Win:
    def __init__(self, title):
        self.attrs = {"AXRole": "AXWindow", "AXTitle": title}


class Running:
    """用户自己开着的程序。"""

    def __init__(self, pid):
        self.pid, self.hidden = pid, False

    def processIdentifier(self):
        return self.pid

    def hide(self):
        self.hidden = True
        return True

    def unhide(self):
        self.hidden = False
        return True


def borrowing(monkeypatch, *titles):
    """Chrome 开着，窗口标题是 titles；返回（MacApp, 窗口们, 用户的 Chrome, 被退出的程序）。"""
    windows = [Win(t) for t in titles]
    monkeypatch.setattr(mac_ax, "attr", lambda e, name: windows if e == "app" and name == "AXWindows"
                        else None if e == "app" else e.attrs.get(name))
    monkeypatch.setattr(mac_ax, "frame_of", lambda e: FRAME)
    monkeypatch.setattr(mac_windows.time, "sleep", lambda s: None)
    monkeypatch.setattr(mac_ax, "AX", SimpleNamespace(
        AXIsProcessTrusted=lambda: True, AXUIElementCreateApplication=lambda pid: "app",
        AXUIElementSetAttributeValue=lambda e, name, v: e.attrs.__setitem__(name, v) or 0,
        AXValueCreate=lambda kind, v: v, kAXValueCGPointType=1, kAXValueCGSizeType=2))
    chrome, quit_ = Running(40), []
    monkeypatch.setattr(mac_windows, "bundle_of", lambda name: "com.google.Chrome")
    monkeypatch.setattr(mac_programs, "NSRunningApplication",
                        SimpleNamespace(runningApplicationsWithBundleIdentifier_=lambda b: [chrome]))
    monkeypatch.setattr(mac_programs, "ended", lambda app: False)
    monkeypatch.setattr(mac_programs, "quit", lambda apps: quit_.extend(apps))
    return m.MacApp(capture=None), windows, chrome, quit_


def test_open_refuses_the_users_program_and_says_how_to_borrow(monkeypatch):
    a, _, _, _ = borrowing(monkeypatch, "小恐龙")
    with pytest.raises(m.LiveError, match="borrow: true"):
        a.open("Chrome")


def test_a_single_window_is_borrowed_as_is(monkeypatch):
    a, (dino,), _, _ = borrowing(monkeypatch, "小恐龙")
    a.borrow("Chrome")
    assert a._win is dino and a._pid == 40 and a._now["borrowed"] and a._opened == [a._now]


def test_several_windows_need_a_title_and_a_miss_lists_them(monkeypatch):
    a, (dino, _), _, _ = borrowing(monkeypatch, "chrome://dino – 小恐龙", "收件箱 - Gmail")
    with pytest.raises(m.LiveError, match=r"2 个窗口.*小恐龙.*Gmail"):
        a.borrow("Chrome")
    with pytest.raises(m.LiveError, match=r"没有标题带「购物」.*Gmail"):
        a.borrow("Chrome", "购物")
    a.borrow("Chrome", "DINO")  # 不分大小写
    assert a._win is dino
    a.borrow("Chrome", "dino")  # 同一个窗口再借：接着用，不记两份
    assert len(a._opened) == 1


def test_the_borrowed_window_gets_the_keyboard_and_the_users_other_windows_are_not_read(monkeypatch):
    """实测：不设当前窗口，空格进了用户的另一个窗口；读画面也读到了它，还去点它的标签页。"""
    a, (dino, mail), _, _ = borrowing(monkeypatch, "小恐龙", "Gmail")
    a.borrow("Chrome", "恐龙")
    assert dino.attrs["AXMain"] is True and "AXMain" not in mail.attrs
    assert a._windows() == [dino] and a._window_count() == 1
    dino.attrs["AXMain"], mail.attrs["AXMain"] = False, True  # 用户点了自己的 Gmail
    a._keep_on_screen()
    assert dino.attrs["AXMain"] is True


def test_windows_with_the_same_title_take_the_front_one_that_is_not_minimized(monkeypatch):
    """两个窗口都是小恐龙：标题分不开，用最前面、没缩到程序坞的那个，不报错。"""
    a, (tucked, front, back), _, _ = borrowing(monkeypatch, "chrome://dino", "chrome://dino", "chrome://dino")
    tucked.attrs["AXMinimized"] = True
    a.borrow("Chrome", "dino")
    assert a._win is front and back is not front


def test_a_borrowed_window_goes_back_home_and_the_program_stays_open(monkeypatch):
    a, (dino,), chrome, quit_ = borrowing(monkeypatch, "小恐龙")
    a.borrow("Chrome")
    a._now["home"], a._now["size"] = (100.0, 200.0), (1200.0, 900.0)
    a.drop_strays()  # 一件事做完：借来的还回去，不留到下一件
    assert tuple(dino.attrs["AXPosition"]) == (100.0, 200.0) and tuple(dino.attrs["AXSize"]) == (1200.0, 900.0)
    assert quit_ == [] and a._opened == [] and a._win is None and not chrome.hidden


def test_a_borrowed_window_is_not_hidden_when_switching_programs(monkeypatch):
    """藏程序会把用户 Chrome 的别的窗口一起藏掉。"""
    a, _, chrome, _ = borrowing(monkeypatch, "小恐龙")
    a.borrow("Chrome")
    calc = {"app": Running(2), "pid": 2, "win": None, "text_doc": False}
    a._opened.append(calc)
    a._use(calc)
    assert not chrome.hidden


def test_the_borrowed_window_is_found_by_its_frame_not_by_size(monkeypatch):
    a, _, _, _ = borrowing(monkeypatch, "小恐龙", "Gmail")
    a.borrow("Chrome", "恐龙")
    big = {"kCGWindowOwnerPID": 40, "kCGWindowLayer": 0, "kCGWindowNumber": 1,
           "kCGWindowBounds": {"X": 500.0, "Y": 500.0, "Width": 1600.0, "Height": 1000.0}}
    x, y, w, h = FRAME
    mine = {**big, "kCGWindowNumber": 2, "kCGWindowBounds": {"X": x, "Y": y, "Width": w, "Height": h}}
    monkeypatch.setattr(mac_app_input.Quartz, "CGWindowListCopyWindowInfo", lambda *_: [big, mine])
    assert a._cg_window()["kCGWindowNumber"] == 2
