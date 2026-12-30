"""MacApp 的取舍：不碰真程序，AX 全换成假的。"""

import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from mac_fakes import E, app

from cyber_worker.automation.io import mac_live as m
from cyber_worker.automation.io.mac import app_input as mac_app_input
from cyber_worker.automation.io.mac import ax as mac_ax
from cyber_worker.automation.io.mac import programs as mac_programs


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

    mac_ax.AX.AXUIElementPerformAction = perform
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


def test_read_back_tolerates_formatting_but_not_other_text(monkeypatch):
    field = E("AXTextField", value="138 0013")
    a, _ = app(monkeypatch, field)
    a._input = field
    monkeypatch.setattr(mac_app_input, "READ_BACK_WAIT", -1)
    assert a.read_back("1380013") is None
    assert a.read_back("你好") == "138 0013"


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

    from cyber_worker.automation.io.mac_live import bundle_by_chinese_name

    res = tmp_path / "Font Book.app/Contents/Resources"
    res.mkdir(parents=True)
    names = {"zh_CN": {"CFBundleDisplayName": "字体册"}, "en": {"CFBundleName": "Font Book"}}
    (res / "InfoPlist.loctable").write_bytes(plistlib.dumps(names))
    (res.parent / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.apple.FontBook"}))
    assert bundle_by_chinese_name("字体册", (str(tmp_path),)) == "com.apple.FontBook"
    assert bundle_by_chinese_name("没有这个", (str(tmp_path),)) == ""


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
    monkeypatch.setattr(mac_programs, "screen_locked", lambda: True)
    monkeypatch.setattr(mac_ax.AX, "AXValueCreate", lambda *_: 0, raising=False)
    monkeypatch.setattr(mac_ax.AX, "kAXValueCGPointType", 1, raising=False)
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
    a._changed = lambda before, look=None: next(left)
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
    monkeypatch.setattr(mac_ax.AX, "AXUIElementSetAttributeValue", set_attr)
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
    monkeypatch.setattr(mac_ax, "frame_of", lambda e: rows[e])
    monkeypatch.setattr(mac_ax, "attr", lambda e, name: None)
    groups = m.group({k: k for k in rows})
    assert groups == {"a": 1, "b": 1, "c": 1, "d": 1, "e": 2}


def test_cut_read_is_not_a_change():
    """读到一半被截断：多读到 / 少读到几条不算画面变了，读到的那段里真变了才算。"""
    whole = m.Look(["a", "b", "c"])
    cut = m.Look(["a", "b"])
    cut.whole = False
    assert not m.differs(whole, cut) and not m.differs(cut, whole)
    moved = m.Look(["a", "x"])
    moved.whole = False
    assert m.differs(whole, moved)
    assert m.differs(whole, m.Look(["a", "b"]))  # 两次都读全了，少了一条就是变了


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
    monkeypatch.setattr(mac_programs, "LEDGER", tmp_path / "ledger.json")

    class R:
        def __init__(self, pid):
            self.pid = pid

        def processIdentifier(self):
            return self.pid

    running = [R(5), R(6)]  # 6 是你自己开的同一个程序
    monkeypatch.setattr(mac_programs, "NSRunningApplication",
                        SimpleNamespace(runningApplicationsWithBundleIdentifier_=lambda b: running))
    quit_ = []
    monkeypatch.setattr(mac_programs, "quit", lambda apps: quit_.extend(x.pid for x in apps))
    a._launched.add("b")
    a._note_started("b", running[:1])
    assert m.ledger() == [{"bundle": "b", "pid": 5}]
    a.drop_strays()
    assert quit_ == [5] and m.ledger() == [] and "b" not in a._launched


def test_only_the_program_in_use_shows_on_the_virtual_display():
    class A:
        def __init__(self):
            self.hidden = False

        def hide(self):
            self.hidden = True
            return True

        def unhide(self):
            self.hidden = False
            return True

    a = m.MacApp(capture=None)
    game, calc = ({"app": A(), "pid": n, "win": None, "text_doc": False} for n in (1, 2))
    a._opened = [game, calc]
    mac_programs.ended, ended = (lambda app: False), mac_programs.ended
    try:
        a._use(calc)
        assert game["app"].hidden and not calc["app"].hidden  # 新开的不叠在旧的上面
        a._use(game)
        assert calc["app"].hidden and not game["app"].hidden  # 切回去又露出来
    finally:
        mac_programs.ended = ended


def test_a_program_that_refuses_hide_is_hidden_through_accessibility(monkeypatch):
    class Accessory:  # 不在程序坞里的程序：hide / unhide 都不理
        def hide(self):
            return False

        def unhide(self):
            return False

        def processIdentifier(self):
            return 7

    wrote = []
    monkeypatch.setattr(mac_ax.AX, "AXUIElementCreateApplication", lambda pid: f"app{pid}")
    monkeypatch.setattr(mac_ax.AX, "AXUIElementSetAttributeValue", lambda el, name, v: wrote.append((el, name, v)))
    m.hidden(Accessory(), True)
    m.hidden(Accessory(), False)
    assert wrote == [("app7", "AXHidden", True), ("app7", "AXHidden", False)]


def test_window_share_follows_its_display_when_displays_are_rearranged():
    import numpy as np

    from cyber_worker.automation.io.mac_live import WindowShare

    got = []
    writer = type("W", (), {"write": lambda self, part: got.append(part.copy())})()
    origin = {"x": 0.0}
    share = WindowShare(writer, lambda: (origin["x"], 0.0, 100.0), (10.0, 10.0, 20.0, 20.0))
    frame = np.zeros((100, 100, 3), np.uint8)
    frame[10:30, 10:30] = 255                       # 窗口那一块（这块屏自己的坐标）
    share(frame)
    origin["x"] = 1920.0                            # 别的帮手开了新屏：这块屏被系统挪到右边，窗口全局坐标跟着变
    share.rect = (1930.0, 10.0, 20.0, 20.0)
    share(frame)
    assert len(got) == 2 and all(part.min() == 255 for part in got)


def test_web_pages_open_in_the_assistants_own_browser_when_it_is_built(tmp_path):
    from cyber_worker.automation.io import mac_live
    try:
        mac_live.use_browser(None)                                       # 没编好：退回 Safari
        assert mac_live.browser() == (mac_live.SAFARI, None)
        app = tmp_path / "浏览器.app"
        mac_live.use_browser(app)                                        # 路径有了但还没编出来：还是 Safari
        assert mac_live.browser() == (mac_live.SAFARI, None)
        (app / "Contents/MacOS").mkdir(parents=True)
        assert mac_live.browser() == (mac_live.OWN_BROWSER, app)
    finally:
        mac_live.use_browser(None)


def typing_box(monkeypatch, text, picked):
    box = E("AXTextField", value=text)
    box.attrs["AXSelectedTextRange"] = picked
    a, _fake = app(monkeypatch, box)
    fake_ax = mac_ax.AX
    fake_ax.kAXValueCFRangeType = 4
    fake_ax.AXValueCreate = lambda kind, v: v
    fake_ax.AXValueGetValue = lambda v, kind, _: (True, v)
    a._input = box
    return a, box


def test_typing_replaces_what_is_selected(monkeypatch):
    """全选之后打字：新字替换旧字，不接在后面。"""
    a, box = typing_box(monkeypatch, "406o", (0, 4))
    for ch in "0953":
        a.type_char(ch)
    assert box.attrs["AXValue"] == "0953"


def test_typing_into_a_middle_selection_keeps_going_there(monkeypatch):
    a, box = typing_box(monkeypatch, "张三丰来了", (1, 2))
    a.type_char("小")
    assert box.attrs["AXValue"] == "张小来了"
    a.type_char("明")
    assert box.attrs["AXValue"] == "张小明来了"


def test_typing_without_selection_appends(monkeypatch):
    a, box = typing_box(monkeypatch, "你好", (2, 0))
    a.type_char("呀")
    assert box.attrs["AXValue"] == "你好呀"


def test_selection_counts_emoji_as_two(monkeypatch):
    a, box = typing_box(monkeypatch, "😀ab", (2, 1))  # 😀 占两格，选中的是 a
    a.type_char("x")
    assert box.attrs["AXValue"] == "😀xb"


def test_caret_after_emoji_is_put_back_in_utf16(monkeypatch):
    a, box = typing_box(monkeypatch, "😀abc", (2, 1))
    a.type_char("x")
    assert box.attrs["AXSelectedTextRange"] == (3, 0)
    a.type_char("y")
    assert box.attrs["AXValue"] == "😀xybc"


class Box(E):
    def __init__(self, role, rect, subrole=None, children=(), value=None):
        super().__init__(role, value=value, children=children)
        self.attrs["AXSubrole"], self.box = subrole, rect
        for c in children:
            c.attrs["AXParent"] = self


def web_window(monkeypatch, *content, page_h=3000.0):
    page = Box("AXWebArea", (0.0, 100.0, 1000.0, page_h), children=content)
    page.attrs.update(AXURL="https://example.com/a", AXLoaded=True)
    bar = E("AXScrollBar", value=0.0)
    scroller = Box("AXScrollArea", (0.0, 100.0, 1000.0, 600.0), children=(page,))
    scroller.attrs["AXVerticalScrollBar"] = bar
    bar.attrs["AXParent"] = scroller
    a, fake = app(monkeypatch, scroller)
    monkeypatch.setattr(mac_ax, "frame_of", lambda e: getattr(e, "box", None))
    fake_ax = mac_ax.AX
    fake_ax.AXUIElementPerformAction = lambda e, act: fake.sent.append((act, e)) or 0
    return a, fake, bar


def test_page_jumps_to_the_main_content_below_the_ads(monkeypatch):
    main = Box("AXGroup", (0.0, 900.0, 1000.0, 2000.0), "AXLandmarkMain")
    a, _fake, bar = web_window(monkeypatch, Box("AXGroup", (0.0, 100.0, 1000.0, 800.0)), main)
    a._to_content(None)
    assert bar.attrs["AXValue"] == pytest.approx((800 - 16) / 2400)


def test_page_stays_when_the_content_is_already_near_the_top(monkeypatch):
    main = Box("AXGroup", (0.0, 250.0, 1000.0, 2000.0), "AXLandmarkMain")
    a, _fake, bar = web_window(monkeypatch, main)
    a._to_content(None)
    assert bar.attrs["AXValue"] == 0.0


def test_without_a_main_area_the_top_heading_marks_the_content(monkeypatch):
    small = Box("AXHeading", (0.0, 500.0, 100.0, 20.0), value=3)
    title = Box("AXHeading", (0.0, 1100.0, 100.0, 30.0), value=2)
    a, _fake, bar = web_window(monkeypatch, small, title)
    a._to_content(None)
    assert bar.attrs["AXValue"] == pytest.approx((1000 - 16) / 2400)


def test_reveal_scrolls_only_what_is_out_of_view(monkeypatch):
    shown = Box("AXButton", (10.0, 200.0, 50.0, 20.0))
    below = Box("AXButton", (10.0, 1500.0, 50.0, 20.0))
    a, fake, _bar = web_window(monkeypatch, shown, below)
    a._seen = {"e1": shown, "e2": below}
    a.reveal("e1")
    assert fake.sent == []
    a.reveal("e2")
    assert fake.sent == [("AXScrollToVisible", below)]


def test_scroll_to_the_end_sets_the_bar_and_follows_new_content(monkeypatch):
    """滚到底又加载出新的一批：接着到底，直到不再变长。"""
    a, _fake, bar = web_window(monkeypatch, Box("AXButton", (10.0, 200.0, 50.0, 20.0)))
    page = a._win.attrs["AXChildren"][0].attrs["AXChildren"][0]
    grows = iter([4000.0, 4000.0, 4000.0])

    def set_value(e, name, v):
        e.attrs[name] = v
        if e is bar:
            page.box = (0.0, 100.0, 1000.0, next(grows))
        return 0

    mac_ax.AX.AXUIElementSetAttributeValue = set_value
    assert a.scroll_edge("down") is True
    assert bar.attrs["AXValue"] == 1.0
    assert page.box[3] == 4000.0
    assert a.scroll_edge("up") is True and bar.attrs["AXValue"] == 0.0


def test_every_new_page_jumps_to_its_content_once(monkeypatch):
    """按回车、提交表单进的新网页也跳到正文；同一个网页滚过以后不拉回去。"""
    main = Box("AXGroup", (0.0, 900.0, 1000.0, 2000.0), "AXLandmarkMain")
    a, _fake, bar = web_window(monkeypatch, main)
    a._now = {"bundle": m.OWN_BROWSER, "ios": False}
    a._new_page()
    assert bar.attrs["AXValue"] == pytest.approx((800 - 16) / 2400)
    bar.attrs["AXValue"] = 0.5  # 模型自己滚过
    a._new_page()
    assert bar.attrs["AXValue"] == 0.5
    page = a._win.attrs["AXChildren"][0].attrs["AXChildren"][0]
    page.attrs["AXURL"] = "https://example.com/search?wd=1"  # 进了另一个网页
    bar.attrs["AXValue"] = 0.0
    a._new_page()
    assert bar.attrs["AXValue"] == pytest.approx((800 - 16) / 2400)


def test_only_what_is_on_screen_is_listed_and_the_rest_is_mentioned(monkeypatch):
    """长网页滚到哪，模型看到的就是哪；画面外有内容要说出来。"""
    top = Box("AXLink", (10.0, 40.0, 50.0, 20.0))
    top.attrs["AXTitle"] = "第01集"
    shown = Box("AXLink", (10.0, 300.0, 50.0, 20.0))
    shown.attrs["AXTitle"] = "第30集"
    last = Box("AXLink", (10.0, 2900.0, 50.0, 20.0))
    last.attrs["AXTitle"] = "第1180集"
    a, _fake, _bar = web_window(monkeypatch, top, shown, last)
    a._gone = lambda: False
    assert [t for _, t in a.elements()] == ["第30集"]
    note = a.screen_note()
    assert "上面和下面还有内容" in note and "edge" in note
    assert a.find("第1180集") == 1  # 按字找的是整页
    assert "第1180集" in [t for _, t in a.elements()]


def test_a_flat_box_whose_content_spills_out_is_still_read(monkeypatch):
    """网页里高度很小、内容溢出到外面的容器：它自己在画面外，里面的结果在画面里，要读到。"""
    row = Box("AXLink", (10.0, 300.0, 200.0, 20.0))
    row.attrs["AXTitle"] = "海贼王 [更新第1180集]"
    flat = Box("AXGroup", (0.0, 80.0, 1000.0, 10.0), children=(row,))
    gone = Box("AXLink", (10.0, 2000.0, 50.0, 20.0))
    gone.attrs["AXTitle"] = "下一页"
    a, _fake, _bar = web_window(monkeypatch, flat, Box("AXGroup", (0.0, 1990.0, 1000.0, 40.0), children=(gone,)))
    a._gone = lambda: False
    assert [t for _, t in a.elements()] == ["海贼王 [更新第1180集]"]


def test_scroll_to_a_place_sets_the_bar(monkeypatch):
    """模型按顺序估出要的在哪（第 537 / 1180 集），一下滚过去。"""
    a, _fake, bar = web_window(monkeypatch, Box("AXButton", (10.0, 200.0, 50.0, 20.0)))
    assert a.scroll_to("down", 0.45) is True
    assert bar.attrs["AXValue"] == 0.45


def test_a_box_from_the_previous_page_is_forgotten(monkeypatch):
    """上一页点过的输入框换页后没了：当没点过，画面上只有一个框就用它。"""
    old, new = E("AXTextField", value="海贼王"), E("AXTextField", value="")
    a, _fake = app(monkeypatch, new)
    old.attrs["AXRole"] = None  # 已经不在了：读不到角色
    a._input = old
    a.type_char("6")
    assert new.attrs["AXValue"] == "6"


def test_select_option_picks_by_name_and_lists_choices_when_missing(monkeypatch):
    box = E("AXPopUpButton", "城市")
    a, fake = app(monkeypatch, box)
    a._seen = {"e1": box}
    a.reveal = lambda ref: None
    items = [E("AXMenuItem", t) for t in ("北京", "上海", "广州")]
    a._menu_items = lambda: items
    keys = []
    a._post_key = keys.append
    assert a.select_option("e1", "广州") == "广州"
    assert fake.sent == ["AXPress", "AXPress"]
    with pytest.raises(m.LiveError, match="北京、上海、广州"):
        a.select_option("e1", "深圳")
    assert keys == ["Escape"]  # 没选上就把展开的收起来
    assert a.dropdown_options("e1") == ["北京", "上海", "广州"]


def test_hold_key_presses_then_releases_after_the_time(monkeypatch):
    a, _fake = app(monkeypatch)
    posted, slept = [], []
    monkeypatch.setattr(m.Quartz, "CGEventCreateKeyboardEvent", lambda _s, code, down: (code, down))
    monkeypatch.setattr(m.Quartz, "CGEventSetFlags", lambda e, f: None)
    monkeypatch.setattr(m.Quartz, "CGEventPostToPid", lambda pid, e: posted.append(e))
    monkeypatch.setattr(m.time, "sleep", slept.append)
    a.hold_key("Right", 2)
    assert [d for _, d in posted] == [True, False] and slept == [2]


def test_find_by_pattern_returns_every_match_once_in_page_order(monkeypatch):
    """一次找出 700–800 集：整个窗口找，链接和它里面的字只算一次。"""
    rows = []
    for n in (699, 700, 750, 800, 801):  # 网页里链接的字是它里面的一段 AXStaticText
        inner = E("AXStaticText", value=f"第{n}集$https://v/{n}.m3u8")
        link = E("AXLink", f"第{n}集$https://v/{n}.m3u8", children=(inner,))
        inner.attrs["AXParent"] = link
        rows.append(link)
    a, _fake = app(monkeypatch, *rows)
    assert a.find("", r"第(7\d\d|800)集") == 3
    assert a.found() == ["第700集$https://v/700.m3u8", "第750集$https://v/750.m3u8", "第800集$https://v/800.m3u8"]


def test_find_keeps_long_links_whole(monkeypatch):
    """链接比按钮的字长：找到的要整条交回，不能截在 60 个字。"""
    url = "第700集$https://v5.wsyzym3u8.com/202310/14/HKgvuNcYrP1/video/index.m3u8"
    a, _fake = app(monkeypatch, E("AXLink", url))
    assert a.find("", r"第700集") == 1 and a.found() == [url]


def test_find_like_a_locator_by_role_exact_and_within(monkeypatch):
    """像 Playwright 的定位器：只找某一类、一字不差、只在某一块里找；找到的带编号能直接点。"""
    nav = E("AXGroup", children=(E("AXLink", "第7集"), E("AXStaticText", value="第7集 预告")))
    episodes = E("AXGroup", children=(E("AXStaticText", value="剧集列表"), E("AXLink", "第7集"), E("AXLink", "第17集")))
    for g in (nav, episodes):
        for c in g.attrs["AXChildren"]:
            c.attrs["AXParent"] = g
    a, _fake = app(monkeypatch, nav, episodes)
    assert a.find("第7集") == 3  # 包含就算：页头、列表两个「第7集」各算一处，「第7集 预告」也算；「第17集」不含
    assert a.find("第7集", exact=True) == 2
    assert a.find("第7集", role="text") == 1
    assert a.find("第7集", within="剧集列表") == 1
    ref, text = a.found_items()[0]
    assert text == "第7集" and a._element(ref) is episodes.attrs["AXChildren"][1]
    with pytest.raises(m.LiveError, match="role 只能是"):
        a.find("x", role="heading")


def test_quote_span_finds_the_sentence_even_when_spaces_differ():
    assert m.quote_span("张三：质量差，别买", "质量差") == (3, 3)
    assert m.quote_span("hello   big\nworld", "big world") == (8, 9)  # 原文里空白不一样：按原文的位置
    assert m.quote_span("😀质量差", "质量差") == (2, 3)  # 位置按 UTF-16 数
    # 模型抄的原句标点、全角半角不一样，或者改了几个字：只比字和数字，再取连着对得上的最长一段
    assert m.quote_span("他说“这个真的不行...”然后走了", '他说"这个真的不行…"') == (0, 9)  # 涂到最后一个字
    text = "楼主：这家店的质量真的很差，用了两天就坏了"
    at, n = m.quote_span(text, "这家店的质量真的很差，用了两天就坏掉了")
    assert text[at:at + n] == "这家店的质量真的很差，用了两天就坏"
    assert m.quote_span("完全无关的一句话", "质量差到离谱的一家店") is None
    assert m.quote_span("别的话", "质量差") is None


def test_far_scrolls_are_flicks_with_glances_and_near_ones_one_slow_move():
    near = m.flick_plan(0, 500, 742)
    assert len(near) == 1 and near[0][0] == 500 and near[0][3] == "inout"  # 一屏以内：一下慢慢挪过去
    far = m.flick_plan(0, 10000, 742)
    flicks, last = far[:-1], far[-1]
    assert all(e == "out" and sec == m.FLICK_SEC and p > 0 for _, sec, p, e in flicks)  # 有惯性的一下下划，划完扫一眼
    assert flicks[1][0] - flicks[0][0] == pytest.approx(m.FLICK * 742)  # 每下大半屏
    assert last[0] == 10000 and last[3] == "inout" and 10000 - flicks[-1][0] <= 742  # 最后一屏以内慢慢挪
    huge = m.flick_plan(0, 90000, 742)
    assert len(huge) <= m.FLICKS_MAX + 2 and huge[0][2] < far[0][2]  # 特别远：每下划得更远、扫得更快
    up = m.flick_plan(5000, 0, 742)
    assert up[0][0] < 5000 and up[-1][0] == 0  # 往上也一样


def test_operations_are_reported_once_and_nested_other_kinds_still_count():
    seen = []

    class Fake:
        def _op(self, kind, info=None):
            seen.append((kind, info))

        @m._operation("click")
        def click(self, ref):
            self.scroll_in()  # 点之前先滚过去：滚的那几下也要响
            self.click_at()  # 点不中换坐标再点：还是这一下点击

        @m._operation("click")
        def click_at(self):
            pass

        def scroll_in(self):
            self._op("scroll", {"dy": 3})

        @m._operation("click", lambda a, k: {} if a[0] == "down" else None)
        def mouse_event(self, kind):
            pass

    f = Fake()
    f.click("e1")
    f.mouse_event("down")
    f.mouse_event("drag")
    f.mouse_event("up")
    assert seen == [("click", {}), ("scroll", {"dy": 3}), ("click", {})]  # 拖动途中、松开不算


def test_the_cursor_goes_where_each_click_scroll_and_drag_lands_first(monkeypatch):
    """哪个工具点、滚、拖都先叫 before_op（光标先过去）：点控件对着控件，按坐标对着那一点，滚对着要滚的那块；
    拖着走的途中不叫，松手只记下位置（不再游）；按键、打字不叫。"""
    went = []
    app = object.__new__(m.MacApp)
    for name in ("_op", "_click_in_window", "_post_key", "_focus_on"):
        monkeypatch.setattr(m.MacApp, name, lambda self, *a, **k: None, raising=False)
    gesture = SimpleNamespace(focus=lambda: None, prime=lambda *a: None, send=lambda *a, **k: None,
                              move=lambda *a: None, wheel=lambda *a: None)
    monkeypatch.setattr(m.MacApp, "_gesture_at", lambda self, x, y: gesture, raising=False)
    monkeypatch.setattr(m.MacApp, "rect", lambda self, ref: (100.0, 200.0, 40.0, 20.0))
    monkeypatch.setattr(m.MacApp, "scroll_point", lambda self, ref=None: (500.0, 400.0))
    app._held, app._pid = None, 0
    app.before_op = lambda rect, glide: went.append((rect, glide))
    m.MacApp.click_at(app, 10, 20)
    m.MacApp.scroll_at(app, 10, 20, -3)
    for kind in ("down", "drag", "up"):
        m.MacApp.mouse_event(app, kind, 30, 40)
    m.MacApp.hover_at(app, 50, 60)
    dot = lambda x, y: (x - m.POINT / 2, y - m.POINT / 2, m.POINT, m.POINT)  # noqa: E731
    assert went == [(dot(10, 20), True), (dot(10, 20), True), (dot(30, 40), True), (dot(30, 40), False),
                    (dot(50, 60), True)]
    went.clear()
    monkeypatch.setattr(m.MacApp, "landing", lambda self, ref, part="": (111.0, 207.0))
    assert m._at_ref(app, ("e3",), {}) == dot(111.0, 207.0)  # 真要按的那一点，不是正中间
    assert m._at_scroll(app, ("down", 5), {}) == dot(500.0, 400.0)


def test_a_click_lands_exactly_where_the_cursor_went(monkeypatch):
    """落点一次操作只挑一回：光标去的点就是按下的点；控件挪了才重挑，做完下次重新挑。"""
    went, pressed = [], []
    app = object.__new__(m.MacApp)
    spot = mac_ax.Spot((600.0, 300.0, 60.0, 80.0), "评论")
    app._seen, app._now = {"e1": spot}, {}
    monkeypatch.setattr(m.MacApp, "_op", lambda self, *a, **k: None)
    monkeypatch.setattr(m.MacApp, "_click_in_window", lambda self, x, y, *a, **k: pressed.append((x, y)))
    app.before_op = lambda rect, glide: went.append((rect[0] + rect[2] / 2, rect[1] + rect[3] / 2))
    for _ in range(5):
        first = app.landing("e1")  # 工具先让光标过去
        app.click("e1")
        assert went[-1] == pytest.approx(first) and pressed[-1] == first
    assert len(set(pressed)) == 5  # 每次点还是散开的，不总是同一点
    app.landing("e1")
    app._seen["e1"] = mac_ax.Spot((600.0, 500.0, 60.0, 80.0), "评论")  # 出发以后控件挪了：光标跟去新的落点
    app.click("e1")
    assert pressed[-1][1] > 500 and went[-1] == pytest.approx(pressed[-1])


def test_a_cursor_that_cannot_be_placed_still_acts(monkeypatch):
    """光标只是给人看的：算不出在哪、接的那头出错，照样点；等光标时叫停了才不点。"""
    pressed = []

    class Fake:
        before_op = None

        @m._operation("click", where=lambda app, a, k: 1 / 0)
        def click(self, ref):
            pressed.append(ref)

        @m._operation("click", where=m._at_xy)
        def click_at(self, x, y):
            pressed.append((x, y))

        def _op(self, kind, info=None):
            pass

    f = Fake()
    f.before_op = lambda rect, glide: None
    f.click("e1")
    f.before_op = lambda rect, glide: 1 / 0
    f.click_at(1, 2)

    def stop(rect, glide):
        raise m.LiveCancelled()
    f.before_op = stop
    with pytest.raises(m.LiveCancelled):
        f.click_at(3, 4)
    assert pressed == ["e1", (1, 2)]


def test_change_note_says_what_popped_up_and_that_the_page_loaded(monkeypatch):
    attrs = {("w", "AXTitle"): "登录", ("f", "AXRole"): "AXTextField", ("f", "AXPlaceholderValue"): "手机号"}
    monkeypatch.setattr(mac_ax, "attr", lambda el, name: attrs.get((el, name)))
    ax = lambda name, ref: m.Change(0.0, None, "ax", m.AX_KIND.get(name, "other"), name, ref)  # noqa: E731
    note = m.change_note([ax("AXValueChanged", "x"), ax("AXWindowCreated", "w"), ax("AXLoadComplete", "p"),
                          ax("AXFocusedUIElementChanged", "f")])
    assert note == "弹出了「登录」窗口；网页加载完了；焦点到了「手机号」输入框"
    assert m.change_note([ax("AXValueChanged", "x")]) == ""


def test_the_result_note_names_each_changed_block_and_what_it_became(monkeypatch):
    """动手后：程序报的（弹窗）+ 像素变化的那块是什么、变成了什么（血条变短）。只看这个窗口里的。"""
    import numpy as np
    a = m.MacApp(capture=None)
    a._pid = 9
    full = {"before": np.full((20, 200, 3), 40, np.uint8), "after": np.full((20, 200, 3), 40, np.uint8)}
    full["before"][4:16, :160] = (40, 40, 220)
    full["after"][4:16, :100] = (40, 40, 220)
    a._pixels = lambda x, y, w, h, data: full["before"] if data == b"old" else full["after"]
    a._before = b"old"
    monkeypatch.setattr(a, "_real_rect", lambda: (0.0, 0.0, 800.0, 600.0))
    monkeypatch.setattr(a, "_watch", lambda: None)
    monkeypatch.setattr(mac_ax, "element_at", lambda pid, x, y: "hp")
    monkeypatch.setattr(mac_ax, "attr", lambda el, name: {("hp", "AXDescription"): "HP"}.get((el, name)))
    a._mark = a._feed.seq
    a._feed.post(m.Change(0.0, (10.0, 10.0, 200.0, 20.0), "pixels"))
    a._feed.post(m.Change(0.0, (5000.0, 10.0, 200.0, 20.0), "pixels"))   # 别的窗口那边：不说
    assert a.change_note() == "「HP」那块变短了（80% → 50%）"


def test_a_window_without_readable_controls_gets_numbered_spots_from_the_detector(monkeypatch):
    """读不到控件的程序（游戏、画布）：截图上找到的能点的东西也有编号，框里的字当名字，点它就是点那个位置。"""
    import numpy as np
    a = m.MacApp(capture=None)
    a._win, a._pid = "win", 3
    det = SimpleNamespace(available=True, detect=lambda img, **kw: [(100, 100, 80, 40, 0.9), (600, 20, 30, 30, 0.8)])
    a.use_detector(det)
    from helpers import Steady
    monkeypatch.setattr(mac_app_input, "_RNG", Steady(0))  # 落点不散开
    a._ocr = lambda img: [SimpleNamespace(text="开始游戏", x=110, y=110, w=60, h=20)]
    monkeypatch.setattr(a, "capture", lambda: np.zeros((400, 800, 3), np.uint8))     # 截图 = 2 倍
    monkeypatch.setattr(a, "_bounds", lambda: (1000.0, 0.0, 400.0, 200.0))
    for name in ("_gone", "_keep_on_screen", "_new_page"):
        monkeypatch.setattr(a, name, lambda: False)
    monkeypatch.setattr(a, "_read", lambda visible=False: [])
    monkeypatch.setattr(mac_ax, "group", lambda seen: {})
    monkeypatch.setattr(mac_ax.AX, "AXUIElementCreateApplication", lambda pid: None)
    monkeypatch.setattr(mac_ax, "attr", lambda el, name: None)
    shown = a.elements()
    assert [t for _r, t in shown] == ["图标（右上方）", "开始游戏"]
    ref = next(r for r, t in shown if t == "开始游戏")
    assert a.rect(ref) == (1050.0, 50.0, 40.0, 20.0)
    clicked = []
    monkeypatch.setattr(a, "_click_in_window", lambda x, y, *k: clicked.append((x, y)))
    a.click(ref)
    assert clicked == [(1070.0, 60.0)]
    assert a.elements()[1][0] == ref                       # 同一个位置下次还是同一个编号


def test_the_window_close_button_is_never_offered_as_a_spot(monkeypatch):
    """截图上找到的红绿灯（关闭、最小化、缩放）不给编号：模型点了「左上角第一个图标」，借来的窗口就被关了。"""
    import numpy as np
    a = m.MacApp(capture=None)
    a._win, a._pid = "win", 3
    a.use_detector(SimpleNamespace(available=True, detect=lambda img, **kw: [(16, 16, 24, 24, 0.9), (200, 100, 80, 40, 0.9)]))
    a._ocr = None
    monkeypatch.setattr(a, "capture", lambda: np.zeros((400, 800, 3), np.uint8))
    monkeypatch.setattr(a, "_bounds", lambda: (1000.0, 0.0, 400.0, 200.0))
    monkeypatch.setattr(mac_ax, "attr", lambda el, name: "close" if name == "AXCloseButton" else None)
    monkeypatch.setattr(mac_ax, "frame_of", lambda el: (1007.0, 7.0, 14.0, 14.0) if el == "close" else None)
    assert [s.rect for s, _t in a._spots()] == [(1100.0, 50.0, 40.0, 20.0)]


def test_a_picture_only_window_scrolls_its_widest_pane_not_the_crowded_side_list(monkeypatch):
    """读不到控件的程序（微信）：朋友圈翻到顶时左边导航、列表里的东西比右边多，中位数落进列表；滚轮要对着最宽的那一栏。"""
    import numpy as np
    a = m.MacApp(capture=None)
    a._win, a._pid = "win", 3
    shot = np.full((300, 480, 3), 40, np.uint8)
    shot[:, 30:150] = 60                      # 左边两栏底色不同：分栏线在 30、150（截图 = 0.5 倍）
    monkeypatch.setattr(a, "capture", lambda: shot)
    monkeypatch.setattr(a, "_bounds", lambda: (1000.0, 0.0, 960.0, 600.0))
    monkeypatch.setattr(mac_ax, "frame_of", lambda e: e.rect if isinstance(e, m.Spot) else (1000.0, 0.0, 960.0, 600.0))
    left = [m.Spot((1000.0 + 20 * (i % 2) + 70 * (i % 3), 50.0 * i, 20.0, 20.0), "x") for i in range(9)]
    right = [m.Spot((1500.0 + 60 * i, 10.0, 30.0, 30.0), "y") for i in range(4)]   # 右边只认出顶栏的几个按钮
    a._seen = {f"e{i}": s for i, s in enumerate(left + right)}
    x, y = a._content_point()
    assert 1300 < x < 1960 and y == 300.0     # 在右边最宽那一栏的正中，不在顶栏那几个按钮上（顶栏滚不动）


def test_list_rows_the_detector_missed_are_offered_and_the_highlighted_one_is_marked(monkeypatch):
    """微信「发现」页：列表里的字没被检测框住也给编号（不然模型找不到「朋友圈」）；只有一行底色不一样（高亮）的标「（选中）」；
    图标认错成的「0」「三」当没字的图标。"""
    import numpy as np

    from cyber_worker.automation.io.mac import app_read
    a = m.MacApp(capture=None)
    a._win, a._pid = "win", 3
    shot = np.full((300, 400, 3), 40, np.uint8)
    shot[40:80, 60:300] = (80, 180, 40)            # 「朋友圈」那行是绿底：选中的
    a.use_detector(SimpleNamespace(available=True, detect=lambda img, **kw: [(5, 50, 40, 40, 0.9), (5, 150, 40, 40, 0.9)]))
    a._ocr = lambda img: [SimpleNamespace(text=t, x=100, y=y, w=60, h=20) for t, y in
                          (("朋友圈", 50), ("视频号", 100), ("搜一搜", 150), ("小程序", 200))] + [
                          SimpleNamespace(text="0", x=15, y=160, w=10, h=16)]
    monkeypatch.setattr(a, "capture", lambda: shot)
    monkeypatch.setattr(a, "_bounds", lambda: (1000.0, 0.0, 400.0, 300.0))
    monkeypatch.setattr(mac_ax, "attr", lambda el, name: None)
    names = [t for _s, t in a._spots()]
    assert "朋友圈（选中）" in names and "视频号" in names and "小程序" in names
    assert "0" not in names and sum(n.startswith("图标") for n in names) == 2
    assert app_read.junk_label("O=") and app_read.junk_label("三") and not app_read.junk_label("游戏")


def test_a_page_counts_as_loading_while_the_browser_toolbar_shows_stop(monkeypatch):
    """点了链接、新网页还没换上来：旧网页还说加载完了，工具栏的刷新按钮已经变成「停止」，算在加载。网页里的「停止」不算。"""
    a = m.MacApp(capture=None)
    a._win = "win"
    tree = {("win", "AXChildren"): ["bar", "page"], ("bar", "AXChildren"): ["btn"], ("page", "AXChildren"): ["inpage"],
            ("btn", "AXRole"): "AXButton", ("btn", "AXDescription"): "刷新",
            ("inpage", "AXRole"): "AXButton", ("inpage", "AXDescription"): "停止", ("page", "AXLoaded"): True}
    monkeypatch.setattr(mac_ax, "attr", lambda el, name: tree.get((el, name)))
    monkeypatch.setattr(a, "_page", lambda: "page")
    monkeypatch.setattr(a, "_web", lambda: True)
    assert a.loading() is False                     # 网页里那个「停止」不算
    tree[("btn", "AXDescription")] = "停止"
    assert a.loading() is True                      # 工具栏变成「停止」：在加载


def test_real_mouse_and_wheel_operations_carry_what_the_live_window_draws(monkeypatch):
    """直播窗照执行时的特效画：双击、右键、按下 / 松开（长按、拖动）、悬停、滚动的方向都要报出来。"""
    seen = []
    app = object.__new__(m.MacApp)
    monkeypatch.setattr(m.MacApp, "_op", lambda self, kind, info=None: seen.append((kind, info)), raising=False)
    for name in ("_click_in_window", "_gesture_at"):
        monkeypatch.setattr(m.MacApp, name, lambda self, *a, **k: None, raising=False)
    monkeypatch.setattr(m.Quartz, "CGEventPostToPid", lambda *a: None)
    app._held, app._pid = None, 0
    m.MacApp.click_at(app, 1, 2, "right", 1)
    m.MacApp.click_at(app, 1, 2, "left", 2)
    m.MacApp.hover_at(app, 1, 2)
    m.MacApp.scroll_at(app, 1, 2, -3)
    assert seen == [("click", {"button": "right"}), ("double", {"button": "left", "count": 2}), ("hover", {}),
                    ("scroll", {"dy": 3, "dx": 0})]  # 滚轮往下是负的：报成往下 3
    assert m._mouse(("down", 1, 2, "right"), {}) == {"kind": "press", "button": "right"}
    assert m._mouse(("up", 1, 2), {}) == {"kind": "release", "button": "left"}
    assert m._mouse(("drag", 1, 2), {}) == {"kind": "move", "x": 1.0, "y": 2.0}  # 按着挪：报位置


def test_icons_without_text_in_the_same_place_get_their_order_in_the_name():
    """同一处几个没字的图标名字不一样：横着排的在右边从右数，竖着排的从上数；带字的和单个的不动。"""
    s = m.Spot
    items = [(s((900, 10, 30, 30), "图标"), "图标（右上方）"), (s((950, 10, 30, 30), "图标"), "图标（右上方）"),
             (s((10, 100, 30, 30), "图标"), "图标（左边）"), (s((10, 160, 30, 30), "图标"), "图标（左边）"),
             (s((10, 500, 30, 30), "图标"), "图标（左下方）"), (s((400, 300, 90, 40), "开始"), "开始")]
    names = [t for _s, t in m.apart(items)]
    assert names == ["图标（右上方，从右数第 2 个）", "图标（右上方，从右数第 1 个）",
                     "图标（左边，从上数第 1 个）", "图标（左边，从上数第 2 个）", "图标（左下方）", "开始"]


def test_scroll_position_is_read_from_the_scroll_bar_and_said_plainly(monkeypatch):
    """每块大的滚动区域滚到了哪：读系统滚动条的值（截图里看不到也读得到），说成「到底了 / 还有」；没有滚动条、
    内容又不比这块高 = 一屏放得下；内容更高却读不到滚动条 = 不说（说不准）。"""
    from cyber_worker.automation.observation import scroll_words
    attrs = {("web", "AXRole"): "AXWebArea", ("area", "AXChildren"): ["web"], ("area", "AXVerticalScrollBar"): "bar",
             ("bar", "AXValue"): 0.4, ("list", "AXChildren"): ["rows"], ("rows", "AXRole"): "AXOutline"}
    rects = {"area": (0, 0, 800, 600), "list": (0, 0, 300, 600), "rows": (0, 0, 300, 400)}
    monkeypatch.setattr(mac_ax, "attr", lambda el, name: attrs.get((el, name)))
    monkeypatch.setattr(mac_ax, "frame_of", lambda e: rects.get(e))
    assert m.scroll_place("area") == "：" + scroll_words(0.4) and "40%" in scroll_words(0.4)
    assert m.scroll_place("list") == "：一屏放得下，不用上下滚"
    rects["rows"] = (0, 0, 300, 2000)
    assert m.scroll_place("list") is None
    attrs[("bar", "AXValue")] = 1.0
    assert m.scroll_place("area") == "：已经到底，下面没有了" and m.area_name("area") == "网页"
    assert scroll_words(0.0) == "在最上面，下面还有"


def test_an_image_inside_a_sentence_is_listed_for_the_model(monkeypatch):
    """「把 [图] 拖进圈里」：夹在字中间的图列出来（没名字写明要放大看），页面上单独的图不列。"""
    tree = {"p": {"AXRole": "AXGroup", "AXChildren": ["t1", "img", "t2"]},
            "t1": {"AXRole": "AXStaticText", "AXParent": "p", "AXValue": "把"},
            "img": {"AXRole": "AXImage", "AXParent": "p"},
            "t2": {"AXRole": "AXStaticText", "AXParent": "p", "AXValue": "拖进虚线圆圈里"},
            "q": {"AXRole": "AXGroup", "AXChildren": ["lone"]},
            "lone": {"AXRole": "AXImage", "AXParent": "q"}}
    monkeypatch.setattr(mac_ax, "attr", lambda e, name: tree.get(e, {}).get(name))
    assert mac_ax.inline("img") and not mac_ax.inline("lone")


def test_a_kind_that_only_opens_on_a_real_click_is_clicked_directly_next_time(monkeypatch):
    """「共 4 条回复，点击查看」：系统按钮按了没反应、真点「点击查看」才展开。记住这一类，下一条直接真点。"""
    from cyber_worker.automation.io.mac import click_ways
    monkeypatch.setattr(click_ways, "CLICK_WAYS", {})
    monkeypatch.setattr(click_ways, "part_rect", lambda e, part: (5.0, 0.0, 5.0, 10.0))
    one, two = E("AXStaticText", value="共4条回复，点击查看"), E("AXStaticText", value="共2条回复，点击查看")
    a, fake = app(monkeypatch, one, two)
    a._now["bundle"] = "com.example.browser"
    landed = []

    def real_click(x, y, *_a, **_k):  # 真点下去那一条就展开了
        fake.sent.append("点击")
        landed.append((x, y))
        for e in (one, two):
            if "点击查看" in e.attrs["AXValue"] and e.attrs["AXValue"] not in ("已展开1", "已展开2"):
                e.attrs["AXValue"] = "已展开1" if e is one else "已展开2"
                break
        return True
    a._click_in_window = real_click
    a.elements()
    a.click_part("e1", "点击查看")
    assert fake.sent == ["AXPress", "点击"]
    a.elements()
    fake.sent.clear()
    a.click_part("e2", "点击查看")
    assert fake.sent == ["点击"]  # 不再先白按一下
    assert all(5.0 <= x <= 10.0 for x, _ in landed)  # 都落在「点击查看」那几个字上


def test_a_page_that_never_replaced_the_old_one_is_not_opened(monkeypatch):
    from cyber_worker.automation.io.mac import app_windows
    monkeypatch.setattr(app_windows, "LOAD_WAIT", 0.3)
    a, _fake, _bar = web_window(monkeypatch, Box("AXGroup", (0.0, 100.0, 1000.0, 800.0)))
    old = a._page()
    assert a._to_content(old) is False  # 还是原来那一页：不能说打开了
    assert a._to_content(None) is True


def test_select_all_in_the_clicked_field_then_typing_replaces_it(monkeypatch):
    """发给后台网页的全选键常常不起作用：点过的框里直接选中全部，接着打字换掉整框（验证码填错再填）。"""
    a, box = typing_box(monkeypatch, "5189", (4, 0))
    monkeypatch.setattr(a, "_ios_app", lambda: False)
    a.press_key("cmd+a")
    assert box.attrs["AXSelectedTextRange"] == (0, 4)
    for ch in "2626":
        a.type_char(ch)
    assert box.attrs["AXValue"] == "2626"


def test_delete_after_select_all_empties_the_field(monkeypatch):
    a, box = typing_box(monkeypatch, "5189", (4, 0))
    monkeypatch.setattr(a, "_ios_app", lambda: False)
    a.tap("cmd+a")
    a.tap("backspace")
    assert box.attrs["AXValue"] == ""


def test_a_long_label_never_cuts_an_address_in_half():
    from cyber_worker.automation.io.mac.ax import clip
    url = "https://v4.example.com/202505/11/MLTuwkABdx23/video/index.m3u8"
    assert clip(f"第30集${url}", 60) == f"第30集${url}"
    assert clip(f"第30集${url} 后面还有很多字", 60) == f"第30集${url}…（没显示完）"
    assert clip("字" * 80, 60) == "字" * 60 + "…（没显示完）"
