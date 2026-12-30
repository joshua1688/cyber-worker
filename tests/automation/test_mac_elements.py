"""给模型看的控件列表：放不下时留哪些、重复的不列、找到的补进来。"""

import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from mac_fakes import E, app

from cyber_worker.automation.io import mac_live as m
from cyber_worker.automation.io.mac import ax as mac_ax


def test_too_many_controls_keeps_dialog_and_buttons_and_says_so(monkeypatch):
    texts = [E("AXStaticText", f"字{i}") for i in range(m.MAX_ELEMENTS + 5)]
    sheet = E("AXSheet", children=[E("AXButton", "确定")])
    a, _ = app(monkeypatch, *texts, E("AXButton", "保存"), sheet)
    shown = [t for _, t in a.elements()]
    assert "确定" in shown and "保存" in shown
    assert len(shown) == m.MAX_ELEMENTS
    assert "7 项" in a.screen_note()
    assert shown[-2:] == ["保存", "确定"]  # 显示时还是屏幕顺序


def test_text_that_only_repeats_its_link_name_is_not_listed_twice(monkeypatch):
    label = E("AXStaticText", "首页")
    link = E("AXLink", "首页", children=[label])
    label.attrs["AXParent"] = link
    a, _ = app(monkeypatch, link, E("AXStaticText", "正文"))
    assert [t for _, t in a.elements()] == ["首页", "正文"]
    with a.reading():  # 边滚边读：认一条条内容要链接里的那段字（名字），全给
        assert [t for _, t in a.elements()] == ["首页", "首页", "正文"]


def test_when_full_content_text_is_kept_before_links_further_down(monkeypatch):
    """放不下时字和链接一档、按屏幕顺序留：评论正文不会输给后面侧栏的推荐链接。"""
    body = [E("AXStaticText", f"评论{i}") for i in range(m.MAX_ELEMENTS - 1)]
    side = [E("AXLink", f"推荐{i}") for i in range(5)]
    a, _ = app(monkeypatch, *body, E("AXButton", "回复"), *side)
    shown = [t for _, t in a.elements()]
    assert "评论0" in shown and f"评论{m.MAX_ELEMENTS - 2}" in shown and "回复" in shown
    assert not any(t.startswith("推荐") for t in shown)


def test_focused_control_is_always_listed(monkeypatch):
    field = E("AXTextField", value="草稿")
    a, fake = app(monkeypatch, *[E("AXButton", f"按钮{i}") for i in range(m.MAX_ELEMENTS + 5)], field)
    plain = fake.attr
    monkeypatch.setattr(mac_ax, "attr", lambda e, name: field if e == "app" and name == "AXFocusedUIElement" else plain(e, name))
    assert any("草稿" in t for _, t in a.elements())


def test_find_brings_a_hidden_control_into_the_list(monkeypatch):
    a, _ = app(monkeypatch, *[E("AXButton", f"按钮{i}") for i in range(m.MAX_ELEMENTS + 5)])
    assert "按钮84" not in [t for _, t in a.elements()]
    assert a.find("按钮84") == 1
    assert "按钮84" in [t for _, t in a.elements()]
    assert a.find("没有这个") == 0


def test_walk_stops_at_its_budget_and_says_so(monkeypatch):
    monkeypatch.setattr(mac_ax, "WALK_NODES", 3)
    a, _ = app(monkeypatch, *[E("AXButton", f"按钮{i}") for i in range(9)])
    assert len(a.elements()) == 2
    assert "没读完" in a.screen_note()


def test_menu_items_are_listed_first_but_closed_submenus_are_not(monkeypatch):
    closed = E("AXMenu", children=[E("AXMenuItem", "宋体")])
    menu = E("AXMenu", children=[E("AXMenuItem", "拷贝"), E("AXMenuItem", "字体", children=[closed])])
    a, _ = app(monkeypatch, *[E("AXButton", f"按钮{i}") for i in range(m.MAX_ELEMENTS)], menu)
    shown = [t for _, t in a.elements()]
    assert "拷贝" in shown and "字体" in shown and "宋体" not in shown
