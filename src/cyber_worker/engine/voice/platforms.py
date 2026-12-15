"""发布平台的规格（platform profile）：同一套「写 → 审核 → 发」流程，各平台只差这张表里的几样。

加一个平台 = 加一行，不改流程：有没有标题、标题多长、正文最多几个字、话题怎么写、是不是必须带视频，
和一句这个平台上大家怎么写（给写作模块）。认不出的平台按通用的帖子写。
"""

from __future__ import annotations

from dataclasses import dataclass

from cyber_worker.engine.voice import occasions


@dataclass(frozen=True)
class Platform:
    name: str
    aliases: tuple[str, ...] = ()
    occasion: str = "post"     # 发出去算哪种场合（engine/voice/occasions）：朋友圈 moments，其余 post
    title: bool = False        # 要标题
    title_max: int = 20
    max_chars: int = 1000      # 正文最多几个字
    tags: bool = True          # 可以带 #话题
    tag_wrap: str = "#{}"      # 话题怎么写：#话题 / #话题#（微博）
    tags_max: int = 5
    needs: str = ""            # 必须带的：video / image（抖音、B站要视频）
    video_max: float = 0       # 视频最长几秒（0 = 不限 / 不清楚）
    style: str = ""            # 这个平台上大家怎么写（不带例句）


PLATFORMS = (
    Platform("微信朋友圈", ("朋友圈", "微信"), occasion="moments", max_chars=140, tags=False,
             video_max=300,  # 2025 年起 5 分钟
             style="写给熟人看的：一两句，留白，可以只说心情；图或视频自己够说话时可以不配字"),
    Platform("小红书", ("红书", "xhs", "rednote"), title=True, title_max=20, max_chars=1000,
             style="标题说清这条讲什么、有一点钩子；正文像跟朋友分享经验，分几段，具体到地方、做法、感受"),
    Platform("抖音", ("douyin",), max_chars=300, needs="video",
             style="一句话的视频文案，说看点或心情，不复述视频内容"),
    Platform("快手", ("kuaishou",), max_chars=300, needs="video", style="一句话的视频文案，接地气"),
    Platform("视频号", ("微信视频号",), max_chars=300, needs="video", style="一句话的视频描述"),
    Platform("哔哩哔哩", ("B站", "b站", "bilibili"), title=True, title_max=80, max_chars=2000, needs="video",
             tags_max=10, style="标题说清视频讲什么；简介一两段，交代内容和看点"),
    Platform("微博", ("weibo",), max_chars=2000, tag_wrap="#{}#",
             style="像随手发的一条动态，有自己的看法，话题写成 #话题# 夹在句子里或放最后"),
    Platform("X", ("推特", "twitter", "Twitter"), max_chars=280, tags_max=2,
             style="一条推文：短、直接，最多一两个话题；用户平时用什么语言就用什么语言"),
    Platform("Instagram", ("ins", "IG"), max_chars=2200, needs="image", tags_max=10,
             style="配图的一句或几句话，话题放最后"),
    Platform("Facebook", ("脸书",), max_chars=2000, tags_max=3, style="像跟朋友说一件事"),
    Platform("知乎", ("zhihu",), title=True, title_max=50, max_chars=5000, tags=False,
             style="想法或文章：先说结论，再讲具体经历和理由"),
)
GENERIC = Platform("", style="")


def find(name: str) -> Platform:
    """按名字或别名认平台（不分大小写，包含也算：「小红书 App」）；认不出就是通用的帖子。"""
    key = (name or "").strip().casefold()
    if not key:
        return GENERIC
    for p in PLATFORMS:
        names = (p.name, *p.aliases)
        if any(key == n.casefold() for n in names):
            return p
    for p in PLATFORMS:
        if any(n.casefold() in key for n in (p.name, *p.aliases) if len(n) >= 2):
            return p
    return Platform(name.strip())


def occasion_of(platform: str, fallback: str = "post") -> str:
    """发到这个平台算哪种场合：认得的看表，认不出照模型说的。"""
    p = find(platform)
    return p.occasion if p in PLATFORMS else fallback


def rules(p: Platform, occasion: str) -> str:
    """给写作模块的一段写法：场合的通用写法 + 这个平台的规格。"""
    place = occasions.of(occasion)
    parts = [place.rules]
    if p.style:
        parts.append(f"{p.name}上：{p.style}")
    if p.title:
        parts.append(f"要标题，不超过 {p.title_max} 字")
    if p.tags and place.tags:
        parts.append(f"话题最多 {p.tags_max} 个")
    elif occasion != "comment":
        parts.append("不带 #话题")
    return "；".join(parts)


def tag_text(p: Platform, tags: tuple[str, ...] | list[str]) -> str:
    """话题按这个平台的写法：#话题 或 #话题#。"""
    return " ".join(p.tag_wrap.format(t) for t in tags)
