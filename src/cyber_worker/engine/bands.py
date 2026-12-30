"""按范围归档（range classification）：每档从多少到多少由这件事自己定，哪个数落在哪档由程序比，不靠模型看。

志愿的冲稳保、体检指标的偏低正常偏高、预算的高中低档都是同一件事。归好的结果记在「已做」里，
交差前照它对回答：放错档的退回，说清该在哪档。
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple

HEAD = "归好档了"
SHOWN = 6         # 一次最多说几处放错的
TELLING = 1000    # 这么大的数很少碰巧一样，单看数就认得出是哪一个；小的还要名字对上
_UNITS = {"千": 1e3, "k": 1e3, "万": 1e4, "w": 1e4, "m": 1e6, "亿": 1e8, "b": 1e9}
_SHOWN = re.compile(r"(\d+(?:\.\d+)?)\s*([千万亿kwmb]?)(?![a-z])(\d)?", re.I)
_NUMBER = re.compile(r"(?<![\d.])\d[\d,，]*(?:\.\d+)?(?:\s*[万千亿])?")
_BAND = re.compile(r"^(.{1,12})（(.*?) 到 (.*?)）：(.*)$")
_ITEM = re.compile(r"(.+?) = ([^；]+)(?:；|$)")
_MARKED = re.compile(r"^\s*(#+|\*\*|【|[一二三四五六七八九十]+、)")
_LISTED = re.compile(r"^\s*(?:#+|\*\*)?\s*\d+[.、)）]")
_ASKED = re.compile(r"按(?:照)?((?:[\u4e00-\u9fff]{1,4}[、/])+[\u4e00-\u9fff]{1,4}?)(?:三|两|四|几)?(?:各|分|归|排|档)")
_NOT_FOUND = re.compile(r"(?:未|没有?|没能|无法)查到|查不到|没找到|未公布")
_MEASURE = re.compile(r"位次|名次|排名|分数|录取线|数据|数值|多少|价|指标|范围")  # 没查到的是分档要用的那个数，不是别的小事
_TIER_NOTE = re.compile(r"这一?档|只找到")  # 照实说这一档不够的那句，不是归进去的一样
# 大的数有、只差更细或更新的那个（「学校最低 599 分，专业位次没查到」）：照样有依据
_FINER = re.compile(r"(?:精确|专业|最新|今年|20\d\d\s*年)[^。；，]{0,8}(?:未|没|查不)")
_BIG = re.compile(r"(?<!\d)(?!20\d\d\s*年)\d{3,}")
_HEAD_MORE = "刺妥底守档类"  # 「冲刺」「稳妥」「保底」也是那一档；「保险」这类别的词不是
_LEVELS = re.compile(r"分(?:成|为)?[两二三四五几]?(?:个)?(?:档|级别|等级)")


class Placed(NamedTuple):
    band: str
    name: str
    value: float


def amount(shown: object) -> float:
    """画面上写的数是多少：1.2万、1万5、12.6w、3,400、45000。"""
    m = _SHOWN.search(str(shown).replace(",", "").replace("，", ""))
    if m is None:
        raise ValueError(f"「{shown}」里没有数字")
    return round((float(m[1]) + (int(m[3] or 0) / 10 if m[2] else 0)) * _UNITS.get(m[2].lower(), 1), 4)


def _edge(band: Mapping, key: str) -> float | None:
    """这一档的一头；没写就是不封口。"""
    said = band.get(key)
    return None if said is None or not str(said).strip() else amount(said)


def sort(items: Sequence[Mapping] | None, bands: Sequence[Mapping] | None) -> str:
    """每样归到哪一档，一档一行；哪档空着、哪样哪档都不在，也说。"""
    ranges = [(str(b["name"]).strip(), _edge(b, "from"), _edge(b, "to")) for b in bands or []]
    rows = [(str(x["name"]).strip().replace("；", "，"), str(x["value"]).strip(), amount(x["value"])) for x in items or []]
    if len(ranges) < 2 or not rows:
        raise ValueError("归档要写 bands（至少两档，每档 name、from、to）和 items（每项 name、value）")
    for name, low, high in ranges:
        if (low is None and high is None) or (low is not None and high is not None and low > high):
            raise ValueError(f"「{name}」这档的 from、to 不对：from 写小的那头，to 写大的那头，不封口的那头不写")
    kept: dict[str, list[str]] = {name: [] for name, _low, _high in ranges}
    out: list[str] = []
    for name, shown, value in rows:
        home = next((b for b, low, high in ranges if (low is None or value >= low) and (high is None or value <= high)), None)
        (out if home is None else kept[home]).append(f"{name} = {shown}")
    lines = [f"{b}（{'不限' if low is None else f'{low:.10g}'} 到 {'不限' if high is None else f'{high:.10g}'}）："
             + ("；".join(kept[b]) or "一样都没有，要补就照这个范围去找，补不到照实说") for b, low, high in ranges]
    if out:
        lines.append("哪档都不在的：" + "；".join(out))
    return "\n".join(lines)


def _names(done: Iterable[str]) -> list[str]:
    """归过的每一档叫什么，空着的也算：放错的常常就放进了空着的那档。"""
    return list(dict.fromkeys(m[1] for text in done if text.startswith(HEAD)
                              for line in text.splitlines()[1:] if (m := _BAND.match(line))))


def placed(done: Iterable[str]) -> list[Placed]:
    """「已做」里归过档的每一样；同一样归过几次的以最后一次为准。"""
    got: dict[tuple[str, float], Placed] = {}
    for text in done:
        if not text.startswith(HEAD):
            continue
        for line in text.splitlines()[1:]:
            if m := _BAND.match(line):
                for name, shown in _ITEM.findall(m[4]):
                    got[name, amount(shown)] = Placed(m[1], name, amount(shown))
    return list(got.values())


def _level(line: str) -> int:
    """标题有多大，数越小越大；不是标题是 0。"""
    m = _MARKED.match(line)
    return 0 if m is None else len(m[1]) if m[1].startswith("#") else 7


def _band_of(line: str, names: Sequence[str]) -> str:
    """这行标题（或者表格里的一格）说的是哪一档。"""
    plain = re.sub(r"^[^\u4e00-\u9fffA-Za-z]+", "", line)
    return next((n for n in sorted(names, key=len, reverse=True) if plain.startswith(n)), "")


def wrong(answer: str, done: Iterable[str]) -> list[tuple[Placed, str]]:
    """回答里放错档的：（归的结果，回答里放在了哪档）。同一个数归在两档里的分不清，不管。"""
    done = list(done)
    all_placed, names = placed(done), _names(done)
    homes: dict[float, set[str]] = {}
    for p in all_placed:
        homes.setdefault(p.value, set()).add(p.band)
    out: dict[Placed, str] = {}
    band, size = "", 0
    for line in answer.splitlines():
        if line.lstrip().startswith("|"):
            cells = [c.strip(" *") for c in line.strip().strip("|").split("|")]
            here = next((n for c in cells for n in names if c == n), band)
        else:
            if (level := _level(line)) and not _LISTED.match(line):
                if found := _band_of(line, names):
                    band, size = found, level
                    continue
                if level <= size:  # 换到别的小节了
                    band = ""
            here = band
        if not here:
            continue
        said = {amount(x) for x in _NUMBER.findall(line)}
        for p in all_placed:
            if p.value in said and p.band != here and len(homes[p.value]) == 1 and (p.value >= TELLING or p.name in line):
                out.setdefault(p, here)
    return list(out.items())


def flaw(answer: str, done: Iterable[str]) -> tuple[str, str] | None:
    """（要模型改的话，没改成时告诉用户的话）；没归过档、都放对了是 None。"""
    if not (bad := wrong(answer, done)):
        return None
    moves = "；".join(f"{p.name}（{p.value:.10g}）写在了「{here}」，程序归的是「{p.band}」" for p, here in bad[:SHOWN])
    return (f"归档放错了：{moves}。挪到对的那一档，跟着改「比你高、比你低」这类话；查到的都留着，一档超过用户要的数才删；"
            "哪档不够就照那一档的范围再查一轮，补不到照实写这一档没找够",
            "归档可能有错：" + "、".join(f"{p.name}（{p.value:.10g}）应该算「{p.band}」" for p, _here in bad[:4]))


def _asked_names(request: str) -> list[str]:
    """用户点名要的几档：「按冲、稳、保各挑 3 所」→ 冲、稳、保。"""
    m = _ASKED.search(request)
    return [x for x in re.split(r"[、/]", m[1]) if x] if m else []


def _heads(line: str, names: Sequence[str]) -> bool:
    """这行是不是某一档的标题。"""
    plain = re.sub(r"^[^\u4e00-\u9fffA-Za-z]+", "", line)
    return any(plain.startswith(n) and not re.match(rf"[^\W{_HEAD_MORE}]", plain[len(n):]) for n in names)


def ungrounded(request: str, answer: str, done: Iterable[str]) -> list[str]:
    """归进了某一档、自己又写着那个数没查到的，一样一个名字。程序归过档的有数，不算。"""
    done = list(done)
    names = list(dict.fromkeys([*_asked_names(request), *_names(done)]))
    known = [p.name for p in placed(done)]
    out: list[str] = []
    inside, size, title, about = False, 0, "", ""
    for line in answer.splitlines():
        if row := line.lstrip().startswith("|"):
            cells = [c.strip(" *") for c in line.strip().strip("|").split("|")]
            here = inside or any(c in names for c in cells)
            about = line
            title = next((c for c in cells if c and c not in names and not c.isdigit()), "")
        else:
            level = _level(line)
            if level and not _LISTED.match(line) and (_heads(line, names) or level <= size):
                inside, size, title = _heads(line, names), level, ""
                continue
            if level or _LISTED.match(line):
                title = re.sub(r"^[\s#*\d.、)）]+|[*（(].*$", "", line).strip()
                about = ""
            about += line
            here = inside
        if not (here and title and _NOT_FOUND.search(line)) or _TIER_NOTE.search(title + line) or _NOT_FOUND.search(title):
            continue
        finer = _FINER.search(line) and _BIG.search(about)
        if (row or _MEASURE.search(line)) and not finer and not any(k in title or title in k for k in known):
            out.append(title)
    return list(dict.fromkeys(out))


def groundless(request: str, answer: str, done: Iterable[str]) -> tuple[str, str] | None:
    """（要模型改的话，没改成时告诉用户的话）；归档的每样都有数是 None。"""
    if not (bad := ungrounded(request, answer, done)):
        return None
    which = "、".join(bad[:SHOWN * 2])
    return (f"没查到数就归了档：{which}。没有数不知道该在哪档。先换一张列得全的总表再查一轮；还查不到的从档里拿出来，"
            "单独放一栏「没查到，没法分档」，不说它有没有希望、稳不稳；哪档因此不够，照实写只找到几个",
            f"{which}没查到能分档的数，现在放的那一档不作数")


def hint(request: str) -> str:
    """用户要分档的，一开始就说怎么分：先定范围，再去找落在范围里的。不分档是空。"""
    if not (_ASKED.search(request) or _LEVELS.search(request)):
        return ""
    return ("要是按数的大小分档：先照用户自己的数定好每档从多少到多少（名次、排名是数越小越靠前），"
            "先找一张列得全的总表（一览表、汇总、排行）整张读下来，挑落在各档里的，再细查这几样，不要从最有名的开始一个个碰；"
            "查完用 calc（op 写 band）归档，照它归的写，每样把那个数写上。没查到数的哪档都不放，单独一栏写「没查到，没法分档」")
