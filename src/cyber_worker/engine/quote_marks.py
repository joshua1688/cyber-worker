"""成对的引号、括号：去掉整句外面多套的一层，补上没收尾的半边。"""
from __future__ import annotations

PAIRS = {"「": "」", "【": "】", "《": "》", "（": "）", "(": ")", "“": "”", "『": "』"}
_WRAPS = {**{a: PAIRS[a] for a in "「《“『"}, '"': '"', "'": "'"}


def closed(text: str) -> str:
    """没配对的括号、引号补上收尾（截短后的「下载「英伟达巨变…」），不留半边。"""
    tail = []
    for ch in text:
        if ch in PAIRS:
            tail.append(PAIRS[ch])
        elif tail and ch == tail[-1]:
            tail.pop()
    return text + "".join(reversed(tail))


def _wrapped(text: str) -> bool:
    """整句套在一对引号里（「《甲》和《乙》」头尾也是书名号，但不是一对）。"""
    end = _WRAPS.get(text[:1])
    if end is None or len(text) < 2 or text[-1] != end:
        return False
    inner, depth = text[1:-1], 0
    if end == text[0]:
        return end not in inner
    for ch in inner:
        depth += (ch == text[0]) - (ch == end)
        if depth < 0:
            return False
    return depth == 0


def unquoted(text: str, trim: str = "。 ") -> str:
    """模型写的短句：去掉两头的标点和整句外面多套的引号。句子里面的书名、引号原样留着，只剩半边的补齐或去掉。"""
    text = text.strip(trim)
    while _wrapped(text):
        text = text[1:-1].strip(trim)
    for a, b in PAIRS.items():
        while text.endswith(b) and text.count(b) > text.count(a):
            text = text[:-1].strip(trim)
        while text.endswith(a):
            text = text[:-1].strip(trim)
    return closed(text)
