"""发布平台的规格（platform profile）：同一套「写 → 审核 → 发」工作流，各平台只差这张表里的几样。

加一个平台 = 加一行，不改工作流：收哪种内容（视频、图文、纯文字）、有没有标题、标题多长、正文最多几个字、话题怎么写，
和一句这个平台上大家怎么写（给写作模块）。同一个平台发图和发视频规矩不一样的，写在 forms 里，用 form() 按这次配的东西取。
认不出的平台按通用的帖子写。各平台的限制常变，这里只放大方向：发的时候以发布页上写的为准（publish_road.fit_page）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace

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
    takes: tuple[str, ...] = ("video", "image", "text")  # 收哪种内容；text = 不配图和视频也能发
    mixed: bool = False        # 图和视频能放在同一条里
    images_max: int = 0        # 一条最多几张图（0 = 不清楚，看页面）
    forms: Mapping[str, dict] = field(default_factory=dict)  # 发 video / image / text 时和上面不一样的几样
    video_max: float = 0       # 视频最长几秒（0 = 不限 / 不清楚）
    pc_video_max: float = 0    # 电脑版比手机短的：电脑上最长几秒
    audiences: tuple[str, ...] = ()  # 谁可以看能选哪几样，第一个是平常的；空 = 这个平台不能按条选，或者不清楚
    style: str = ""            # 这个平台上大家怎么写（不带例句）
    url: str = ""              # 网页上发内容的那一页：直接打开它，不从首页找；空 = 只能在应用里发
    app: str = ""              # 没有发布网页的：打开哪个程序


PUBLIC, FRIENDS, ONLY_ME = "公开", "好友可见", "仅自己可见"

PLATFORMS = (
    Platform("微信朋友圈", ("朋友圈", "微信"), occasion="moments", max_chars=140, tags=False,
             images_max=9, video_max=300, pc_video_max=30,  # 手机 2025 年起 5 分钟；电脑版还是 30 秒
             audiences=(PUBLIC, ONLY_ME),  # 朋友圈的公开就是朋友可见
             style="写给熟人看的：一两句，留白，可以只说心情；图或视频自己够说话时可以不配字",
             app="微信"),
    Platform("小红书", ("红书", "xhs", "rednote"), title=True, title_max=20, max_chars=1000, images_max=18,
             audiences=(PUBLIC, FRIENDS, ONLY_ME),
             style="标题说清这条讲什么、有一点钩子；正文像跟朋友分享经验，分几段，具体到地方、做法、感受",
             url="https://creator.xiaohongshu.com/publish/publish"),
    Platform("抖音", ("douyin",), max_chars=300, takes=("video", "image"), images_max=35,
             audiences=(PUBLIC, FRIENDS, ONLY_ME),
             style="一句话的视频文案，说看点或心情，不复述视频内容",
             forms={"image": {"title": True, "title_max": 20, "max_chars": 1000,
                              "style": "图文：标题一句话有看点，正文几句话说清这组图讲什么"}},
             url="https://creator.douyin.com/creator-micro/content/upload"),
    Platform("快手", ("kuaishou",), max_chars=300, takes=("video", "image"), style="一句话的视频文案，接地气",
             audiences=(PUBLIC, FRIENDS, ONLY_ME),
             forms={"image": {"style": "图文：一两句话配这组图，接地气"}},
             url="https://cp.kuaishou.com/article/publish/video"),
    Platform("视频号", ("微信视频号",), max_chars=300, takes=("video", "image"), style="一句话的视频描述",
             forms={"image": {"style": "图文：一两句话配这组图"}},
             url="https://channels.weixin.qq.com/platform/post/create"),
    Platform("哔哩哔哩", ("B站", "b站", "bilibili"), title=True, title_max=80, max_chars=2000, takes=("video",),
             audiences=(PUBLIC, ONLY_ME), tags_max=10, style="标题说清视频讲什么；简介一两段，交代内容和看点",
             url="https://member.bilibili.com/platform/upload/video/frame"),
    Platform("YouTube", ("油管", "youtube", "YT"), title=True, title_max=100, max_chars=5000, takes=("video",),
             audiences=(PUBLIC, "有链接才能看", ONLY_ME),
             style="标题说清视频讲什么；说明一两段，交代内容和看点", url="https://www.youtube.com/upload"),
    Platform("微博", ("weibo",), max_chars=2000, tag_wrap="#{}#", mixed=True,
             audiences=(PUBLIC, FRIENDS, ONLY_ME),
             style="像随手发的一条动态，有自己的看法，话题写成 #话题# 夹在句子里或放最后",
             url="https://weibo.com"),
    Platform("X", ("推特", "twitter", "Twitter"), max_chars=280, tags_max=2, mixed=True,
             style="一条推文：短、直接，最多一两个话题；用户平时用什么语言就用什么语言",
             url="https://x.com/compose/post"),
    Platform("Instagram", ("ins", "IG"), max_chars=2200, takes=("video", "image"), mixed=True, tags_max=10,
             style="配图的一句或几句话，话题放最后",
             url="https://www.instagram.com"),
    Platform("Facebook", ("脸书",), max_chars=2000, tags_max=3, mixed=True, style="像跟朋友说一件事",
             url="https://www.facebook.com"),
    Platform("知乎", ("zhihu",), title=True, title_max=50, max_chars=5000, tags=False,
             style="想法或文章：先说结论，再讲具体经历和理由",
             url="https://www.zhihu.com"),
)
GENERIC = Platform("", style="")
SHARE = ("抖音", "小红书", "哔哩哔哩", "微信朋友圈", "快手", "微博", "YouTube", "X")  # 分享窗口里列的，按这个顺序
SHORT = {"哔哩哔哩": "B站", "微信朋友圈": "朋友圈"}  # 图标下面写的短名字


def shareable(kind: str) -> list[Platform]:
    """能发这种内容（video / image）的平台，按分享窗口的顺序。"""
    names = sorted(SHARE, key=lambda n: n != "微信朋友圈") if kind == "image" else SHARE  # 晒图最常发朋友圈
    return [p for p in map(find, names) if kind in p.takes]


_SEND_IT = re.compile(r"发|分享|传到|上传|投稿|\bpost\b|\bshare\b|\bpublish\b", re.I)
_NOT_YET = re.compile(r"别发|不要发|先不发|不发|先.{0,4}看|草稿|待审|审核|拟")


def ordered(said: str, platform: str) -> bool:
    """用户的原话是不是直接让发到这个平台（「把这个视频发到抖音」）：点了平台的名、说了发、没说先看看。"""
    p = find(platform)
    text = said.casefold()
    return (p in PLATFORMS and any(n.casefold() in text for n in (p.name, *p.aliases))
            and bool(_SEND_IT.search(said)) and not _NOT_YET.search(said))


def named(said: str) -> list[Platform]:
    """这句话里点了名的平台，按表里的顺序（一个字的别名不算：X 在哪都可能出现）。"""
    text = said.casefold()
    return [p for p in PLATFORMS if any(n.casefold() in text for n in (p.name, *p.aliases) if len(n) >= 2)]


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


def kind_of(kinds: Iterable[str]) -> str:
    """这条算哪种内容：带视频的是 video，只有图的是 image，都没有是 text。"""
    got = set(kinds)
    return "video" if "video" in got else "image" if "image" in got else "text"


def form(name: str, kinds: Iterable[str]) -> Platform:
    """这个平台发这种内容（配的是视频、图还是没配）时的规格。"""
    p = find(name)
    return replace(p, **p.forms.get(kind_of(kinds), {}))


def known(p: Platform) -> bool:
    return any(p.name == q.name for q in PLATFORMS)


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
