"""去 AI 味（de-AI rewrite）：tells.find 找到毛病才问模型，只改那几处，其余照旧。

改完程序再核对一遍：数字、链接、表情包的位置一个不能少，长度不能差太多，毛病要真的少了；
不满足就用原来的（宁可带点 AI 腔，也不能改出错来）。
"""

from __future__ import annotations

import re
from collections.abc import Callable

from cyber_worker.engine.links import find_links
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.voice.humanize import STICKER_MARK, plain
from cyber_worker.engine.voice.occasions import CHAT, Occasion
from cyber_worker.engine.voice.tells import Tell, find

PROMPT = """下面是一段要发出去的话（{name}），读起来像 AI 写的。按列出的毛病改成真人在{name}里会写的样子。
写法：{rules}
只改列出的这几处毛病，别的地方能不动就不动：意思、事实、数字、链接、人名、语气和情绪都照旧，不加新内容、不加表情。
不删内容：原来列了几样（几本书、几个步骤、几个地方）就还是几样，书名号、引号里的一个都不能少。
空一行表示分成两条消息，原来空行的地方照样留着；「{mark}」原样留在原来的位置。
{layout}只回一个 JSON 对象：{{"text": "改好的话"}}"""
LAYOUT = ("这段话带排版标记（# 小标题、**加粗**、- 和 1. 清单、> 引用、``` 代码块、| 表格）："
          "每个标记原样留在原来那一行，行数和顺序不变，代码块里的一个字不改，只改标记后面的字。\n")
LONG = 500       # 比这长的回答只重写有毛病的那几行，不整份过一遍模型
SHORTER = 0.4   # 改完不能比原来短这么多以上（删光了）
LONGER = 1.3    # 也不能长这么多以上（加戏）
_DIGITS = re.compile(r"\d+")
_NAMED = re.compile(r"《[^》]+》|「[^」]+」|“[^”]+”")  # 书名、引的原话


def keeps_facts(before: str, after: str) -> bool:
    """数字、链接、表情包标记一个不少，长度在合理范围内。"""
    if sorted(_DIGITS.findall(before)) != sorted(_DIGITS.findall(after)):
        return False
    if sorted(find_links(before)) != sorted(find_links(after)):
        return False
    if sorted(_NAMED.findall(before)) != sorted(_NAMED.findall(after)):
        return False
    if before.count(STICKER_MARK) != after.count(STICKER_MARK):
        return False
    return len(before) * SHORTER <= len(after) <= max(len(before) * LONGER, len(before) + 6)


_MARKER = re.compile(r"^\s*(#{1,6}\s|[-*•]\s|\d+[.、)]\s?|>|```|\|)", re.M)
_FENCED = re.compile(r"(?ms)^\s*```.*?^\s*```")


def layout(text: str) -> list[str]:
    """排版骨架：每一行开头的标记（小标题、清单、引用、代码、表格）按顺序，加上代码块的原文。"""
    marks = [m.group(1).strip()[:3] for line in text.splitlines() if (m := _MARKER.match(line))]
    return [*marks, *_FENCED.findall(text), f"**{text.count('**')}"]  # 加粗也算排版：改丢了就不用


def rich(text: str) -> bool:
    return bool(_MARKER.search(text) or _FENCED.search(text)) or "**" in text


def deai(llm: LLM, text: str, tells: list[Tell], occasion: Occasion = CHAT, said: str = "") -> str:
    """请模型按 tells 改一遍。改坏了、毛病没少、排版变了、读不懂就照原样返回。"""
    listed = "\n".join(f"- {t.kind}：「{t.hit}」→ {t.fix}" for t in tells)
    lines = ([f"对方说的：{said}"] if said else []) + [f"要改的话：\n{text}", f"毛病：\n{listed}"]
    shaped = rich(text)
    raw = ask_json(llm, [Message("system", PROMPT.format(name=occasion.name, rules=occasion.rules, mark=STICKER_MARK,
                                                         layout=LAYOUT if shaped else "")),
                         Message("user", "\n\n".join(lines))], temperature=0.3, think=False)
    fixed = str((raw or {}).get("text") or "").strip()
    if not fixed or not keeps_facts(text, fixed) or len(find(plain(fixed), occasion)) >= len(tells):
        return text
    if shaped and layout(fixed) != layout(text):  # 小标题、清单、代码块被拆了：宁可留着 AI 腔
        return text
    return fixed


def polish(llm: LLM | None, text: str, occasion: Occasion = CHAT, said: str = "") -> str:
    """要发出去的话去 AI 味：没毛病（大多数时候）不多问模型。"""
    if llm is None or not text.strip():
        return text
    tells = find(text, occasion)
    return deai(llm, text, tells, occasion, said) if tells else text


def on_lines(text: str, hits: list[str], rewrite: Callable[[str], str]) -> str:
    """长回答只把有毛病的那几行交给 rewrite，改好放回原位；行数变了、找不到是哪几行就照原样。"""
    if len(text) <= LONG:
        return rewrite(text)
    lines = text.split("\n")
    at = [i for i, line in enumerate(lines) if any(h and h in x for h in hits for x in (line, plain(line)))]
    if not at:
        return text
    fixed = rewrite("\n".join(lines[i] for i in at)).split("\n")
    if len(fixed) != len(at):
        return text
    for i, line in zip(at, fixed, strict=True):
        lines[i] = line
    return "\n".join(lines)


def polish_answer(llm: LLM | None, text: str, said: str = "") -> str:
    """干活做完给用户的回答去 AI 味：有排版的只查字（标记先去掉再找毛病），改的时候排版原样留着。"""
    if llm is None or not text.strip():
        return text
    tells = find(plain(text), CHAT)
    return on_lines(text, [t.hit for t in tells], lambda part: deai(llm, part, tells, CHAT, said)) if tells else text
