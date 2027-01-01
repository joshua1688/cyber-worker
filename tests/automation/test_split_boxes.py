"""一格一个字的框：整串的字照顺序一格一格放好；格子数对不上、普通的宽框都不动。"""
import pytest

from cyber_worker.automation.io.mac import split_boxes


class Node:
    def __init__(self, role, frame, kids=()):
        self.role, self.frame, self.kids, self.value, self.up = role, frame, list(kids), "", None
        for k in self.kids:
            k.up = self


@pytest.fixture
def tree(monkeypatch):
    def attr(e, name):
        return {"AXRole": e.role, "AXChildren": e.kids, "AXParent": e.up, "AXValue": e.value}.get(name)

    def put(e, name, value):
        if name == "AXValue":
            e.value = value
        return 0
    monkeypatch.setattr(split_boxes.ax, "attr", attr)
    monkeypatch.setattr(split_boxes.ax, "frame_of", lambda e: e.frame)
    monkeypatch.setattr(split_boxes.ax.AX, "AXUIElementSetAttributeValue", put)

    def make(count, width=40):
        cells = [Node("AXTextField", (10 + i * (width + 10), 50, width, 46)) for i in range(count)]
        Node("AXGroup", (0, 0, 900, 200), [Node("AXGroup", (0, 40, 900, 60), cells), Node("AXTextField", (10, 150, 300, 30))])
        return cells
    return make


def test_each_character_goes_into_its_own_box(tree):
    cells = tree(6)
    cells[0].value = "7"
    assert split_boxes.spread(cells[0], "739204") and [c.value for c in cells] == list("739204")


def test_other_boxes_are_left_alone(tree):
    assert not split_boxes.spread(tree(6)[0], "7392")   # 字数和格子数对不上
    assert not split_boxes.spread(tree(2, width=200)[0], "ab")   # 普通的宽输入框
    assert not split_boxes.spread(tree(3)[0], "a b")
