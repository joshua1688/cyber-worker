"""MacApp 测试用的假 AX：控件、假的 attr / 动作、搭好的 MacApp。"""

from types import SimpleNamespace

from cyber_worker.automation.io import mac_live as m
from cyber_worker.automation.io.mac import ax as mac_ax


class E:
    def __init__(self, role, title="", value=None, children=(), press=0):
        self.attrs = {"AXRole": role, "AXTitle": title, "AXValue": value, "AXChildren": list(children), "AXParent": None}
        self.press = press


class Fake:
    """假的 AX：记下每一个发出去的动作。"""

    def __init__(self, monkeypatch, windows):
        self.windows, self.sent = windows, []
        monkeypatch.setattr(mac_ax, "attr", self.attr)
        monkeypatch.setattr(mac_ax, "frame_of", lambda e: (0.0, 0.0, 10.0, 10.0))
        monkeypatch.setattr(m.time, "sleep", lambda s: None)
        monkeypatch.setattr(mac_ax, "AX", SimpleNamespace(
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
