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

    def localizedName(self):
        return "Google Chrome"

    def bundleURL(self):
        return None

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
    with pytest.raises(m.LiveError, match="借用户开着的这个窗口"):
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


def test_a_kept_display_keeps_the_borrowed_window_until_asked_back(monkeypatch):
    """拖进直播窗的窗口：一件事做完还留在直播窗里；说「还给我」或收起直播窗才放回去。"""
    a, (dino,), _, quit_ = borrowing(monkeypatch, "小恐龙")
    a.borrow("Chrome")
    a._now["home"] = (100.0, 200.0)
    a.drop_strays(keep_borrowed=True)
    assert a.borrowed() == ["Google Chrome"] and "AXPosition" not in dino.attrs
    assert a.return_borrowed() == ["Google Chrome"]
    assert tuple(dino.attrs["AXPosition"]) == (100.0, 200.0) and a._opened == [] and quit_ == []
    assert a.return_borrowed() == []


def test_a_mirror_the_assistant_opened_is_closed_not_put_on_your_screen(monkeypatch):
    """助手自己开的投屏：还的时候直接关掉，不搬到用户屏幕上；用户自己开的照旧放回原处。"""
    a, (dino,), _, _ = borrowing(monkeypatch, "小恐龙")
    stopped: list = []
    monkeypatch.setattr(mac_windows.mirror, "stop", stopped.append)
    a.borrow("Chrome")
    a._now["home"], a._now["own_mirror"] = (100.0, 200.0), 4321
    assert a.return_borrowed() == ["Google Chrome（投屏关了）"]
    assert stopped == [4321] and "AXPosition" not in dino.attrs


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


def test_a_helper_program_without_windows_borrows_from_the_program_it_lives_in(monkeypatch):
    """微信的「小程序」：自己没有窗口，窗口挂在微信名下；按名字找到它，再去微信的窗口里借。"""
    a, (game,), chrome, _ = borrowing(monkeypatch, "单机斗地主")
    helper = Running(41)
    monkeypatch.setattr(mac_windows, "bundle_of", lambda name: "")
    monkeypatch.setattr(mac_programs, "running_named", lambda name: [SimpleNamespace(bundleIdentifier=lambda: "weapp")])
    monkeypatch.setattr(mac_programs, "host_bundle", lambda app: "wechat")
    monkeypatch.setattr(mac_programs, "NSRunningApplication", SimpleNamespace(
        runningApplicationsWithBundleIdentifier_=lambda b: {"weapp": [helper], "wechat": [chrome]}[b]))
    real_attr = mac_ax.attr
    monkeypatch.setattr(mac_ax, "attr", lambda e, name: [] if e == "helper" else real_attr(e, name))
    monkeypatch.setattr(mac_ax.AX, "AXUIElementCreateApplication", lambda pid: "helper" if pid == 41 else "app")
    a.borrow("小程序")
    assert a._win is game and a._pid == 40


def test_the_studio_page_itself_is_never_borrowed(monkeypatch):
    """开着工作室页面的浏览器窗口：搬走了用户就看不到直播窗；只有它时不借，点名它时也不借，别的窗口照借。"""
    a, (_,), _, _ = borrowing(monkeypatch, "视频 · 赛博打工人 - Google Chrome")
    with pytest.raises(m.LiveError, match="工作室自己的页面"):
        a.borrow("Chrome")
    a, (_, dino), _, _ = borrowing(monkeypatch, "视频 · 赛博打工人 - Google Chrome", "小恐龙")
    with pytest.raises(m.LiveError, match="工作室自己的页面"):
        a.borrow("Chrome", window="赛博打工人")
    a.borrow("Chrome")
    assert a._win is dino


def test_windows_on_another_desktop_say_where_they_are(monkeypatch):
    a, _, _, _ = borrowing(monkeypatch)
    monkeypatch.setattr(mac_programs, "windows_elsewhere", lambda pids: ["新建会话 - Claude"])
    with pytest.raises(m.LiveError, match="「新建会话 - Claude」）在别的桌面上或者全屏着"):
        a.borrow("Chrome")


