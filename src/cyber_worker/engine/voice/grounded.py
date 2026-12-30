"""成稿有没有依据（faithfulness check）：给视频写的文案，资料里没有的经过、事实不能写成发生过的。

数字、书名由 compose.invented 用程序查；「中间没剪」「卡了好久」这类没有数字的说法，请模型对着资料逐句看一遍。
模型指出来的必须是成稿里原样有的字，不然不算。
"""

from __future__ import annotations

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
