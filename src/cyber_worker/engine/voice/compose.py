"""写一条要发出去的内容（surface realization）：评论、发帖、朋友圈，发到哪个平台都是这一套。

助手（planner）只定「想表达什么」和配什么图、视频；成稿在这里按人格、场合和平台规格（engine/voice/platforms）写，
写完去 AI 味，再交给审核。硬规矩在 problem 里拦：太长、提到 AI、标题和话题合不合这个平台、该带视频没带。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.tone.generator import CLAIMS_HUMAN, GIVE_AWAY, Edit, Persona
from cyber_worker.engine.tone.generator import PROMPT as _REPLY_PROMPT
from cyber_worker.engine.voice import occasions, platforms
from cyber_worker.engine.voice.rewrite import polish

PROMPT = _REPLY_PROMPT.parent / "compose.md"
TAG_MAX = 12
IMAGES_MAX = 4     # 一次给模型看几张图
_TAG = re.compile(r"#\S+")
# 配的图、视频就在这条里：说「那个视频」看的人会以为是别处的（指示语 deixis 用错）
_THAT_MEDIA = re.compile(r"那(?:个|段|条|部|张|几张|些)[^，。！？、,.!?\s]{0,10}?(?:视频|片子|短片|图片?|照片|截图)"
                         r"|那(?:视频|图片?|照片)")
# 具体事实：数字（带单位的也算）、书名号里的名字。想表达和原帖里都没有、又没配图可看，就是编的
_FACT = re.compile(r"\d+(?:\.\d+)?|《[^》]+》|"
                   r"[一二两三四五六七八九十百千半几]+[多来]?个?(?:分钟|小时|点|天|周|个月|年|块|元|公里|米|岁|斤|度)")
_VAGUE = re.compile(r"^(?:几|半|一)(?:点|天|年)$")  # 「一点」「几天」「半天」是说法，不是数


class Refused(Exception):
    """不写：评论的是用户不理的人。"""


@dataclass(frozen=True)
class Media:
    kind: str           # image / video
    path: str
    note: str = ""      # 视频分析过的总结、时长：模型看不了视频，靠这句知道里面是什么
    seconds: float = 0  # 视频多长（不知道 = 0）


@dataclass(frozen=True)
class Brief:
    occasion: str       # comment / post / moments（engine/voice/occasions）
    gist: str           # 想表达的意思（助手定的，不是成稿）
    platform: str = ""
    post_who: str = ""  # 评论的那条是谁发的
    post_text: str = ""
    media: tuple[Media, ...] = ()


@dataclass(frozen=True)
class Composed:
    text: str
    title: str = ""
    tags: tuple[str, ...] = ()


def describe(p: Persona, brief: Brief, edits: tuple[Edit, ...] = ()) -> str:
    place, where = occasions.of(brief.occasion), platforms.find(brief.platform)
    limit = limit_of(p, brief)
    lines = [f"用户的名字：{p.name or '没写'}", f"语言风格：{p.style or '没有特别要求'}",
             f"感兴趣：{p.interests or '没写'}", f"边界：{p.boundaries or '没写'}"]
    if edits:
        lines.append("用户改过的草稿：")
        lines += [f"- 原来写「{e.draft}」，用户改成「{e.final}」" for e in edits]
    lines.append(f"这是哪种场合：{where.name + ' · ' if where.name else ''}{place.name}。"
                 f"写法：{platforms.rules(where, brief.occasion)}（正文不超过 {limit} 字）")
    if brief.post_text or brief.post_who:
        lines.append(f"要评论的那条：{brief.post_who or '对方'} 发的「{brief.post_text}」")
    for m in brief.media:
        kind = "视频" if m.kind == "video" else "图片"
        lines.append(f"配{kind}" + (f"：{m.note}" if m.note else ""))
    if any(m.kind == "image" for m in brief.media):
        lines.append("配的图片附在这条消息里，你看得到")
    lines.append(f"想表达：{brief.gist}")
    lines.append("只回 JSON。")
    return "\n".join(lines)


def limit_of(p: Persona, brief: Brief) -> int:
    """正文最多几个字：发帖看平台（朋友圈 140、推特 280……），认不出的平台和评论看场合，都没有就按人格的话量。"""
    place, where = occasions.of(brief.occasion), platforms.find(brief.platform)
    if brief.occasion in ("post", "moments") and where in platforms.PLATFORMS:
        return where.max_chars
    return place.max_chars or p.max_chars


def tags_of(raw) -> tuple[str, ...]:
    items = raw if isinstance(raw, list) else _TAG.findall(str(raw or ""))
    out: list[str] = []
    for t in items:
        t = str(t).strip().lstrip("#＃").strip()
        if t and t not in out:
            out.append(t)
    return tuple(out)


def problem(raw: dict, p: Persona, brief: Brief) -> str:
    """成稿有什么不能用的；没问题返回空字符串。"""
    place, where = occasions.of(brief.occasion), platforms.find(brief.platform)
    posting = brief.occasion in ("post", "moments")
    wants_title = posting and where.title
    allows_tags = posting and place.tags and where.tags
    text = str(raw.get("text") or "").strip()
    title = str(raw.get("title") or "").strip()
    tags = tags_of(raw.get("tags"))
    if not text and not (place.media and brief.media) and not (wants_title and title):
        return "正文不能空"
    limit = limit_of(p, brief)
    if len(text) > limit:
        return f"正文 {len(text)} 字，{where.name or place.name}不能超过 {limit} 字，写短一点"
    squeezed = (text + title).replace(" ", "")
    if made := invented(text + title, brief):
        return f"「{'」「'.join(made[:3])}」是编的，没给的时间、数字、名字不写，写成不确定的或者不提"
    if brief.media and (that := _THAT_MEDIA.search(text)):
        return f"配的图、视频就在这一条里，「{that.group()}」会让人以为说的是别处的：要提就说「这个」「这张」，或者不提"
    if any(w in squeezed for w in GIVE_AWAY):
        return "不能提 AI、助手、分身，就是用户本人在写"
    if any(w in squeezed for w in CLAIMS_HUMAN):
        return "不要说自己是真人"
    if wants_title:
        if not title:
            return "要有标题（title）"
        if len(title) > where.title_max:
            return f"标题 {len(title)} 字，不能超过 {where.title_max} 字"
    elif title:
        return f"{where.name or place.name}没有标题，title 留空"
    if not allows_tags and (tags or _TAG.search(text)):
        return f"{where.name or place.name}不带 #话题"
    if len(tags) > where.tags_max or any(len(t) > TAG_MAX for t in tags):
        return f"话题最多 {where.tags_max} 个，每个不超过 {TAG_MAX} 字"
    return ""


def invented(text: str, brief: Brief) -> list[str]:
    """成稿里有、给的资料里没有的数字和书名（有配图时不查：可能是从图里看到的）。"""
    if brief.media:
        return []
    given = f"{brief.gist} {brief.post_text}"
    return [f for f in dict.fromkeys(_FACT.findall(text)) if f not in given and not _VAGUE.match(f)]


def missing(brief: Brief) -> str:
    """这个平台必须带的没带（抖音、B站要视频）：写之前就说，不白写。"""
    where = platforms.find(brief.platform)
    need = where.needs if brief.occasion == "post" else ""
    if need and not any(m.kind == need for m in brief.media):
        return f"{where.name}要配{'视频' if need == 'video' else '图片'}才能发"
    long = next((m for m in brief.media if m.kind == "video" and where.video_max and m.seconds > where.video_max), None)
    if long:  # 发出去会被平台拒：写之前就说，问要不要剪短
        return (f"这段视频 {clock(long.seconds)}，{where.name}最长只能发 {clock(where.video_max)}。"
                "问用户要不要先剪短（剪到这个长度以内）再发，或者换一段")
    return ""


def clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60} 分 {s % 60} 秒" if s % 60 and s >= 60 else f"{s // 60} 分钟" if s >= 60 else f"{s} 秒"


def compose(llm: LLM, p: Persona, brief: Brief, images: tuple[bytes, ...] = (), edits: tuple[Edit, ...] = (), *,
            retries: int = 2, deai: bool = True) -> Composed | None:
    """None = 写不出能用的；评论不理名单上的人抛 Refused（内容不发给模型）。"""
    if brief.post_who and brief.post_who in p.never_people:
        raise Refused(f"「{brief.post_who}」在你的不回名单里")
    place = occasions.of(brief.occasion)
    messages = [Message("system", PROMPT.read_text(encoding="utf-8")),
                Message("user", describe(p, brief, edits), images=tuple(images[:IMAGES_MAX]))]
    for attempt in range(retries + 1):
        raw = ask_json(llm, messages, temperature=0.5)
        if raw is None:
            return None
        why = problem(raw, p, brief)
        if not why:
            text = str(raw.get("text") or "").strip()
            if text and deai:  # 去 AI 腔；改完不合规矩就用原来的
                better = polish(llm, text, place, said=brief.post_text)
                text = better if not problem({**raw, "text": better}, p, brief) else text
            posting, where = brief.occasion in ("post", "moments"), platforms.find(brief.platform)
            return Composed(text, str(raw.get("title") or "").strip() if posting and where.title else "",
                            tags_of(raw.get("tags")) if posting and place.tags and where.tags else ())
        if attempt < retries:
            messages = [*messages, Message("user", f"这个回答不能用：{why}。重新回答，只回 JSON。")]
    return None
