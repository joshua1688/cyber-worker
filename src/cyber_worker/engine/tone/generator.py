"""看一条新内容：值不值得回，值得就按用户的风格写草稿。草稿只进审核，这里不发任何东西。

提示词教模型该怎么做（engine/prompts/reply.md），硬规矩在这里拦：
不想理的人连模型都不告诉，太长、提到 AI 的草稿不要，读不懂的回答就是没有结论。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.voice import occasions
from cyber_worker.engine.voice.deliverable import blank
from cyber_worker.engine.voice.rewrite import polish

PROMPT = Path(__file__).parent.parent / "prompts" / "reply.md"
CLAIMS_HUMAN = ("真人", "不是AI", "不是机器人", "是人", "活人")  # 被问是不是 AI：可以打岔，不能明说假话
GIVE_AWAY = ("作为AI", "作为一个AI", "人工智能", "AI助手", "我是助手", "数字分身", "大模型")


@dataclass(frozen=True)
class Persona:
    """只放写草稿要用的部分，不把 persona.md 整个发过去。"""

    name: str = ""  # 用户在这些群里的名字：分得清 @ 的是不是用户
    style: str = ""
    interests: str = ""
    boundaries: str = ""
    never_people: tuple[str, ...] = ()
    max_chars: int = 30


@dataclass(frozen=True)
class Item:
    platform: str
    where: str
    who: str
    said: str
    before: tuple[str, ...] = ()  # 前面几句，只给理解这句话要用的
    occasion: str = "chat"  # 在哪种场合回（engine/voice/occasions：chat 私聊、group 群聊、comment 评论……）
    aim: str = ""  # 代聊定好的这一条要做什么（engine/wingman.aim）：有它就一定要写


@dataclass(frozen=True)
class Draft:
    reply: bool
    why: str
    text: str = ""
    check: str = ""  # 要用户核对的事


@dataclass(frozen=True)
class Edit:
    draft: str
    final: str


NEVER = Draft(False, "这个人在你的不回名单里")


def describe(p: Persona, item: Item, edits: tuple[Edit, ...] = ()) -> str:
    lines = [f"用户的名字：{p.name or '没写'}", f"语言风格：{p.style or '没有特别要求'}（不超过 {p.max_chars} 字）",
             f"感兴趣：{p.interests or '没写'}", f"边界：{p.boundaries or '没写'}"]
    if edits:
        lines.append("用户改过的草稿：")
        lines += [f"- 原来写「{e.draft}」，用户改成「{e.final}」" for e in edits]
    if item.before:
        lines.append("前面的话：" + " / ".join(item.before))
    place = occasions.of(item.occasion)
    lines += [f"内容：{item.platform} · {item.where}，" + (f"{item.who} 说「{item.said}」" if item.said else
                                                    f"{item.who} 这会儿没说话，是用户主动给 {item.who} 发一句"),
              f"这是{place.name}，写法：{place.rules}"]
    if item.aim:  # 代聊：要不要回已经定了，照这一步的意思用自己的话写，不照抄
        lines += [item.aim, "这一条要写（reply 写 true），照上面的意思、用用户的说话方式自己写。只回 JSON。"]
    else:
        lines.append("值不值得回？只回 JSON。")
    return "\n".join(lines)


# 把号码、账号说成了定论：「微信就是手机号」「我手机号是 138…」
_CONTACT = re.compile(r"(?:微信|QQ|手机|电话|账|帐)号?(?:号码)?(?:就)?(?:是|同)|"
                      r"(?:微信|QQ)?(?:和|跟)?(?:手机|电话)号?(?:同号|一样的?号)|"
                      r"(?<!\d)1[3-9]\d{9}(?!\d)", re.I)


def made_up_contact(text: str, item: Item) -> str:
    """替用户报了联系方式，而给模型的聊天里没有这句：返回那几个字，没有是空的。"""
    known = "\n".join((item.said, *item.before))
    return next((m[0] for m in _CONTACT.finditer(text) if m[0] not in known), "")


def problem(raw: dict, p: Persona) -> str:
    """草稿有什么不能用的。没问题返回空字符串。"""
    if not isinstance(raw.get("reply"), bool):
        return "reply 要写 true 或 false"
    if not raw["reply"]:
        return ""
    text = str(raw.get("text", "")).strip()
    if not text:
        return "要回的话 text 不能空"
    if len(text) > p.max_chars:
        return f"草稿 {len(text)} 字，不能超过 {p.max_chars} 字，写短一点"
    squeezed = text.replace(" ", "")
    if any(w in squeezed for w in GIVE_AWAY):
        return "不能提 AI、助手、分身，就是用户本人在说话"
    if any(w in squeezed for w in CLAIMS_HUMAN):
        return "不要说自己是真人，用反问或开玩笑带过"
    return ""


def draft(llm: LLM, p: Persona, item: Item, edits: tuple[Edit, ...] = (), *, retries: int = 1,
          deai: bool = True) -> Draft | None:
    """None = 没有结论，就当不回。"""
    if item.who in p.never_people:  # 名单上的人：内容不发给模型
        return NEVER
    prompt = PROMPT.read_text(encoding="utf-8")
    messages = [Message("system", prompt), Message("user", describe(p, item, edits))]
    for attempt in range(retries + 1):
        raw = ask_json(llm, messages, temperature=0.3)
        if raw is None:
            return None
        why = problem(raw, p)
        if not why and raw["reply"] and (made := made_up_contact(str(raw.get("text", "")), item)):
            why = f"「{made}」是编的：你不知道用户的联系方式，先接住对方的话，说等下发，不说号码是什么"
        if not why:
            yes = raw["reply"]
            text = str(raw.get("text", "")).strip() if yes else ""
            if text and deai:  # 去 AI 腔；改完不合规矩（太长、提到 AI）就用原来的
                better = polish(llm, text, occasions.of(item.occasion), said=item.said)
                text = better if not problem({**raw, "text": better}, p) else text
            check = str(raw.get("check", "")).strip() if yes else ""
            if left := blank(text):  # 只有用户自己知道的事：标出来让他填，开了自动发也不会就这么发出去
                check = check or f"「{left}」这里要你自己填"
            return Draft(yes, str(raw.get("why", "")), text, check)
        if attempt < retries:
            messages = [*messages, Message("user", f"这个回答不能用：{why}。重新回答，只回 JSON。")]
    return None
