"""表情符号换着用：模型有偏爱，又看得到自己前几条用过什么，会越抄越多，句句都是同一个。

最近几次回答用过的先告诉它换一个（hint），它照旧用的由程序去掉（vary）。只管跟在话后面带语气的那种；
标题前的、表格和清单里的、引号里的是排版或内容，不动。
"""

from __future__ import annotations

import re

BACK = 5  # 和最近几次回答比
_ONE = "[\U0001F1E6-\U0001FAFF\u2600-\u26FF\u2728\u2763\u2764][\uFE0F\U0001F3FB-\U0001F3FF]*"
_EMOJI = re.compile(rf"{_ONE}(?:\u200D{_ONE})*")  # 零宽连接的组合算一个
# 跟在话后面：到句末了，或者后面空一格、接引号另起一句（「约好了 🫡 编号 12」，它顶了句号）
_TONE = re.compile(rf"[ \t]*((?:{_EMOJI.pattern}[ \t]*)+)(?:(?=$|[，。！？!?；;…~～）)*])|(?<=[ \t])(?=\S)|(?=[「《“]))")
_LAYOUT = re.compile(r"\s*(?:\||[-*•]\s|\d+[.、)）]\s?)")  # 表格的一行、清单的一条：里面的是状态记号
_MODIFIERS = re.compile("[\uFE0F\U0001F3FB-\U0001F3FF]")


def _bare(mark: str) -> str:
    return _MODIFIERS.sub("", mark)  # 换个肤色还是同一个


def _tones(text: str) -> list[str]:
    """跟在话后面带语气的表情，照出现的顺序。"""
    return [_bare(e) for line in text.split("\n") if not _LAYOUT.match(line)
            for m in _TONE.finditer(line) if _after_words(m) for e in _EMOJI.findall(m[1])]


def _after_words(m: re.Match[str]) -> bool:
    """前面有话、不在引号里。"""
    ahead = m.string[:m.start()]
    return bool(ahead.strip(" *>")) and all(ahead.count(a) <= ahead.count(b) for a, b in ("「」", "《》", "“”"))


def used(before: list[str]) -> list[str]:
    return list(dict.fromkeys(e for text in before[-BACK:] for e in _tones(text)))


def hint(before: list[str]) -> str:
    """写在之前的对话后面的一句；最近没用过返回空。"""
    marks = " ".join(used(before))
    return f"最近几次回答用过的表情符号：{marks}。这次要带就换别的，照这句话的意思挑，没有合适的就不带。" if marks else ""


def vary(answer: str, before: list[str], said: str = "") -> str:
    """去掉最近用过的、这一条里重复的表情。said：用户这次的原话，他自己写的表情照留。"""
    seen, asked = set(used(before)), {_bare(e) for e in _EMOJI.findall(said)}

    def kept(m: re.Match[str]) -> str:
        if not _after_words(m):
            return m[0]
        left = []
        for mark in _EMOJI.findall(m[1]):
            if _bare(mark) in asked or _bare(mark) not in seen:
                left.append(mark)
            seen.add(_bare(mark))
        if len(left) == len(_EMOJI.findall(m[1])):
            return m[0]
        rest = m.string[m.end():]
        if left:
            return " " + "".join(left) + (" " if rest and m[0][-1] in " \t" else "")
        ended = not rest or rest[0] in "，。！？!?；;…~～）)*" or m.string[m.start() - 1] in "，。！？!?；;…~～：:"
        return "" if ended else "。"
    return "\n".join(line if _LAYOUT.match(line) else _TONE.sub(kept, line) for line in answer.split("\n"))
