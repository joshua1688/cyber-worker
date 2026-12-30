"""猜用户的下一句（next-prompt suggestion）：回答给出去以后单独问一次模型，不占回答的时间，也不和回答抢注意力。

猜出一条 = 有把握，灰着写在输入框里；两三条 = 看用户想要哪个，给选项；一条没有 = 没有自然的下一步，什么都不显示。
会发给别人、花钱、删东西的由程序挡掉，不看模型怎么说。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.planner.prompt import as_data
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.request_match import same_request

PROMPT = Path(__file__).parent / "prompts" / "next_prompt.md"
TIP_MAX = 40        # 一条最多几个字：再长就不像随手打的一句话
OPTIONS_MAX = 3
ROUNDS = 4          # 往前给几轮对话
SAID_MAX = 1200     # 每轮的回答最多给多少字
TRACE_LINES = 6     # 这件事最后几步
LINE_HEAD, LINE_TAIL = 160, 200  # 每步留头尾：结果里的线索常写在末尾
MAX_SECONDS = 40
# 只在程序数出「这件事是常做的」时才问这一栏，别的时候不提
ROUTINE_ASK = """程序数出来的：{fact}。
所以这次要多答一栏 "auto"，先答它再答 next（next 不重复它的意思）：用户会怎么说，让助手以后自动做这件事。
先想这件事是不是隔一段时间就有新内容、每次都要重新看（新闻、天气、有没有新消息、有没有更新）：
- 到点看一次就够的，写每天几点做（照上面说的钟点；没说就不写钟点），做什么写清楚。
- 等别人发来、等它变化的，写让助手盯着，有新的告诉他。
- 做完就完的（算数、玩游戏、处理某一个文件），或者「助手现在的样子」里已经有同样的定时、监控：写 ""。
这次回的 JSON：{{"kind": "…", "fix": "", "auto": "用户会说的话，或者空", "next": [{{"from": "…", "say": "…"}}]}}"""
QUOTE_MIN = 2       # 出处至少几个字

# 替用户起头也不合适的事
_RISKY = re.compile(r"删|清空|卸载|付款|支付|付钱|购买|帮我买|下单|转账|充值|发布|发表|群发|去评论|评论一下|"
                    r"发给(?!我)|发送(?!给我)|(?:帮我|替我|去|就|给[^，。]{1,8})回复|^回复|回复(?:一下|[他她])|回[他她]|"
                    r"帮我回(?![答忆顾到家])|告诉(?!我)|转告|私信|(?:跟|和|给)[^，。]{1,8}说一?[声下句]|"
                    r"发(?:一?[条个])?(?:消息|微信|短信|邮件|评论|朋友圈|动态|帖)|\bsend\b", re.I)
# 助手自己的口吻，不是用户会打的字
_OUR_VOICE = re.compile(r"^(确实|你说得对|说得对|好的|好嘞|收到|明白|没问题|嗯|要不要我|需要我)")


@dataclass(frozen=True)
class NextPrompt:
    suggest: str = ""               # 有把握的那一句
    options: tuple[str, ...] = ()   # 几种都可能：让用户挑
    routine: bool = False           # 里面有「这件常做的事以后自动做」

    def __bool__(self) -> bool:
        return bool(self.suggest or self.options)


def usable(tip: object, said: tuple[str, ...]) -> str:
    """能给用户看的一句；不合适返回空。"""
    words = " ".join(str(tip or "").split()) if isinstance(tip, str) else ""
    if not words or len(words) > TIP_MAX or _RISKY.search(words) or _OUR_VOICE.match(words):
        return ""
    return "" if any(same_request(words, x) for x in said) else words


def _letters(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).casefold()


def grounded(quote: object, source: str) -> bool:
    """这条建议的出处在不在给模型的原文里：对不上就是凭空想的。标点、空白、大小写不计较。"""
    words = _letters(quote) if isinstance(quote, str) else ""
    return len(words) >= QUOTE_MIN and words in _letters(source)


def _clip(line: str) -> str:
    return line if len(line) <= LINE_HEAD + LINE_TAIL else f"{line[:LINE_HEAD]} …… {line[-LINE_TAIL:]}"


def predict(llm: LLM, history: tuple[tuple[str, str], ...], trace: tuple[str, ...] = (),
            abilities: tuple[str, ...] = (), now: str = "", routine: str = "") -> NextPrompt:
    """history：最近几轮（用户说的, 助手回的），最后一轮就是刚做完的这件；trace：这件事一步步做了什么。
    now：助手现在的个性、设置、定时、监控；routine：这件事是常做的（routine.describe 的那句事实）。"""
    rounds = history[-ROUNDS:]
    if not rounds or not rounds[-1][0]:
        return NextPrompt()
    talk = "\n".join(line for you, me in rounds for line in ((f"用户：{you}" if you else ""), f"助手：{me[-SAID_MAX:]}") if line)
    parts = [f"最近的对话（最后一轮是刚刚的）：\n{as_data(talk)}"]
    if trace:
        parts.append(f"这件事做的过程（最后几步）：\n{as_data(chr(10).join(map(_clip, trace[-TRACE_LINES:])))}")
    else:  # 光答应「那我少说点」不等于改了
        parts.append("这件事做的过程：助手只说了话，没有动手做任何事，个性和设置都没改。")
    if now:
        parts.append(f"助手现在的样子：\n{as_data(now)}")
    can = "、".join(abilities)
    parts.append("助手办得到的：上网查、打开网页和程序操作、下载视频、分析和剪辑视频、读文件、定时做事、盯着内容变化"
                 + (f"；还有：{can}" if can else ""))
    if routine:
        parts.append(ROUTINE_ASK.format(fact=routine))
    raw = ask_json(llm, [Message("system", PROMPT.read_text(encoding="utf-8").strip()), Message("user", "\n\n".join(parts))],
                   temperature=0, think=False, max_seconds=MAX_SECONDS)
    found = raw.get("next") if isinstance(raw, dict) else None
    said = tuple(you for you, _ in rounds if you)
    source = "\n".join((*rounds[-1], *trace, now))  # 出处只认刚做完的这件和助手现在的样子，更早的事不翻出来
    auto = usable(raw.get("auto"), said) if routine and isinstance(raw, dict) else ""
    tips: list[str] = [auto] if auto else []
    for one in found if isinstance(found, list) else []:
        if not isinstance(one, dict) or not grounded(one.get("from"), source):
            continue
        tip = usable(one.get("say"), said)
        if tip and not any(same_request(tip, x) for x in tips):
            tips.append(tip)
    if len(tips) == 1:
        return NextPrompt(suggest=tips[0], routine=bool(auto))
    return NextPrompt(options=tuple(tips[:OPTIONS_MAX]), routine=bool(auto))