def following(monkeypatch, *titles):
    """借了第一个窗口、已经在虚拟屏上；搬窗口只记下来（不问系统）。"""
    a, windows, _, _ = borrowing(monkeypatch, *titles)
    monkeypatch.setattr(mac_ax, "frame_of", lambda e: (0.0, 0.0, 800.0, 600.0))
    a.borrow("Chrome", titles[0])
    moved = []

    def move_to(x, y):
        moved.append((a._win, x, y))
        a._now.setdefault("home", None)
        if a._now["home"] is None:
            a._now["home"] = (5.0, 6.0)  # 它在用户屏幕上出现的地方
        a._screen_at = a._now["at"] = (x, y)
        return (x, y, 10.0, 10.0)

    monkeypatch.setattr(a, "move_to", move_to)
    a._screen_at = a._now["at"] = (2000.0, 40.0)
    monkeypatch.setattr(a, "_arrived", lambda x: True)
    return a, windows, moved


def test_a_window_the_borrowed_program_opens_is_moved_in_and_used(monkeypatch):
    """点了「打开另一个小程序」：新窗口开在用户屏幕上，跟着搬进直播窗、接着在它上面做；用户原来别的窗口不动。"""
    a, windows, moved = following(monkeypatch, "单机斗地主", "微信")
    _, mine = windows
    windows.append(Win("斗地主大作战"))
    a._keep_on_screen()
    assert a._win is windows[2] and moved == [(windows[2], 2000.0, 40.0)]
    assert all(w is not mine for w, _, _ in moved)
    a._keep_on_screen()  # 已经跟上了：不再搬
    assert len(moved) == 1
    assert a.borrowed() == ["Google Chrome"]
    a.return_borrowed()  # 新窗口放回它出现的地方
    assert tuple(windows[2].attrs["AXPosition"]) == (5.0, 6.0) and a._opened == []


def test_a_rebuilt_borrowed_window_is_found_again_by_its_title(monkeypatch):
    """程序关掉旧窗口、重建一个同标题的（大小位置都变了，回到了用户屏幕）：认回来，再搬进直播窗。"""
    a, windows, moved = following(monkeypatch, "单机斗地主")
    old = windows[0]
    old.attrs["AXRole"] = None
    windows[:] = [Win("单机斗地主")]
    a._keep_on_screen()
    assert a._win is windows[0] and moved == [(windows[0], 2000.0, 40.0)] and len(a._opened) == 1


def test_a_borrowed_window_that_is_gone_stops_instead_of_acting_elsewhere(monkeypatch):
    a, windows, _ = following(monkeypatch, "单机斗地主")
    windows[0].attrs["AXRole"] = None
    windows.clear()
    with pytest.raises(m.LiveError, match="借来的窗口不在了"):
        a._keep_on_screen()
    assert a._win is None and a._opened == []


def test_a_window_borrowed_while_it_sat_on_the_virtual_display_goes_back_to_the_real_screen():
    """借的时候它就停在虚拟屏上（上次没放回、工作室重启过）：「原来的位置」看不见，放到主屏幕中间。"""
    from cyber_worker.flow.io.mac.app_borrowed import home_on_screen
    screens = [(0.0, 0.0, 1920.0, 1080.0)]
    assert home_on_screen((2400.0, 230.0), (960.0, 620.0), screens) == (480.0, 230.0)
    assert home_on_screen((100.0, 50.0), (960.0, 620.0), screens) == (100.0, 50.0)   # 原来就在屏上：照旧


class Mirror(Running):
    """投屏软件（scrcpy）：没有程序包，按进程名认。"""

    def localizedName(self):
        return "scrcpy"

    def bundleIdentifier(self):
        return None


def test_a_mirrored_device_is_borrowed_by_its_shown_name(monkeypatch):
    a, (screen, _bar), _, _ = borrowing(monkeypatch, "vivo Pad3", "")
    mirror = Mirror(77)
    sizes = {id(screen): (240.0, 112.0, 828.0, 1280.0), id(_bar): (1520.0, 140.0, 54.0, 506.0)}  # 旁边的小窗不借
    monkeypatch.setattr(mac_ax, "frame_of", lambda e: sizes.get(id(e), FRAME))
    monkeypatch.setattr(mac_windows, "bundle_of", lambda name: "")
    monkeypatch.setattr(mac_programs, "running_named", lambda name: [mirror] if name == "移动设备" else [])
    monkeypatch.setattr(mac_windows.adb, "one_device", lambda words: ("S1", "平板（vivo Pad3）"))
    monkeypatch.setattr(mac_windows.mirror, "serial_for_window", lambda pid, title="": "S1")
    a.borrow("移动设备")
    assert a._win is screen and a._pid == 77 and a.borrowed() == ["移动设备"]
