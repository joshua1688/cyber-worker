"""视频封面上的大字标题：以勾人为核心，跟视频沾边就行。

两步：先从视频里最抓人的几个点出发写一批，再当观众逐个打分，挑最想点的。视频里没有的事一律不用；
数字由程序核对，不靠模型。模型用不了时退回视频原来的标题。"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

Ask = Callable[[str, str], dict | None]  # (系统提示词, 内容) → 模型回的 JSON

LINE_MAX = 6.5     # 一行最多多宽（一个汉字算 1，字母、数字算 0.6）：再长字就小了，手机上看不清
CONTENT_MAX = 3000  # 给模型看多少字
NATURAL_MIN = 6    # 念着别扭的不用
KEEP = 5           # 留几个给用户换

WRITE = """你给视频写封面上的大字标题。标题只有一个任务：让划过去的人停下来，忍不住点进来看。

先从视频内容里找出最抓人的 3 个点（hooks）：谁跟谁起了冲突、最反常的举动、最扎心的一句原话、最大的数字、
最意外的结果、人人都碰得上的麻烦。挑具体的事，不挑笼统的道理。

再写 8 个标题，从这些点出发，每个的写法都不一样。怎么勾人：
- 把最刺激的那一下直接摆出来，原因或结果不说完，让人非得点进来才知道
- 用具体的人、动作、数字，不用概括的词；像朋友跟你说八卦，不像新闻标题、不像课程名
- 跟视频沾边就行，不用把整个视频讲清楚
- 分两行，每行 2 到 6 个字，念着顺口，不把一个词拆到两行
- 不编视频里没有的事；数字、名字照原样；没有定论的用问号
- 不写「震惊」「必看」「揭秘」「真相」这类空话：没说出任何事，不勾人
key 是最刺激的那个词，从标题里照抄。

只输出 JSON：{"hooks": [""], "titles": [{"l1": "", "l2": "", "key": ""}]}"""

JUDGE = """你是刷手机的普通观众，每个封面只看一秒。逐个给标题打分，分数拉开，不要都差不多：
- pull：多想点进来（0–10）。看完心里冒出「怎么回事」「然后呢」的分高；看懂了就不用点的、说了等于没说的、看不懂在说什么的分低
- natural：像不像人说的话（0–10）。拗口、断句别扭、缺字的分低
- true：跟视频沾边，而且没有编出视频里没有的事。夸张的语气可以，把没发生的说成发生了是 false
只输出 JSON：{"scores": [{"n": 1, "pull": 0, "natural": 0, "true": true}]}，每个标题都要有。"""

EMPTY = re.compile(r"震惊|必看|揭秘|全网|惊呆|吓尿|速看|刚刚|首播|上线|更新")
NUMBER = re.compile(r"\d+(?:\.\d+)?")
SPLIT = re.compile(r"[\s，。！？；：、,.!?;:|｜/_—\-…]+")
DROP = " \t，。；：、,.;:「」『』“”\"'《》"


@dataclass(frozen=True)
class CoverTitle:
    lines: tuple[str, ...]
    key: str = ""       # 标成亮色的词

    def to_json(self) -> dict:
        return {"lines": list(self.lines), "key": self.key}

    @classmethod
    def from_json(cls, d: dict) -> CoverTitle:
        return cls(tuple(str(x) for x in d.get("lines") or [] if str(x)), str(d.get("key") or ""))


def width(text: str) -> float:
    return sum(0.6 if c.isascii() else 1.0 for c in text)


def _clean(value) -> str:
    return str(value or "").strip().strip(DROP)


def usable(title: CoverTitle, source: str) -> bool:
    """程序能判断的：放得下、不是空话、数字视频里都有。"""
    text = "".join(title.lines)
    if not title.lines or any(not x or width(x) > LINE_MAX for x in title.lines) or EMPTY.search(text):
        return False
    known = set(NUMBER.findall(source))
    return all(n in known for n in NUMBER.findall(text))


def fallback(name: str) -> CoverTitle:
    """没有模型时用视频原来的标题：取开头能放下的两小句，一句太长就从中间分两行。"""
    parts = [p for p in SPLIT.split(name) if p]
    if not parts:
        return CoverTitle(())
    if len(parts) > 1 and all(width(p) <= LINE_MAX for p in parts[:2]):
        return CoverTitle(tuple(parts[:2]), parts[1])
    first = parts[0]
    if width(first) <= LINE_MAX:
        return CoverTitle((first,), first)
    tokens = re.findall(r"[A-Za-z0-9.%]+|.", first)
    lines: list[str] = []
    cur = ""
    goal = min(LINE_MAX, max(width(first) / 2, 1))
    for t in tokens:
        if cur and width(cur + t) > min(LINE_MAX, goal + 0.5 if not lines else LINE_MAX):
            lines.append(cur)
            cur = ""
            if len(lines) == 2:
                break
        cur += t
    if cur and len(lines) < 2:
        lines.append(cur)
    return CoverTitle(tuple(lines), lines[-1])


def write(name: str, content: str, ask: Ask | None) -> list[CoverTitle]:
    """最好的在最前；至少有一个（退回原标题）。name：视频的标题；content：说的话、总结。"""
    plain = fallback(name)
    spare = [plain] if plain.lines else []
    if ask is None or not (name or content):
        return spare
    about = f"视频标题：{name}\n视频内容：\n{content[:CONTENT_MAX]}"
    got = ask(WRITE, about) or {}
    rows: list[CoverTitle] = []
    for r in got.get("titles") or []:
        if not isinstance(r, dict):
            continue
        lines = tuple(x for x in (_clean(r.get("l1")), _clean(r.get("l2"))) if x)
        key = _clean(r.get("key"))
        t = CoverTitle(lines, key if len(key) > 1 and any(key in x for x in lines) else lines[-1] if lines else "")
        if usable(t, about) and all(t.lines != x.lines for x in rows):
            rows.append(t)
    if not rows:
        return spare
    listed = "\n".join(f"{i}. {' / '.join(t.lines)}" for i, t in enumerate(rows, 1))
    judged = ask(JUDGE, f"{about}\n\n标题：\n{listed}") or {}
    ranked = []
    for s in judged.get("scores") or []:
        try:
            i, marks = int(s["n"]) - 1, [float(s[k]) for k in ("pull", "natural")]
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= i < len(rows) and s.get("true") is True and marks[1] >= NATURAL_MIN:
            ranked.append((marks[0], marks[1], -i, rows[i]))
    best = [t for *_, t in sorted(ranked, key=lambda x: x[:3], reverse=True)]
    return list(dict.fromkeys(best))[:KEEP] or spare
