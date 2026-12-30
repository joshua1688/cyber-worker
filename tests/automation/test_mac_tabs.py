"""浏览器标签页：列出、切换、关闭，画面文字里写明是标签页。"""
import pytest
from test_mac_app import E, app, m

from cyber_worker.automation.io.mac import ax as mac_ax


def tab_window(monkeypatch):
    close = E("AXButton", "关闭标签页")
    first = E("AXRadioButton", value=False, children=(E("AXStaticText", value="海贼王详情"), close))
    second = E("AXRadioButton", value=True, children=(E("AXStaticText", value="搜索结果"),))
    group = E("AXTabGroup", children=(first, second))
    a, fake = app(monkeypatch, group)
    return a, fake, first, second


def test_tabs_are_listed_by_name_without_the_close_button(monkeypatch):
    a, _fake, _first, _second = tab_window(monkeypatch)
    assert a.list_tabs() == [("海贼王详情", False), ("搜索结果", True)]


def test_switch_tab_by_name_or_number_and_never_guesses(monkeypatch):
    a, fake, _first, _second = tab_window(monkeypatch)
    a.switch_tab("海贼王")
    a.switch_tab("2")
    assert fake.sent == ["AXPress", "AXPress"]
    with pytest.raises(m.LiveError, match="没有叫"):
        a.switch_tab("天气")
    with pytest.raises(m.LiveError, match="只有 2 个"):
        a.switch_tab("5")


def test_tab_names_drop_the_merged_close_label_and_the_page_is_not_searched(monkeypatch):
    """真浏览器把「关闭标签页」并进标签页的名字；网页内容里不去找标签页。"""
    tab = E("AXRadioButton", "海贼王剧情介绍 关闭标签页", value=True)
    page = E("AXWebArea", children=(E("AXTabGroup", children=(E("AXRadioButton", "网页里的分页"),)),))
    page.attrs["AXURL"] = "https://example.com"
    a, _fake = app(monkeypatch, E("AXTabGroup", children=(tab,)), page)
    assert a.list_tabs() == [("海贼王剧情介绍", True)]


def test_open_tabs_are_named_on_every_screen(monkeypatch):
    tabs = (E("AXRadioButton", "海贼王 关闭标签页", value=False), E("AXRadioButton", "Example Domain 关闭标签页", value=True))
    a, _fake = app(monkeypatch, E("AXTabGroup", children=tabs))
    a._now = {"bundle": m.OWN_BROWSER, "ios": False}
    a._page = lambda: None
    assert "标签页：1. 海贼王；2. Example Domain（正在看）" in a.screen_note()


def test_browser_tabs_say_they_are_tabs_on_the_screen(monkeypatch):
    """标签页的名字常和网页里的字一样：画面文字里写明是标签页，不和网页内容混在一起。"""
    tab = E("AXRadioButton", "Example Domain", value=True)
    page = E("AXWebArea", children=(E("AXStaticText", value="Example Domain"),
                                    E("AXTabGroup", children=(E("AXRadioButton", "网页里的分页"),))))
    page.attrs["AXURL"] = "https://example.com"
    a, _fake = app(monkeypatch, E("AXTabGroup", children=(tab,)), page)
    a._now = {"bundle": m.OWN_BROWSER, "ios": False}
    texts = [t for _r, t in a.elements()]
    assert "标签页：Example Domain（已选）" in texts and "Example Domain" in texts, texts
    assert not any(t.startswith("标签页：网页里的分页") for t in texts)  # 网页里自己的分页不算浏览器标签页


def test_exact_tab_name_wins_and_closing_presses_its_own_close_button(monkeypatch):
    """「Example Domain」也包含在「Example Domains」里：一字不差的优先。关标签页按它旁边的 ×，不发 cmd+w（会关整个窗口）。"""
    first, second = E("AXRadioButton", "Example Domain", value=False), E("AXRadioButton", "Example Domains", value=True)
    x1, x2 = E("AXButton", "关闭标签页"), E("AXButton", "关闭标签页")
    group = E("AXTabGroup", children=(first, x1, second, x2))
    for c in (first, x1, second, x2):
        c.attrs["AXParent"] = group
    a, fake = app(monkeypatch, group)
    keys = []
    a._post_key = keys.append
    a.close_tab("Example Domain")
    assert fake.sent == ["AXPress"] and keys == []
    pressed = []
    monkeypatch.setattr(mac_ax.AX, "AXUIElementPerformAction", lambda e, act: pressed.append(e) or 0)
    a.close_tab("Example Domain")
    assert pressed == [x1]


def test_opening_a_page_asks_for_no_reply():
    """发「打开网址」要写明不要回信、不弹窗，用系统自己的标志：写错了对方照样回信，攒满就把它卡住。"""
    import Foundation

    from cyber_worker.automation.io.mac.web import GURL_NO_REPLY
    assert Foundation.NSAppleEventSendNoReply | Foundation.NSAppleEventSendNeverInteract == GURL_NO_REPLY
