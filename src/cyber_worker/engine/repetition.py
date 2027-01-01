"""写着写着来回说同样的话（degenerate repetition）：找出从哪里开始卡住，好马上停下、留住前面写好的。
一字不差的循环由 infra/llm/client.looping 认；这里认变着说法的：最近写的一段几乎全是前面写过的字句。"""
from __future__ import annotations

import json
import re

GRAM = 8        # 几个字一组，看这一组前面写过没有
WINDOW = 400    # 看最近这么多字
STUCK = 0.85    # 这么多成是写过的 = 卡住。实测正常的长回答最高 0.6，卡住的是 1.0
FRESH = 0.06    # 后面的新内容不到这么多：从这里起都是在绕
NEW_NUMBERS = 4  # 最后一段里有这么多个前面没出现过的数：是在写新的记录
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_KEY = re.compile(r'"\w+"\s*:|https?://[^\s"\\]+|\\[nrt]')  # JSON 的字段名、网址、换行：重复是正常的
_SKIP = re.compile(r"[\s\d\W_]")


def stuck_at(text: str) -> int:
    """从第几个字开始卡住；没卡住是 -1。只看末尾：卡住了才停，中间重复过又写下去的不算。"""
    masked = _KEY.sub(lambda m: " " * len(m[0]), text)
    where = [i for i, c in enumerate(masked) if not _SKIP.match(c)]
    if len(where) < WINDOW + GRAM:
        return -1
    words = "".join(masked[i] for i in where)
    seen: set[str] = set()
    old = []
    for i in range(len(words) - GRAM + 1):
        gram = words[i:i + GRAM]
        old.append(gram in seen)
        seen.add(gram)
    if len(old) < WINDOW or sum(old[-WINDOW:]) < WINDOW * STUCK or _new_records(text, where[len(old) - WINDOW]):
        return -1
    start, share = len(old) - WINDOW, sum(old[-WINDOW:])
    while start > 0:  # 往回找到这一段开始重复的地方
        share += old[start - 1] - old[start + WINDOW - 1]
        if share < WINDOW * STUCK:
            break
        start -= 1
    left = len(old) - start
    fresh = left - sum(old[start:])  # 句式相同的清单，后几条也有不少重复的字：往后挪到几乎不再有新内容的地方
    while left > WINDOW // 2 and fresh > left * FRESH:
        fresh -= not old[start]
        start, left = start + 1, left - 1
    return where[start]


def _new_records(text: str, start: int) -> bool:
    """最后这一段是一条条格式一样的记录（日程、流水、名单）：字是重复的，日期、金额一直是新的，不是卡住。"""
    before = set(_NUMBER.findall(text[:start]))
    return len(set(_NUMBER.findall(text[start:])) - before) >= NEW_NUMBERS


_ANSWER = re.compile(r'"(?:result|answer)"\s*:\s*"')


def written(text: str) -> str:
    """卡住之前写好的那部分回答，断在整行。text 可以是还没写完的 JSON（工具参数）。"""
    at = stuck_at(text)
    head = text[:at] if at >= 0 else text
    if m := _ANSWER.search(head):
        head = head[m.end():].rstrip("\\")
        try:
            head = json.loads(f'"{head}"')
        except ValueError:
            head = head.replace("\\n", "\n").replace('\\"', '"')
    elif head.lstrip().startswith("{"):
        return ""  # 别的工具的参数：半截没法接着用
    return head.rsplit("\n", 1)[0].strip() if "\n" in head else ""
