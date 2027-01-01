"""MacApp 按一下控件：什么时候只按一次、什么时候再真点一下。不碰真程序，AX 全换成假的。"""

import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from mac_fakes import E, app

from cyber_worker.automation.io import mac_live as m
from cyber_worker.automation.io.mac import app_input as mac_app_input
from cyber_worker.automation.io.mac import ax as mac_ax
from cyber_worker.automation.io.mac import inner_scroll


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


def test_a_web_control_that_cannot_be_pressed_gets_a_real_click_at_once(monkeypatch):
    """网页上的普通文字、折叠标题不支持「按」，叫它按也回报按了：直接真点。"""
    monkeypatch.setattr(mac_ax, "state_of", lambda e: None)
    monkeypatch.setattr(mac_ax, "fold_mark", lambda e, r: "")
    monkeypatch.setattr(mac_ax, "can_press", lambda e: e.attrs.get("AXRole") == "AXButton")
    monkeypatch.setattr(inner_scroll, "covered", lambda e, r: False)
    a, fake = app(monkeypatch, E("AXStaticText", "开票资料"), E("AXButton", "下一步"))
    a._web = lambda: True
    a.elements()
    a.click("e1")
    assert fake.sent == ["点击"]
    a.click("e2")
    assert fake.sent == ["点击", "AXPress"]


def test_a_fold_that_stayed_shut_after_the_press_is_really_clicked(monkeypatch):
    monkeypatch.setattr(mac_ax, "state_of", lambda e: False)
    monkeypatch.setattr(mac_ax, "fold_mark", lambda e, r: "")
    monkeypatch.setattr(mac_ax, "can_press", lambda e: True)
    monkeypatch.setattr(mac_app_input, "FLIP_WAIT", 0)
    a, fake = app(monkeypatch, E("AXButton", "开票资料"))
    a._web = lambda: True
    a.elements()
    a.click("e1")
    assert fake.sent == ["AXPress", "点击"]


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


def test_only_the_web_dialog_is_read_while_it_holds_the_page(monkeypatch):
    """网页弹框时网页停住了，问它一项就等满一次超时；框没了照常读。"""
    page, sheet, panel = E("AXWebArea"), E("AXSheet"), E("AXSheet")
    sheet.attrs["AXIdentifier"] = mac_ax.WEB_DIALOG
    window, bare = E("AXWindow", children=[page, sheet]), E("AXWindow", children=[page, panel])
    monkeypatch.setattr(mac_ax, "attr", lambda e, n: e.attrs.get(n))
    assert mac_ax.children(window) == [sheet] and mac_ax.children(bare) == [page, panel]
