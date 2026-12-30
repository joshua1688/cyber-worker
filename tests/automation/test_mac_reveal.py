"""网页里藏在小滚动框中的内容：先露出来，滚轮只落在露出来的那部分。"""
from cyber_worker.automation.io import mac_live as m
from cyber_worker.automation.io.mac import ax as mac_ax


def test_the_wheel_lands_inside_the_part_that_shows(monkeypatch):
    """指明滚哪块：先让它露出来，再对着露在页面里的那部分；藏在小滚动框里的按排版位置算会落到框外面。"""
    app = object.__new__(m.MacApp)
    item, asked = object(), []
    app._seen = {"e1": item}
    where = {"rect": (100.0, 900.0, 200.0, 40.0)}  # 照排版算在框外面

    def act(element, name):
        asked.append((element, name))
        where["rect"] = (100.0, 480.0, 200.0, 40.0)  # 露出来了，下半截还在页面外
        return 0

    monkeypatch.setattr(mac_ax.AX, "AXUIElementPerformAction", act)
    monkeypatch.setattr(mac_ax, "frame_of", lambda e: where["rect"])
    monkeypatch.setattr(m.MacApp, "page_frame", lambda self: (0.0, 100.0, 1000.0, 400.0))
    monkeypatch.setattr(m.MacApp, "touch", lambda self: False)
    assert app.scroll_point("e1") == (200.0, 490.0) and asked == [(item, "AXScrollToVisible")]
    app.wheel_at = (5.0, 6.0)  # 截小框时钉住的位置：谁来滚都在这里
    assert app.scroll_point("e1") == app.scroll_point() == (5.0, 6.0)


def test_scrolling_to_a_hidden_item_stops_once_it_shows(monkeypatch):
    """指明的那一项藏在小滚动框里：露出来就停，不再滚轮、翻页（那会滚过头，或者滚到外面的整页）。"""
    sent: list[str] = []
    a = object.__new__(m.MacApp)
    a._unsure, a._win, a._seen = None, None, {"e1": object()}
    monkeypatch.setattr(m.MacApp, "touch", lambda self: False)
    monkeypatch.setattr(m.MacApp, "from_picture", lambda self: False)
    monkeypatch.setattr(m.MacApp, "_bundle", lambda self: "")
    monkeypatch.setattr(m.MacApp, "_view", lambda self: ())
    monkeypatch.setattr(m.MacApp, "_focus_on", lambda self, ref: None)
    monkeypatch.setattr(m.MacApp, "scroll_point", lambda self, ref=None: (1.0, 1.0))
    a._changed = lambda before, look=None: True
    a._post_key = sent.append
    a.scroll_at = lambda *_: sent.append("滚轮")
    monkeypatch.setattr(m.MacApp, "page_frame", lambda self: (0.0, 0.0, 900.0, 700.0))
    shown = iter([True, False])
    monkeypatch.setattr(m.MacApp, "bring_into_view", lambda self, element: next(shown, False))
    a.scroll("down", ref="e1")
    assert sent == [] and a.scroll_moved is True
    a.scroll("down", ref="e1")  # 已经露着：照常对着它滚
    assert sent == ["滚轮"]
