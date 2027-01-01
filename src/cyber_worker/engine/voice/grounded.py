"""成稿有没有依据（faithfulness check）：给视频写的文案，资料里没有的经过、事实不能写成发生过的。

数字、书名由 compose.invented 用程序查；「中间没剪」「卡了好久」这类没有数字的说法，请模型对着资料逐句看一遍。
模型指出来的必须是成稿里原样有的字，不然不算。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

_HYPERBOLE = "用夸张、比喻说做的人累成什么样、多拼命、多上头，也算说他当时怎样。\n"
PROMPT = """核对一条要发出去的文案有没有编造。你会看到资料（附了图的，图里看得到的也算资料）和成稿。
找出成稿里说成事实、资料里却没有依据的地方。
要有依据的：发生了什么、怎么发生的、做的人当时怎样、视频是怎么拍怎么剪的、有没有声音，
里面的东西叫什么名字（带 # 的话题也算）。这些都要资料里写着才算有依据。
画面角上的水印是录像软件、平台或作者的标记，不能当成里面那样东西的名字。
用夸张、比喻说做的人累成什么样、多拼命、多上头，也算说他当时怎样。
看的人的感受、评价、语气、邀请别人看，不是事实，不用指出来；换个说法讲资料里有的事，也不用指出来。
只回一个 JSON 对象：{"made_up": ["成稿里那几个字，原样抄"]}，没有就 {"made_up": []}。"""
SHOWN = 3


def unsupported(llm: LLM, given: str, text: str, images: tuple[bytes, ...] = (), joking: bool = False) -> list[str]:
    """成稿里没有依据的说法，原样的字；没有（或模型答不上来）是空的。joking：一听就是玩笑、比喻的不算。"""
    rules = PROMPT.replace(_HYPERBOLE, "一听就知道是玩笑、比喻、夸张、自嘲的，不用指出来。\n") if joking else PROMPT
    ask = f"资料：\n{given}\n\n成稿：\n{text}"
    raw = ask_json(llm, [Message("system", rules), Message("user", ask, images=images)], temperature=0)
    found = raw.get("made_up") if isinstance(raw, dict) else None
    return [q for x in found or [] if isinstance(x, str) and len(q := x.strip().strip("「」\"")) >= 2 and q in text][:SHOWN]


UNSAID = """用户请人代写一份稿子（致辞、信、申请、检讨、自我介绍……）。你会看到用户说过的话和写好的稿子。
找出稿子里替用户编出来的具体的事：发生过的经过、小时候的事、谁说过的原话、第几次见面、时间、地点、数量、名字、身份，
已经办好了什么、安排给了谁、答应对方什么，
用户没说过，别人又会当真的。
祝福、感谢、感受、决心、劝人的话、客套话、一听就是玩笑的，不是具体的事，不用指出来。
留着让用户自己填的空（____、【】）也不用指出来。
只回一个 JSON 对象：{"made_up": ["稿子里那几个字，原样抄，每处不超过 20 个字"]}，没有就 {"made_up": []}。"""
UNSAID_SHOWN = 6
_YEAR = re.compile(r"\d{4}\s*年")  # 用户只说几月几号，补全年份不算编


_SHARED = 0.6  # 两个字两个字地比，这么多都在同一个来源里，就算那里写着


def backed(quote: str, sources: Iterable[str]) -> bool:
    """这处说法是查来的网页里写着的，不是编的。"""
    q = re.sub(r"\W+", "", quote)
    pairs = {q[i:i + 2] for i in range(len(q) - 1)}
    return bool(pairs) and any(sum(p in s for p in pairs) >= _SHARED * len(pairs)
                               for s in (re.sub(r"\W+", "", x) for x in sources))


def unsaid(llm: LLM, said: str, text: str) -> list[str]:
    """代写的稿子里用户没说过的具体的事，原样的字；没有（或模型答不上来）是空的。"""
    raw = ask_json(llm, [Message("system", UNSAID), Message("user", f"用户说过的：\n{said}\n\n稿子：\n{text}")], temperature=0)
    found = raw.get("made_up") if isinstance(raw, dict) else None
    quotes = [x.strip().strip("「」\"") for x in found or [] if isinstance(x, str)]
    return [q for q in quotes if len(q) >= 4 and q in text and not _YEAR.fullmatch(q)][:UNSAID_SHOWN]
