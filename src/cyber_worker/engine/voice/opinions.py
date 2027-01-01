"""回答里转述的好评、差评（reported opinions）：查来的原文里真有人这么说才留着。

编出来的评价读着很像真的，用户会照它花钱，所以对着原文逐行核对；没人说过的那几行由程序删掉、写明没查到。
"""
from __future__ import annotations

import re
from collections.abc import Sequence

from cyber_worker.engine import passages
from cyber_worker.engine.cite import NOT_FOUND, Sources, strip
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

_TOPIC = re.compile(r"好评|差评|吐槽|评价|口碑|槽点|(?:用户|网友|买家|大家|家长|住客)(?:都|怎么|的)?(?:说|反馈|评论|体验)")
_SAID = re.compile(r"(?:有人|部分人|不少人|很多人|网友|老?用户|买家|买过的人?|家长|住客)"
                   r"[^，。；\n]{0,6}(?:说|觉得|反映|反馈|吐槽|认为|抱怨|评价)")
_HEAD = re.compile(r"\s*#{1,6}\s|\s*\*\*[^*]+\*\*\s*[：:]?\s*$|[^|\n]{1,30}[：:]\s*$|[^-*|\n，。；！？：:]{2,16}\s*$")
_BIG = re.compile(r"\s*#{1,6}\s|[^-*|\n，。；！？：:]{2,16}\s*$")  # 大一级的标题；没写井号的短短一行也算
_ITEM = re.compile(r"\s*(?:[-*•]|\d+[.、)])\s+")
LINE_MIN = 6
ROOM, EACH = 9000, 1800
NOBODY = "没查到真实的用户评价，不替别人编"

PROMPT = """核对回答里转述别人评价的地方（好评、差评、吐槽、网友和用户的说法、口碑、百分之几的人觉得怎样）。
你会看到查到的原文和回答里的这几行。
找出原文里没有人这么说过的：只有标题里的问句、商家的介绍、成分的功效，都不算有人说过；
原文里有人说过、只是换了说法的，不用指出来；写着没查到的不用指出来。
只回一个 JSON 对象：{"made_up": ["那一行原样抄，每处不超过 24 个字"]}，没有就 {"made_up": []}。"""


def reported(answer: str) -> list[int]:
    """哪几行在转述别人的评价：写在「好评」「差评」这类标题下面的，和「有人说」「网友觉得」的。"""
    out, inside, outer = [], False, False
    for i, line in enumerate(answer.split("\n")):
        if _HEAD.match(line):
            mine = bool(_TOPIC.search(line))
            if _BIG.match(line):
                outer = mine
            inside = mine or (outer and not _BIG.match(line))
            continue
        if len(strip(line).strip()) < LINE_MIN or NOT_FOUND.search(line):
            continue
        lead = _ITEM.sub("", line)[:12]
        if inside or _SAID.search(line) or (_ITEM.match(line) and re.match(r"\W*(?:好评|差评|吐槽|口碑)", lead)):
            out.append(i)
    return out


def _evidence(sources: Sources, want: str, extra: Sequence[str]) -> str:
    texts = [s.text for s in sources.items if not s.gone] + [x for x in extra if x]
    parts = [passages.pick(t, f"用户 评价 好评 差评 觉得 {want}", EACH)[0] if len(t) > EACH else t for t in texts]
    out, room = [], ROOM
    for p in sorted(parts, key=lambda p: -len(re.findall(r"评|用户|觉得|好用|买", p))):
        if room <= 0:
            break
        out.append(p[:room])
        room -= len(p)
    return "\n\n".join(out)


def _bare(text: str) -> str:
    return re.sub(r"\W+", "", strip(text))


def checked(llm: LLM, answer: str, sources: Sources, extra: Sequence[str] = ()) -> str:
    """去掉没人说过的评价。没有转述、模型答不上来的，原样还回去。"""
    rows = reported(answer)
    if not rows:
        return answer
    lines = answer.split("\n")
    asked = "\n".join(strip(lines[i]).strip() for i in rows)
    raw = ask_json(llm, [Message("system", PROMPT),
                         Message("user", f"原文：\n{_evidence(sources, asked, extra)}\n\n回答里的几行：\n{asked}")],
                   temperature=0)
    found = raw.get("made_up") if isinstance(raw, dict) else None
    quotes = [q for x in found or [] if isinstance(x, str) and len(q := _bare(x)) >= LINE_MIN]
    bad = {i for i in rows if any(q in _bare(lines[i]) or _bare(lines[i]) in q for q in quotes)}
    drop = {i for i in bad if _ITEM.match(lines[i])}
    out: list[str] = []
    for i, line in enumerate(lines):
        if i not in drop:
            out.append(line)
        elif i - 1 not in drop and _emptied(lines, i, drop):
            out.append(f"{_ITEM.match(line)[0]}{NOBODY}")  # type: ignore[index]
    text = "\n".join(out)
    if left := [_ITEM.sub("", strip(lines[i])).strip(" *|")[:24] for i in sorted(bad - drop)]:
        text = f"{text.rstrip()}\n\n「{'」「'.join(left[:3])}」没查到谁这么说过，别当真。"
    return text


def _emptied(lines: list[str], at: int, drop: set[int]) -> bool:
    """这一段列的几条是不是全删了：删完要写一句没查到，不留空标题。"""
    block = [at]
    for step in (-1, 1):
        i = at + step
        while 0 <= i < len(lines) and (not lines[i].strip() or _ITEM.match(lines[i])):
            if lines[i].strip():
                block.append(i)
            i += step
    return all(i in drop for i in block)
