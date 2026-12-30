"""代聊时记住对方说过的关于自己的事（user facts / long-term memory）：养了什么、忌口、哪天考试。

只记对方亲口说的：模型抽出来的每条都要带原话，原话在这段聊天里找不到就不要。有日子的事到时候主动问一句（wingman_openers）。
"""

from __future__ import annotations

import datetime
import re

from cyber_worker.engine import fuzzy

FACTS_KEPT = 30
TEXT_MAX = 50
AHEAD = 14         # 日历给模型看这么多天，省得它自己算星期几
COMING = 10        # 这么多天以内有记着日子的事，就不提前用掉开口的机会
FAR = 370          # 再远的日子多半是算错了
SAME_DAY, AFTER = "当天", "过后"
GREET_FROM, ASK_FROM = 9, 16  # 当天说的（生日、出发）几点以后说；过后问的（考试、面试）当天几点以后问
WEEK = "一二三四五六日"


_NEXT = re.compile(r"(下+)个?(?:周|星期|礼拜)([一二三四五六日天])")


def calendar(today: datetime.date) -> str:
    """往后两周的日子；星期一是一周的头一天，下一周的写明「下周几」。"""
    days = [today + datetime.timedelta(days=i) for i in range(AHEAD)]
    monday = today - datetime.timedelta(days=today.weekday())
    names = ("本", "下", "下下")
    return "、".join(f"{d.isoformat()} {names[(d - monday).days // 7]}周{WEEK[d.weekday()]}{'（今天）' if d == today else ''}"
                    for d in days)


def said_day(line: str, today: datetime.date) -> str:
    """原话里写明「下周几」的，程序算出是哪天；没写、写了好几个是空的。"""
    found = set(_NEXT.findall(line))
    if len(found) != 1:
        return ""
    weeks, day = found.pop()
    monday = today - datetime.timedelta(days=today.weekday())
    return (monday + datetime.timedelta(days=7 * len(weeks) + WEEK.index(day.replace("天", "日")))).isoformat()


def coming(facts: list[dict], now: datetime.datetime) -> bool:
    """这几天里就有一件记着日子、还没提过的事：开口的机会留给它。"""
    return any(f.get("day") and not f.get("asked")
               and 0 <= (datetime.date.fromisoformat(f["day"]) - now.date()).days <= COMING for f in facts)


def day_of(text: object, today: datetime.date) -> str:
    try:
        d = datetime.date.fromisoformat(str(text or "").strip())
    except ValueError:
        return ""
    return d.isoformat() if today <= d <= today + datetime.timedelta(days=FAR) else ""


def picked(raw: object, who: str, lines: list[str], today: datetime.date) -> list[dict]:
    """模型抽出来的几条里能用的：{text, day, ask, old}。原话要真是对方在这段里说的。"""
    hers = [fuzzy.normalize(x.split("：", 1)[1]) for x in lines if x.startswith(f"{who}：")]
    out = []
    for f in raw if isinstance(raw, list) else []:
        if not isinstance(f, dict):
            continue
        text, said = " ".join(str(f.get("text") or "").split())[:TEXT_MAX], fuzzy.normalize(str(f.get("said") or ""))
        if not text or len(said) < 2 or not any(said in x for x in hers):
            continue
        old = f.get("old")
        line = next(x for x in hers if said in x)
        day = (said_day(line, today) if f.get("day") else "") or day_of(f.get("day"), today)
        out.append({"text": text, "day": day, "ask": AFTER if f.get("ask") == AFTER else SAME_DAY,
                    "old": old if isinstance(old, int) and not isinstance(old, bool) else 0})
    return out


def merge(facts: list[dict], new: list[dict], at: str) -> list[dict]:
    """新记的并进去：old 是第几条就换掉那条；一样的不重复记；太多了先丢日子过了的，再丢最早的。"""
    kept: list[dict | None] = list(facts)
    for f in new:
        entry = {"text": f["text"], "day": f["day"], "ask": f["ask"], "at": at}
        known = next((i for i, x in enumerate(kept) if x and fuzzy.normalize(x["text"]) == fuzzy.normalize(f["text"])), None)
        n = f["old"] - 1 if 1 <= f["old"] <= len(facts) else known
        if n is None:
            kept.append(entry)
        elif (was := kept[n]) and (was["text"], was["day"]) != (entry["text"], entry["day"]):
            kept[n] = entry
    out = [x for x in kept if x]
    while len(out) > FACTS_KEPT:
        out.remove(next((x for x in out if x["day"] and x["day"] < at[:10]), out[0]))
    return out


def shown(f: dict, today: datetime.date) -> str:
    """「要考试（12月25日，明天）」"""
    if not f.get("day"):
        return f["text"]
    d = datetime.date.fromisoformat(f["day"])
    near = {-1: "，昨天", 0: "，今天", 1: "，明天"}.get((d - today).days, "，已经过了" if d < today else "")
    return f"{f['text']}（{d.month}月{d.day}日{near}）"


def due(facts: list[dict], now: datetime.datetime) -> dict | None:
    """到日子该主动说一句的那条：当天说的当天说，过后问的当天傍晚或第二天问；说过的不再说。"""
    for f in facts:
        if not f.get("day") or f.get("asked"):
            continue
        gone = (now.date() - datetime.date.fromisoformat(f["day"])).days
        if f["ask"] == SAME_DAY and gone == 0 and now.hour >= GREET_FROM:
            return f
        if f["ask"] == AFTER and (gone == 1 or (gone == 0 and now.hour >= ASK_FROM)):
            return f
    return None
