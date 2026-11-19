"""MacApp 的取舍：不碰真程序，AX 全换成假的。"""

import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.flow.io import mac_live as m


class E:
    def __init__(self, role, title="", value=None, children=(), press=0):
        self.attrs = {"AXRole": role, "AXTitle": title, "AXValue": value, "AXChildren": list(children), "AXParent": None}
        self.press = press


class Fake:
    """假的 AX：记下每一个发出去的动作。"""

    def __init__(self, monkeypatch, windows):
        self.windows, self.sent = windows, []
        monkeypatch.setattr(m, "_attr", self.attr)
        monkeypatch.setattr(m, "_rect", lambda e: (0.0, 0.0, 10.0, 10.0))
        monkeypatch.setattr(m.time, "sleep", lambda s: None)
        monkeypatch.setattr(m, "AX", SimpleNamespace(
            AXUIElementSetMessagingTimeout=lambda e, s: 0,
            AXUIElementCreateApplication=lambda pid: "app",
            AXUIElementPerformAction=self.perform,
            AXUIElementSetAttributeValue=lambda e, name, v: e.attrs.__setitem__(name, v) or 0))

    def attr(self, element, name):
        if element == "app":
            return self.windows if name == "AXWindows" else None
        return element.attrs.get(name)

    def perform(self, element, action):
        self.sent.append(action)
        return element.press


def app(monkeypatch, *controls, ios=False):
    window = E("AXWindow", children=controls)
    fake = Fake(monkeypatch, [window])
    a = m.MacApp(None)
    a._win, a._pid = window, 1
    a._now = {"ios": ios}
    a._keep_on_screen = lambda: None
    a._click_in_window = lambda *_a, **_k: fake.sent.append("点击") or True
    a._while_front = lambda act: (fake.sent.append("到前台"), act())
    return a, fake


def test_pressed_but_nothing_visible_is_not_pressed_again(monkeypatch):
    a, fake = app(monkeypatch, E("AXButton", "发送"))
    a.elements()
    a.click("e1")
    assert fake.sent == ["AXPress"]


def test_only_a_deliberate_second_click_goes_to_the_front(monkeypatch):
    a, fake = app(monkeypatch, E("AXButton", "发送"))
    a.elements()
    a.click("e1")
    a.click("e1")
    assert fake.sent == ["AXPress", "到前台", "点击"]


def test_ios_apps_keep_their_fallback(monkeypatch):
    """时钟这类程序说按了却没反应。"""
    a, fake = app(monkeypatch, E("AXButton", "开始"), ios=True)
    a.elements()
    a.click("e1")
    assert fake.sent == ["AXPress", "点击", "到前台", "点击"]


def test_no_answer_from_the_program_counts_as_maybe_pressed(monkeypatch):
    """弹出要等的对话框时 AXPress 不答复，但已经按了：再点就是两下。"""
    a, fake = app(monkeypatch, E("AXButton", "删除", press=m.AX_BUSY), ios=True)
    a.elements()
    a.click("e1")
    assert fake.sent == ["AXPress"]


def test_press_that_truly_failed_tries_a_real_click(monkeypatch):
    a, fake = app(monkeypatch, E("AXButton", "画的按钮", press=-25206))
    a.elements()
    a.click("e1")
    assert fake.sent == ["AXPress", "点击"]


def test_checkbox_state_is_shown_so_a_toggle_counts_as_a_change(monkeypatch):
    box = E("AXCheckBox", "开启通知", value=0)
    a, fake = app(monkeypatch, box)
    assert a.elements() == [("e1", f"开启通知{m.TOGGLE_OFF}")]

    def perform(element, action):
        fake.sent.append(action)
        element.attrs["AXValue"] = 1
        return 0

    m.AX.AXUIElementPerformAction = perform
    a.click("e1")
    assert fake.sent == ["AXPress"]
    assert a.elements() == [("e1", f"开启通知{m.TOGGLE_ON}")]


def test_enter_with_no_visible_result_is_not_sent_again(monkeypatch):
    a, fake = app(monkeypatch, E("AXButton", "发送"))
    posted = []
    monkeypatch.setattr(m.Quartz, "CGEventPostToPid", lambda pid, e: posted.append("键"))
    a.press_key("enter")
    assert len(posted) == 2  # 按下 + 抬起，只有一次
    a.press_key("Enter")  # 模型看过画面还要再来：到前台
    assert fake.sent == ["到前台"]


