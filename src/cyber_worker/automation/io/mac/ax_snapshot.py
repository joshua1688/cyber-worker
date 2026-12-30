"""把一块控件树连容器一起读成页面快照（automation/feed/model.Snapshot）。

一个控件的几样属性一次问完（AXUIElementCopyMultipleAttributeValues）：一样一样问，每样都是一次跨进程调用，
长网页几千个控件读一遍要好几秒。clip 给了就只读和它相交的（看得见的那块）。"""

from __future__ import annotations

import time

import HIServices as AX

from cyber_worker.automation.feed.model import BOX, BUTTON, IMAGE, INPUT, LINK, TEXT, Node, Rect, Snapshot
from cyber_worker.automation.io.mac.ax import AX_TIMEOUT, intersect

ATTRS = ["AXRole", "AXPosition", "AXSize", "AXValue", "AXTitle", "AXDescription", "AXURL", "AXChildren"]
KIND = {"AXStaticText": TEXT, "AXImage": IMAGE, "AXLink": LINK, "AXButton": BUTTON, "AXMenuButton": BUTTON,
        "AXPopUpButton": BUTTON, "AXCheckBox": BUTTON, "AXRadioButton": BUTTON, "AXTextField": INPUT,
        "AXTextArea": INPUT, "AXSearchField": INPUT, "AXComboBox": INPUT}
NODES_MAX = 30000
SECONDS_MAX = 20.0
DEPTH_MAX = 60
TEXT_MAX = 40000  # 和读长内容时一段字的上限（app_read.READ_CHARS）一样长


def _values(element) -> list:
    err, got = AX.AXUIElementCopyMultipleAttributeValues(element, ATTRS, 0, None)
    if err != 0 or got is None:
        return [None] * len(ATTRS)
    return [None if _is_error(v) else v for v in got]


def _is_error(value) -> bool:
    # 问不到的属性回来是一个 AXValue 错误码
    return value is not None and type(value).__name__ == "AXValueRef" and AX.AXValueGetType(value) == AX.kAXValueAXErrorType


def _rect(pos, size) -> Rect | None:
    if pos is None or size is None:
        return None
    ok1, p = AX.AXValueGetValue(pos, AX.kAXValueCGPointType, None)
    ok2, s = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
    return (float(p.x), float(p.y), float(s.width), float(s.height)) if ok1 and ok2 else None


def _text(kind: str, value, title, desc) -> str:
    parts = [v for v in ((value, title, desc) if kind in (TEXT, INPUT) else (title, desc, value))
             if isinstance(v, str) and v.strip()]
    if not parts:
        return ""
    text = " ".join(parts[0].split())
    return text[:TEXT_MAX]


def snapshot(root, clip: Rect | None = None, source: str = "", nodes_max: int = NODES_MAX,
             seconds: float = SECONDS_MAX, elements: list | None = None) -> Snapshot:
    """从 root 往下读；clip 外面的子树跳过（框装不下自己内容的容器照样往里看）。
    给了 elements 就按节点编号把每个节点的控件放进去（要回头找控件时用）。"""
    out: list[Node] = []
    deadline = time.monotonic() + seconds
    stack: list[tuple[object, int, int]] = [(root, -1, 0)]
    while stack and len(out) < nodes_max and time.monotonic() < deadline:
        element, parent, depth = stack.pop()
        AX.AXUIElementSetMessagingTimeout(element, AX_TIMEOUT)
        role, pos, size, value, title, desc, url, kids = _values(element)
        rect = _rect(pos, size)
        if clip is not None and rect is not None and rect[2] > 0 and rect[3] > 0 and intersect(rect, clip) is None \
                and not kids:
            continue
        kind = KIND.get(str(role), BOX)
        node = Node(len(out), parent, kind, str(role or ""), _text(kind, value, title, desc), rect,
                    str(url.absoluteString()) if url is not None and hasattr(url, "absoluteString") else "", depth)
        out.append(node)
        if elements is not None:
            elements.append(element)
        if depth < DEPTH_MAX and kids:
            for kid in reversed(list(kids)):  # 先进后出：倒着放，出来的是屏幕顺序
                stack.append((kid, node.id, depth + 1))
    return Snapshot(out, clip, source)
