"""话里说到外国的城市、又在说时间：那边和北京差几小时、现在几点，程序照系统的时区数据算好（夏令时也在里面）。"""
from __future__ import annotations

import datetime
import re
import zoneinfo

from cyber_worker.engine.voice import figures

HOME = "Asia/Shanghai"
SHOWN = 6
CLOCKS_SHOWN = 4  # 话里的钟点最多换算几个
# 只收一国一个时区的国家；美国、加拿大、澳大利亚、俄罗斯要说到城市
_PLACES = {
    "Europe/London": "伦敦 英国 曼彻斯特 爱丁堡 利物浦",
    "Europe/Paris": "巴黎 法国",
    "Europe/Berlin": "柏林 德国 慕尼黑 法兰克福",
    "Europe/Rome": "罗马 意大利 米兰",
    "Europe/Madrid": "马德里 西班牙 巴塞罗那",
    "Europe/Amsterdam": "阿姆斯特丹 荷兰",
    "Europe/Zurich": "苏黎世 瑞士 日内瓦",
    "Europe/Athens": "雅典 希腊",
    "Europe/Moscow": "莫斯科 圣彼得堡",
    "Europe/Istanbul": "伊斯坦布尔 土耳其",
    "America/New_York": "纽约 华盛顿 波士顿 迈阿密 费城 美东",
    "America/Chicago": "芝加哥 休斯敦 达拉斯 美中部",
    "America/Denver": "丹佛 盐湖城",
    "America/Los_Angeles": "旧金山 洛杉矶 西雅图 硅谷 圣地亚哥 拉斯维加斯 美西",
    "America/Toronto": "多伦多 渥太华 蒙特利尔",
    "America/Vancouver": "温哥华",
    "America/Sao_Paulo": "圣保罗 里约",
    "Asia/Tokyo": "东京 日本 大阪 京都",
    "Asia/Seoul": "首尔 韩国",
    "Asia/Singapore": "新加坡",
    "Asia/Bangkok": "曼谷 泰国 普吉 清迈",
    "Asia/Kolkata": "印度 孟买 新德里 班加罗尔",
    "Asia/Dubai": "迪拜 阿联酋",
    "Asia/Ho_Chi_Minh": "越南 河内 胡志明",
    "Asia/Makassar": "巴厘岛",
    "Australia/Sydney": "悉尼 墨尔本 堪培拉",
    "Australia/Brisbane": "布里斯班",
    "Australia/Perth": "珀斯",
    "Pacific/Auckland": "新西兰 奥克兰",
    "Africa/Cairo": "埃及 开罗",
    "Pacific/Honolulu": "夏威夷 檀香山",
}
_ZONE = {name: zone for zone, names in _PLACES.items() for name in names.split()}
_NAMED = re.compile("|".join(sorted(_ZONE, key=len, reverse=True)))
_TIME = re.compile(r"几点|时差|时区|时间(?!线|轴)"
                   r"|钟头|\d\s*[点:：]|[一二两三四五六七八九十]点(?!建议|意见)|开会|会议|开球|起飞|落地")
_DATE = re.compile(r"(?:(\d{4})\s*年\s*)?(1[0-2]|0?[1-9])\s*月\s*(3[01]|[12]\d|0?[1-9])\s*[日号]")


def _day(text: str, now: datetime.datetime) -> datetime.datetime:
    """说的是哪天：写了几月几号按那天（没写年份的往后找最近的），没写就是现在。"""
    if m := _DATE.search(text):
        try:
            day = now.replace(year=int(m[1] or now.year), month=int(m[2]), day=int(m[3]), hour=12, minute=0)
            return day if m[1] or day.date() >= now.date() else day.replace(year=now.year + 1)
        except ValueError:
            pass
    return now


_PARTS = ((5, "凌晨"), (9, "早上"), (12, "上午"), (13, "中午"), (18, "下午"), (24, "晚上"))


def _shown(minutes: float) -> str:
    """从那天零点起的分钟 → 「次日中午 12:00」：只写 12:00 会被读成半夜。"""
    day, rest = divmod(round(minutes), 24 * 60)
    part = next(name for until, name in _PARTS if rest < until * 60)
    return f"{ {-1: '前一天', 1: '次日', 2: '第三天'}.get(day, '')}{part} {rest // 60}:{rest % 60:02d}"


def _swapped(text: str, name: str, gap: float) -> str:
    """话里的每个钟点，当成那边的、当成北京的，两头各是几点。是哪边的由模型照原话认。"""
    return "；".join(f"{name} {_shown(m)} = 北京 {_shown(m - gap * 60)}，北京 {_shown(m)} = {name} {_shown(m + gap * 60)}"
                    for m in figures.clear_clocks(text)[:CLOCKS_SHOWN])


def line(text: str, now: datetime.datetime) -> str:
    """写给模型的一行；没说到外国的城市、不在说时间、系统没有时区数据，都是空的。"""
    names = list(dict.fromkeys(_NAMED.findall(text)))[:SHOWN]
    if not names or not _TIME.search(text):
        return ""
    try:
        now = now.astimezone(zoneinfo.ZoneInfo(HOME))
        at = _day(text, now)
        rows = []
        for name in names:
            there = at.astimezone(zoneinfo.ZoneInfo(_ZONE[name]))
            hours = (there.utcoffset() or datetime.timedelta()).total_seconds() / 3600
            gap = hours - 8
            summer = "，夏令时" if there.dst() else ""
            against = f"比北京{'快' if gap > 0 else '慢'} {abs(gap):g} 小时" if gap else "和北京一样"
            local = "" if at.date() != now.date() else f"，现在那边 {now.astimezone(there.tzinfo):%m-%d %H:%M}"
            rows.append(f"{name} UTC{hours:+g}{summer}，{against}{local}")
            if len(names) == 1 and gap and (swapped := _swapped(text, name, gap)):
                rows.append(swapped)
    except (zoneinfo.ZoneInfoNotFoundError, OSError):
        return ""
    return (f"{at.month}月{at.day}日各地时间程序已经算好，照它换算，不用再查时区："
            + "；".join(rows))