def test_refs_stay_with_their_control_when_the_screen_changes(monkeypatch):
    cancel, send = E("AXButton", "取消"), E("AXButton", "发送")
    a, _ = app(monkeypatch, cancel, send)
    assert a.elements() == [("e1", "取消"), ("e2", "发送")]
    a._win.attrs["AXChildren"] = [E("AXButton", "弹窗"), cancel, send]
    assert a.elements() == [("e3", "弹窗"), ("e1", "取消"), ("e2", "发送")]
    a._win.attrs["AXChildren"] = [cancel]
    assert a.elements() == [("e1", "取消")]
    with pytest.raises(m.LiveError):
        a.click("e2")  # 不在了就报错，编号也不会给别人


def test_too_many_controls_keeps_dialog_and_buttons_and_says_so(monkeypatch):
    texts = [E("AXStaticText", f"字{i}") for i in range(m.MAX_ELEMENTS + 5)]
    sheet = E("AXSheet", children=[E("AXButton", "确定")])
    a, _ = app(monkeypatch, *texts, E("AXButton", "保存"), sheet)
    shown = [t for _, t in a.elements()]
    assert "确定" in shown and "保存" in shown
    assert len(shown) == m.MAX_ELEMENTS
    assert "7 项" in a.screen_note()
    assert shown[-2:] == ["保存", "确定"]  # 显示时还是屏幕顺序


def test_focused_control_is_always_listed(monkeypatch):
    field = E("AXTextField", value="草稿")
    a, fake = app(monkeypatch, *[E("AXButton", f"按钮{i}") for i in range(m.MAX_ELEMENTS + 5)], field)
    plain = fake.attr
    monkeypatch.setattr(m, "_attr", lambda e, name: field if e == "app" and name == "AXFocusedUIElement" else plain(e, name))
    assert any("草稿" in t for _, t in a.elements())


def test_find_brings_a_hidden_control_into_the_list(monkeypatch):
    a, _ = app(monkeypatch, *[E("AXButton", f"按钮{i}") for i in range(m.MAX_ELEMENTS + 5)])
    assert "按钮84" not in [t for _, t in a.elements()]
    assert a.find("按钮84") == 1
    assert "按钮84" in [t for _, t in a.elements()]
    assert a.find("没有这个") == 0


def test_walk_stops_at_its_budget_and_says_so(monkeypatch):
    monkeypatch.setattr(m, "WALK_NODES", 3)
    a, _ = app(monkeypatch, *[E("AXButton", f"按钮{i}") for i in range(9)])
    assert len(a.elements()) == 2
    assert "没读完" in a.screen_note()


def test_read_back_tolerates_formatting_but_not_other_text(monkeypatch):
    field = E("AXTextField", value="138 0013")
    a, _ = app(monkeypatch, field)
    a._input = field
    monkeypatch.setattr(m, "READ_BACK_WAIT", -1)
    assert a.read_back("1380013") is None
    assert a.read_back("你好") == "138 0013"


def test_menu_items_are_listed_first_but_closed_submenus_are_not(monkeypatch):
    closed = E("AXMenu", children=[E("AXMenuItem", "宋体")])
    menu = E("AXMenu", children=[E("AXMenuItem", "拷贝"), E("AXMenuItem", "字体", children=[closed])])
    a, _ = app(monkeypatch, *[E("AXButton", f"按钮{i}") for i in range(m.MAX_ELEMENTS)], menu)
    shown = [t for _, t in a.elements()]
    assert "拷贝" in shown and "字体" in shown and "宋体" not in shown


def test_confirm_that_does_nothing_lets_a_second_enter_be_a_real_key(monkeypatch):
    """程序说 AXConfirm 成功了但什么也没发生：第二次按回车不能还是它。"""
    field = E("AXTextField", value="字")
    a, fake = app(monkeypatch, field)
    a._input = field
    a.press_key("enter")
    assert fake.sent == ["AXConfirm"]
    a.press_key("enter")
    assert fake.sent == ["AXConfirm", "到前台"]


