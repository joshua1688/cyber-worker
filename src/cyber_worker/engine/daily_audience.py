"""每日小任务的个性化推荐（人群画像 + 打分）：先按性别、年龄、有没有孩子、雷区筛掉不合适的，再把对胃口的排前面。
打分看四样：性别、年龄段（PRIME）、人格（个性那几条的高低，TRAITS）、兴趣。
没写性别、年龄（「不想说」）的不筛。没列在这里的任务是通用的，谁都推。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

MALE, FEMALE = "男", "女"
MINOR, COLLEGE, EARLY, MIDDLE, SENIOR = "18 岁以下", "18–24", "25–34", "35–44", "45 岁以上"
AGES = (MINOR, COLLEGE, EARLY, MIDDLE, SENIOR)
FOR = {**dict.fromkeys(("beauty", "likesme", "fine", "hint", "gift", "date", "match", "pc", "blame",
                         "gym", "steam", "muscle", "menswear", "stuck", "rank", "hairline", "highlight"), MALE),
       **dict.fromkeys(("player", "dupe", "fit", "ohh", "jerk", "zodiac", "skincare", "gossip", "pose",
                         "makeup", "outfit", "datelook", "avatar", "hair", "lipstick",
                         "diet", "milktea", "bestie", "commute", "stretch", "nails",
                         "person"), FEMALE)}  # person：追星，只看某个人的镜头

# 只给这些年龄段；不在表里的不限
AGE_ONLY = {
    **dict.fromkeys(("wingman", "gift", "fit", "diet", "hairline", "todo", "report", "resign", "commute", "stretch",
                     "spend", "social", "fund", "tax", "phonebill"), AGES[1:]),  # 成年：上班、花钱、身材
    **dict.fromkeys(("beauty", "likesme", "fine", "hint", "date", "datelook", "player", "ohh", "jerk", "zodiac", "ex",
                     "marry", "duel", "algorithm", "contract"), AGES[1:4]),  # 恋爱、对骂、租房
    **dict.fromkeys(("rank", "stuck", "blame", "steam", "gym", "muscle", "dad", "ancient", "milktea"), AGES[:4]),
    **dict.fromkeys(("resume", "salary"), AGES[1:4]),
    **dict.fromkeys(("school", "kinder"), AGES[2:4]),
    **dict.fromkeys(("gaokao", "zhongkao", "hobby", "grades", "screen"), AGES[2:]),
    "birth": (EARLY, MIDDLE), "naming": (EARLY, MIDDLE), "parents": AGES[2:], "homework": AGES[2:],  # 带娃
    "pension": AGES[3:],
}
# 有孩子才用得上：说了有就推、不卡年龄，说了没有就不推，没说的照年龄段
KIDS = frozenset({"parents", "homework", "gaokao", "school", "zhongkao", "kinder", "hobby", "grades", "screen"})
HAS_KIDS, NO_KIDS = "有", "没有"
# 这个年龄段最用得上的，先出；只照成年人排，未成年只筛不排
PRIME = {
    COLLEGE: frozenset({
    "likesme", "date", "datelook", "beauty", "algorithm", "contract", "train", "rank", "blame", "steam", "pc",
    "milktea", "bargain", "groupbuy", "dupe", "bili", "gossip", "note", "ancient", "dad", "marry", "digest", "outfit",
    "bestie", "social", "resume"}),
    EARLY: frozenset({
    "kinder", "hobby",
    "social", "fund", "tax", "contract", "birth", "commute", "stretch", "report", "todo", "resign", "spend", "takeout",
    "holiday", "symptom", "choose", "date", "weekend", "hairline", "gift", "skincare", "tidy", "table",
    "resume", "salary", "naming", "refund", "recipe"}),
    MIDDLE: frozenset({
    "gaokao", "school", "zhongkao", "hobby", "grades", "screen",
    "parents", "hospital", "symptom", "doctor", "dentist", "birth", "fund", "tax", "social", "meals",
    "gift", "stretch", "holiday", "todo", "report", "choose", "weekend",
    "homework", "pension", "naming", "refund", "recipe", "salary"}),
    SENIOR: frozenset({
    "gaokao", "grades",
    "hospital", "symptom", "doctor", "dentist", "social", "drama", "parcels", "cart", "following",
    "phonebill", "coins", "meals", "album", "feed", "choose", "tax",
    "pension", "recipe", "homework"}),
}
AVOID = {
    **dict.fromkeys(("birth", "naming"), ("催生",)),
    "ex": ("前任",),
    **dict.fromkeys(("fit", "diet", "makeup", "datelook", "hair"), ("身材外貌",)),
    "beauty": ("身材外貌",),
    "gossip": ("八卦",), "mirror": ("八卦",),
}  # 雷区、不看里有这些词就不推；热搜、朋友圈什么都有，照推，挑的时候再避开
LIKES = {
    "following": ("电影",), "update": ("电影",), "notify": ("电影",), "drama": ("电影",), "scene": ("电影",),
    "person": ("电影", "帅哥", "美女"), "bili": ("科技", "游戏"), "table": ("科技",), "pc": ("科技", "游戏"),
    "digest": ("科技", "读书"), "script": ("读书",), "ceo": ("读书",), "coins": ("游戏",), "rush": ("游戏",),
    "blame": ("游戏",), "match": ("运动",), "meals": ("美食",), "weekend": ("旅行", "徒步", "美食"),
    "moments": ("摄影", "旅行"), "note": ("穿搭", "美食", "旅行"), "dupe": ("穿搭",), "fit": ("穿搭",),
    "skincare": ("穿搭",), "pose": ("摄影", "旅行", "穿搭"), "beauty": ("美女", "摄影"), "gossip": ("帅哥", "电影"),
    **dict.fromkeys(("makeup", "outfit", "datelook", "hair", "lipstick", "commute", "nails", "menswear"), ("穿搭",)),
    **dict.fromkeys(("steam", "stuck", "rank"), ("游戏",)), **dict.fromkeys(("gym", "muscle", "diet", "stretch"), ("运动",)),
    "highlight": ("运动", "游戏", "电影"),
    "milktea": ("美食",), "bestie": ("美食", "旅行", "摄影"), "avatar": ("摄影",),
    "scroll": ("美女", "帅哥"), "album": ("摄影", "旅行"), "train": ("旅行",),
    "recipe": ("美食",), "flop": ("摄影",),
    "takeout": ("美食",), "groupbuy": ("美食",), "algorithm": ("美女", "帅哥"),
    "cut": ("摄影",), "shorts": ("摄影", "游戏"),
}
FUN = frozenset({"ex", "fortune", "sucker", "judge", "mirror", "ceo", "duel", "dad", "marry", "resign", "beauty",
                 "likesme", "fine", "hint", "blame", "player", "ohh", "jerk", "zodiac",
                 "spend", "scroll", "algorithm", "album", "ancient"})
SPICY = frozenset({  # 脾气爆的爱看，温和的往后排
    "ex", "sucker", "duel", "jerk", "resign", "mirror", "blame", "judge", "player",
    "refund"})
GENTLE = frozenset({  # 脾气温和的先出
    "moments", "gift", "fine", "parents", "feed", "weekend", "album", "meals",
    "homework"})
HUSTLE = frozenset({  # 勤奋的先出
    "gym", "muscle", "digest", "report", "table", "todo", "teardown", "script", "timed", "rank", "tax", "top10",
    "post3",
    "resume", "salary", "flop"})
EASY = frozenset({  # 躺平的先出
    "takeout", "holiday", "scroll", "stretch", "checkin", "coins", "drama", "fortune", "commute", "groupbuy"})
OUTGOING = frozenset({  # 热络的先出
    "bestie", "moments", "note", "reply", "wingman", "date", "weekend", "feed", "pose"})
RESERVED = frozenset({  # 话少、慢热的先出
    "following", "digest", "bili", "stuck", "album", "script", "ohh", "scene", "steam"})
HIGH, LOW = 7, 3  # 个性（1–10）到这么高、低到这么低才算有这个特点；中间的不偏


@dataclass(frozen=True)
class Audience:
    gender: str = ""
    age: str = ""
    kids: str = ""  # 有没有孩子
    likes: frozenset[str] = frozenset()
    avoid: str = ""   # 雷区和不看里写的，连成一串
    humor: int = 5
    temper: int = 5
    grit: int = 5
    warmth: int = 5   # 话量、活泼、主动的平均：热络还是慢热


# 个性 → (高的先出, 低的先出)
TRAITS = {"humor": (FUN, frozenset()), "temper": (SPICY, GENTLE), "grit": (HUSTLE, EASY), "warmth": (OUTGOING, RESERVED)}


def _level(p: Mapping, key: str) -> int:
    try:
        return int(p.get(key) or 5)
    except (TypeError, ValueError):
        return 5


def from_persona(p: Mapping | None) -> Audience:
    p = p or {}
    warmth = round(sum(_level(p, k) for k in ("talk", "lively", "reach")) / 3)
    return Audience(str(p.get("gender") or ""), str(p.get("age") or ""),
                    str(p.get("kids") or ""), frozenset(map(str, p.get("likes") or ())),
                    " ".join(map(str, (*(p.get("noTopics") or ()), *(p.get("skips") or ())))),
                    _level(p, "humor"), _level(p, "temper"),
                    _level(p, "grit"), warmth)


def fits(task: str, a: Audience) -> bool:
    """能不能推给这个人。"""
    if a.gender in (MALE, FEMALE) and FOR.get(task, a.gender) != a.gender:
        return False
    if task in KIDS and a.kids in (HAS_KIDS, NO_KIDS):
        return a.kids == HAS_KIDS
    if a.age in AGES and a.age not in AGE_ONLY.get(task, AGES):
        return False
    return not any(w in a.avoid for w in AVOID.get(task, ()))


def _trait(task: str, a: Audience) -> int:
    """合不合这个性格：有这个特点又对得上加一，正相反减一。"""
    total = 0
    for name, (high, low) in TRAITS.items():
        level = getattr(a, name)
        side = (level >= HIGH) - (level <= LOW)
        total += side * ((task in high) - (task in low))
    return total


def score(task: str, a: Audience) -> int:
    """对不对胃口：越高越先出。"""
    return (2 * (FOR.get(task) == a.gender) + 3 * (task in PRIME.get(a.age, ()) or (task in KIDS and a.kids == HAS_KIDS))
            + bool(a.likes & set(LIKES.get(task, ()))) + _trait(task, a))
