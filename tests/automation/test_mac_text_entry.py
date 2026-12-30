"""长文字整段放进网页编辑框：富文本框读出来的换行比写进去的多，也不能越写越乱。不碰真程序。"""
import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.io import mac_live as m
from cyber_worker.automation.io.mac import app_text, ax

POST = "第一段「卡」\n\n第二段，😀 飞升\n第三行"


class _Editor:
    """ProseMirror 那样的编辑框：一行是一个块，读出来块和块之间是两个换行。"""

    def __init__(self, monkeypatch, refuses=()):
        self.lines, self.refuses, self.used = [""], refuses, []
        self.app = a = m.MacApp(capture=None)
        a._input, a._fresh, a._now, a._pid = "box", True, {"bundle": "com.cyberworker.browser"}, 1
        monkeypatch.setattr(a, "_web", lambda: True)
        monkeypatch.setattr(a, "touch", lambda: False)
        monkeypatch.setattr(app_text, "secure", lambda e: False)
        monkeypatch.setattr(app_text, "CHECK_WAIT", 0)
        monkeypatch.setattr(ax, "attr", lambda e, k: {"AXRole": "AXTextArea", "AXValue": "\n\n".join(self.lines)}.get(k))
        monkeypatch.setattr(ax, "frame_of", lambda e: None)
        monkeypatch.setattr(ax.AX, "AXUIElementSetAttributeValue", lambda *x: 0)
        monkeypatch.setattr(a, "_empty", self.empty)
        monkeypatch.setattr(a, "_caret_to_end", lambda box: None)
        monkeypatch.setattr(a, "_post_text", self.typed)
        monkeypatch.setattr(a, "_raw_key", self.key)
        for way in ("value", "paste"):
            monkeypatch.setattr(a, f"_put_{way}", lambda box, text, check, way=way: self.whole(way, text))

    def empty(self, box):
        self.lines = [""]
        return True

    def typed(self, text):
        self.lines[-1] += "坏" if "lines" in self.refuses else text

    def key(self, code, flags=0):
        assert code == app_text.RETURN and flags, "换行只能用 Shift+回车：光按回车在聊天框里会发出去"
        self.lines.append("")

    def whole(self, way, text):
        self.used.append(way)
        self.lines = ["坏"] if way in self.refuses else text.split("\n")


def test_whole_post_goes_in_once_with_its_blank_lines(monkeypatch):
    e = _Editor(monkeypatch)
    assert e.app.takes_whole()
    e.app.insert_text(POST)
    assert e.lines == POST.split("\n") and e.used == []


def test_typing_on_and_replacing(monkeypatch):
    e = _Editor(monkeypatch)
    e.app.insert_text(POST)
    e.app._fresh = True  # 又点了一下框
    e.app.keep_text()
    for ch in "\n#赛博":
        e.app.type_char(ch)
    assert e.lines == [*POST.split("\n"), "#赛博"]
    e.app._fresh = True
    for ch in "换掉":
        e.app.type_char(ch)
    assert e.lines == ["换掉"]


def test_falls_back_then_gives_up_clean(monkeypatch):
    e = _Editor(monkeypatch, refuses=("lines", "value"))
    e.app.insert_text(POST)
    assert e.used == ["value", "paste"] and e.lines == POST.split("\n")
    e = _Editor(monkeypatch, refuses=("lines", "value", "paste"))
    with pytest.raises(LiveError, match="没能完整放进去") as err:
        e.app.insert_text(POST)
    assert e.lines == [""] and "不能点发布" in err.value.hint


@pytest.mark.parametrize(("value", "ok"), [
    ("第一段「卡」\n\n\n\n第二段，😀 飞升\n\n第三行", True), (POST, True), ("", False),
    ("第一段「卡」" + "\n" * 40 + "第二段，😀 飞升\n第三行", False), (POST.replace("\n", " "), False), (POST + POST, False)])
def test_layout_check(value, ok):
    assert app_text.same_layout(value, POST) is ok


def test_mixin_names_do_not_clash():
    """MacApp 由很多块拼成：重名的方法会悄悄用到别人的那个（核对一度因此永远算通过）。"""
    mine = {n for n in vars(app_text.TextEntryMixin) if not n.startswith("__")}
    for c in m.MacApp.__mro__[1:]:
        if c not in (app_text.TextEntryMixin, object):
            assert not mine & set(vars(c)), c.__name__


def test_input_boxes_say_which_one_they_are(monkeypatch):
    """填了字的标题框、没名字的正文框：不写明会认错，把标题打进正文。"""
    from cyber_worker.automation.io.mac import app_read
    attrs = {("title", "AXPlaceholderValue"): "填写标题会有更多赞哦"}
    monkeypatch.setattr(app_read.ax, "attr", lambda e, name: attrs.get((e, name)))
    assert app_read.field_name("title", "AXTextField", "走完了") == "（填写标题会有更多赞哦）"
    assert app_read.field_name("title", "AXTextField", "填写标题会有更多赞哦") == ""  # 空着时提示就是显示的字，不写两遍
    assert app_read.field_name("body", "AXTextArea", "") == "（多行，空的）"
    assert app_read.field_name("body", "AXTextArea", "走完了") == "（多行）"