def test_chinese_program_names_are_found_from_the_bundle(tmp_path):
    import plistlib

    from cyber_worker.flow.io.mac_live import _bundle_by_chinese_name

    res = tmp_path / "Font Book.app/Contents/Resources"
    res.mkdir(parents=True)
    names = {"zh_CN": {"CFBundleDisplayName": "字体册"}, "en": {"CFBundleName": "Font Book"}}
    (res / "InfoPlist.loctable").write_bytes(plistlib.dumps(names))
    (res.parent / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.apple.FontBook"}))
    assert _bundle_by_chinese_name("字体册", (str(tmp_path),)) == "com.apple.FontBook"
    assert _bundle_by_chinese_name("没有这个", (str(tmp_path),)) == ""


def test_tapping_stops_when_a_window_pops_up(monkeypatch):
    a, _ = app(monkeypatch, E("AXButton", "开始"))
    a.elements()
    counts = iter([1, 1, 1, 2])
    monkeypatch.setattr(a, "_window_count", lambda: next(counts))
    posted = []
    monkeypatch.setattr(m.Quartz, "CGEventPostToPid", lambda pid, event: posted.append(event), raising=False)
    a.tap("right")  # 按完记下 1 个窗口
    a.tap("right")  # 还是 1 个，按完再记
    assert len(posted) == 4
    with pytest.raises(m.LiveError, match="窗口变了"):
        a.tap("right")
    assert len(posted) == 4  # 弹窗以后没再按


def test_a_locked_screen_says_so(monkeypatch):
    a, _ = app(monkeypatch, E("AXButton", "开始"))
    monkeypatch.setattr(a, "_arrived", lambda x: False)
    monkeypatch.setattr(a, "_move_while_active", lambda *_: False)
    monkeypatch.setattr(m, "_screen_locked", lambda: True)
    monkeypatch.setattr(m.AX, "AXValueCreate", lambda *_: 0, raising=False)
    monkeypatch.setattr(m.AX, "kAXValueCGPointType", 1, raising=False)
    with pytest.raises(m.LiveError, match="屏幕锁着"):
        a.move_to(0, 0)


def test_a_dialog_in_front_is_not_the_main_window(monkeypatch):
    a, _ = app(monkeypatch, E("AXButton", "继续"))
    def box(x, w, h):
        return {"kCGWindowOwnerPID": 1, "kCGWindowLayer": 0, "kCGWindowBounds": {"X": x, "Y": 0, "Width": w, "Height": h}}

    listed = [box(900, 300, 150), box(700, 700, 500)]  # 系统按从前到后列
    monkeypatch.setattr(m.Quartz, "CGWindowListCopyWindowInfo", lambda *_: listed, raising=False)
    assert a._real_rect()[0] == 700


def scroller(monkeypatch, changes):
    a, fake = app(monkeypatch, E("AXButton", "开始"))
    left = iter(changes)
    a._changed = lambda before: next(left)
    a._post_key = lambda key: fake.sent.append(key)
    a.scroll_at = lambda *_: fake.sent.append("滚轮")
    return a, fake


def test_scroll_tries_the_page_key_first(monkeypatch):
    a, fake = scroller(monkeypatch, [True])
    a.scroll("down")
    assert fake.sent == ["PageDown"]


def test_scroll_falls_back_to_the_wheel_then_to_the_front_only_when_asked_again(monkeypatch):
    a, fake = scroller(monkeypatch, [False, False])
    a.scroll("down")
    assert fake.sent == ["PageDown", "滚轮"]
    a.scroll("down")
    assert fake.sent == ["PageDown", "滚轮", "到前台", "滚轮"]


def test_scroll_gives_focus_to_the_block_it_should_move(monkeypatch):
    a, fake = scroller(monkeypatch, [True])
    text, pane = E("AXStaticText", "第3条消息"), E("AXGroup", "聊天记录")
    text.attrs["AXParent"] = pane
    def set_attr(element, name, value):
        if element is pane:
            pane.attrs[name] = value
            return 0
        return -25205  # 一段字接不住焦点
    monkeypatch.setattr(m.AX, "AXUIElementSetAttributeValue", set_attr)
    a._element = lambda ref: text
    a.scroll("down", ref="e1")
    assert pane.attrs.get("AXFocused") is True and fake.sent == ["PageDown"]



def test_a_table_is_not_listed_twice_by_columns(monkeypatch):
    cell = E("AXStaticText", value="苹果")
    table = E("AXTable", children=(E("AXRow", children=(cell,)), E("AXColumn", children=(E("AXStaticText", value="苹果"),))))
    a, _ = app(monkeypatch, table)
    assert [t for _, t in a.elements()] == ["苹果"]


def test_a_long_block_of_text_is_not_cut_at_the_button_limit(monkeypatch):
    board = "第0行 口口口口口口口口 " * 7 + "第7行 口口口口口口果口"
    a, _ = app(monkeypatch, E("AXStaticText", value=board), E("AXButton", "很长" * 50))
    texts = [t for _, t in a.elements()]
    assert texts[0].endswith("果口") and texts[1].endswith("…（没显示完）") and len(texts[1]) < 80


@pytest.mark.parametrize(("key", "code"), [
    ("a", 0), ("v", 9), ("b", 11), ("r", 15), ("t", 17), ("1", 18), ("5", 23), ("0", 29), ("o", 31), ("p", 35),
    ("cmd+w", 13), ("Up", 126)])
def test_keys_have_the_real_macos_key_codes(key, code):
    assert m.key_event(key)[0] == code



def test_items_of_one_entry_are_grouped_by_layout(monkeypatch):
    rows = {"a": (0, 0, 40, 17), "b": (0, 18, 200, 17), "c": (0, 37, 20, 19), "d": (30, 37, 20, 19), "e": (0, 80, 40, 17)}
    monkeypatch.setattr(m, "_rect", lambda e: rows[e])
    monkeypatch.setattr(m, "_attr", lambda e, name: None)
    groups = m._group({k: k for k in rows})
    assert groups == {"a": 1, "b": 1, "c": 1, "d": 1, "e": 2}


def test_cut_read_is_not_a_change():
    """读到一半被截断：多读到 / 少读到几条不算画面变了，读到的那段里真变了才算。"""
    whole = m._Look(["a", "b", "c"])
    cut = m._Look(["a", "b"])
    cut.whole = False
    assert not m.differs(whole, cut) and not m.differs(cut, whole)
    moved = m._Look(["a", "x"])
    moved.whole = False
    assert m.differs(whole, moved)
    assert m.differs(whole, m._Look(["a", "b"]))  # 两次都读全了，少了一条就是变了


def test_a_program_you_closed_is_forgotten_instead_of_moved(monkeypatch):
    a, _ = app(monkeypatch, E("AXButton", "1"))
    gone = SimpleNamespace(isTerminated=lambda: True)
    a._now = {"app": gone, "bundle": "com.apple.calculator"}
    a._opened = [a._now]
    a._launched = {"com.apple.calculator"}
    a._keep_on_screen = lambda: (_ for _ in ()).throw(AssertionError("不该去搬已经关掉的窗口"))
    assert a.elements() == []   # 画面当成空的：模型会重新打开它
    assert a._opened == [] and a._win is None and not a._launched


def test_programs_that_never_showed_a_window_are_quit_by_pid(monkeypatch, tmp_path):
    a = m.MacApp(capture=None)
    monkeypatch.setattr(m, "LEDGER", tmp_path / "ledger.json")

    class R:
        def __init__(self, pid):
            self.pid = pid

        def processIdentifier(self):
            return self.pid

    running = [R(5), R(6)]  # 6 是你自己开的同一个程序
    monkeypatch.setattr(m, "NSRunningApplication", SimpleNamespace(runningApplicationsWithBundleIdentifier_=lambda b: running))
    quit_ = []
    monkeypatch.setattr(m, "_quit", lambda apps: quit_.extend(x.pid for x in apps))
    a._launched.add("b")
    a._note_started("b", running[:1])
    assert m._ledger() == [{"bundle": "b", "pid": 5}]
    a.drop_strays()
    assert quit_ == [5] and m._ledger() == [] and "b" not in a._launched


def test_only_the_program_in_use_shows_on_the_virtual_display():
    class A:
        def __init__(self):
            self.hidden = False

        def hide(self):
            self.hidden = True

        def unhide(self):
            self.hidden = False

    a = m.MacApp(capture=None)
    game, calc = ({"app": A(), "pid": n, "win": None, "text_doc": False} for n in (1, 2))
    a._opened = [game, calc]
    m._ended, ended = (lambda app: False), m._ended
    try:
        a._use(calc)
        assert game["app"].hidden and not calc["app"].hidden  # 新开的不叠在旧的上面
        a._use(game)
        assert calc["app"].hidden and not game["app"].hidden  # 切回去又露出来
    finally:
        m._ended = ended


def test_window_share_follows_its_display_when_displays_are_rearranged():
    import numpy as np

    from cyber_worker.flow.io.mac_live import _WindowShare

    got = []
    writer = type("W", (), {"write": lambda self, part: got.append(part.copy())})()
    origin = {"x": 0.0}
    share = _WindowShare(writer, lambda: (origin["x"], 0.0, 100.0), (10.0, 10.0, 20.0, 20.0))
    frame = np.zeros((100, 100, 3), np.uint8)
    frame[10:30, 10:30] = 255                       # 窗口那一块（这块屏自己的坐标）
    share(frame)
    origin["x"] = 1920.0                            # 别的帮手开了新屏：这块屏被系统挪到右边，窗口全局坐标跟着变
    share.rect = (1930.0, 10.0, 20.0, 20.0)
    share(frame)
    assert len(got) == 2 and all(part.min() == 255 for part in got)
