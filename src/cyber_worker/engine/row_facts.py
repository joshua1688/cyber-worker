"""回答里一条写的几样是不是原文里同一条的（record consistency）：车次配它自己的时间，电影配它自己的评分。

每个数单独看都读到过，拼在一起却是两条的，按「读到过没有」查不出来。只驳说得准的：
这一条自己有同一类的数，写的那个在原文里却只跟着别的条出现。看不出是谁的、原文里没有的都不算。
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise

from cyber_worker.engine.ranking import ROWS_MIN, blocks

SAME_CARD = 0.25  # 两段字的高度差在卡片间距的这么多以内，才算同一张卡片上的
LIST_MIN = 3      # 一屏上至少这么多条写着同一类的数，才算一列能比的
CODES_MIN = 3     # 原文里至少有这么多个不同的编号，才是一列带编号的东西
NAME = (2, 30)    # 名字的长短
HEAD = 12         # 不是列表的一条：名字要在开头这么多个字以内，才算整段在说它
SHOWN = 4         # 一次最多说几条
BARE_REST = 4     # 除了数还剩这么几个字（「人评」「出发」），还是光秃秃的数
QUOTE = 70        # 引的原文最多多长

_SPACED = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,3})((?: \d){2,5})(?!\d| \d(?!\d))")  # 「T 1 3 6 9次」：给读屏念的写法
_SAID_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3])点(?:([0-5]?\d)分|整)")
_CODE = re.compile(r"(?<![A-Za-z0-9.\-])[A-Z]{1,3}\d{2,5}(?![A-Za-z0-9.\-])")
_CLOCK = re.compile(r"(?<![\d:.])(?:[01]?\d|2[0-3]):[0-5]\d(?![\d:])")
_PRICE = re.compile(r"[¥￥]\s*(\d{1,6}(?:\.\d{1,2})?)(?![\d.]|\s*[万亿])|(?<![\d.])(\d{1,6}(?:\.\d{1,2})?)\s*元")
_SCORE = re.compile(r"(?<![\d.])(\d\.\d)(?![\d.])(?=\s*分)|评分\s*(\d\.\d)(?![\d.])")
_COUNT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?\s*[万亿]|\d{4,})(?=\s*(?:\+\s*)?(?:人|次|播放|条|个|评|$))")
_NAMED = re.compile(r"《([^《》\n]+)》|\*\*([^*\n]+)\*\*")
_LEAD = re.compile(r"\s*(?:\|\s*|(?:\d+\s*[.、)）]|[-*•])\s+)")
_LEAD_END = re.compile(r"\s*(?:[—–:|｜，,（(；;。\n]|\s-\s|\s{2,})")
_BARE = re.compile(r"[\d\s.:：,，、¥￥元分万人起]+")


@dataclass(frozen=True)
class Mixed:
    row: str                  # 回答里这一条的编号或名字
    values: tuple[str, ...]   # 不是它的那几样
    owner: str                # 原文里是谁的；没认出名字是空的
    quote: str

    def told(self) -> str:
        whose = f"「{self.owner}」" if self.owner else "另一条"
        return f"「{self.row}」那条写的 {'、'.join(self.values)}，读到的原文里是{whose}的（原文：{self.quote}）"


def plain(text: str) -> str:
    """读屏念的写法换成平常的：「T 1 3 6 9次」→「T1369次」，「13点5分」→「13:05」。"""
    text = _SPACED.sub(lambda m: m[1] + m[2].replace(" ", ""), text.replace("：", ":"))
    text = _SAID_CLOCK.sub(lambda m: f"{int(m[1]):02d}:{int(m[2] or 0):02d}", text)
    return re.sub(r"(?<=\d),(?=\d{3})", "", text)


def joined(entries: Iterable[str]) -> list[str]:
    """一条记录分成几段读到的（车次和时间一段、票价一段）：挨着、写着同一个编号的接成一条。"""
    texts = list(dict.fromkeys(map(plain, entries)))
    timed = Counter(c for t in texts if _CLOCK.search(t) for c in set(_CODE.findall(t)))
    out: list[str] = []
    last: set[str] = set()
    for text in texts:
        codes = set(_CODE.findall(text))
        # 同一个编号有好几条的（一趟车从几个站上），分不清票价是哪一条的：不接
        if len(codes) == 1 and codes == last and not _CLOCK.search(text) and timed[next(iter(codes))] == 1:
            out[-1] += f"｜{text}"
        else:
            out.append(text)
        last = codes
    return out


def prices_near(placed: Iterable[tuple[str, float]]) -> dict[str, str]:
    """一屏上 (字, 竖直中心) → {写着编号和钟点的那句: 同一张卡片上的票价}。
    同一趟车从几个站上就有几张卡片，读出来的先后不固定，只能按位置接：差不多同高的才算一张卡片上的，拿不准的不接。"""
    items = [(t, plain(t), y) for t, y in placed]
    rows = [(t, set(_CODE.findall(p)), y) for t, p, y in items if _CLOCK.search(p) and len(set(_CODE.findall(p))) == 1]
    ys = sorted(y for _, _, y in rows)
    pitch = min((b - a for a, b in pairwise(ys)), default=0.0)
    out: dict[str, str] = {}
    for text, p, y in items:
        codes = set(_CODE.findall(p))
        if len(codes) != 1 or _CLOCK.search(p) or not _PRICE.search(p) or not rows:
            continue
        near = min(rows, key=lambda r: abs(r[2] - y))
        if near[1] == codes and abs(near[2] - y) <= SAME_CARD * pitch:
            out[near[0]] = text
    return out


def coded(entries: Iterable[str]) -> list[str]:
    """看过的字里带编号的一条条（车次、航班）：零碎的字（「2 分钟」）不成一条，不拿去排。"""
    return [t for t in joined(entries) if _CODE.search(t) and _CLOCK.search(t)]


def listed(entries: Iterable[str]) -> list[str]:
    """整段读下来的内容里能排先后的一条条：带编号和钟点的够一列就只用它们，不够就原样。"""
    texts = list(entries)
    got = coded(texts)
    return got if len(got) >= ROWS_MIN else texts


def is_list(texts: Iterable[str], before: Iterable[str] = ()) -> bool:
    """画面上是不是一列能比的东西：好几条各写着同一类的数（评分、价格、钟点、播放量），而且不全一样。
    before：前面几屏看过的。这一屏多半没写数的（「暂无评分」），有一条写着，就连前面的一起算。"""
    here = list(texts)
    shown = {kind for t in here for kind, _ in _values(plain(t))}
    kinds: dict[str, list[str]] = {}
    for text in dict.fromkeys([*before, *here]):
        for kind, value in dict(_values(plain(text)).keys()).items():  # 一条里同一类只取一个
            kinds.setdefault(kind, []).append(value)
    return any(kind in shown and len(got) >= LIST_MIN and len(set(got)) > 1 for kind, got in kinds.items())


def first_values(text: str) -> dict[str, str]:
    """这段话里每一类数最先写的那个：{哪一类: 归一后的值}。"""
    out: dict[str, str] = {}
    for kind, value in _values(plain(text)):
        out.setdefault(kind, value)
    return out


def _values(text: str) -> dict[tuple[str, str], str]:
    """这段话里的几样数：（哪一类, 归一后的值）→ 写法。"""
    out: dict[tuple[str, str], str] = {}
    for m in _CLOCK.finditer(text):
        out.setdefault(("钟点", m[0].zfill(5)), m[0])
    for m in _PRICE.finditer(text):
        out.setdefault(("价格", f"{float(m[1] or m[2]):g}"), m[0].strip())
    for m in _SCORE.finditer(text):
        out.setdefault(("评分", m[1] or m[2]), m[1] or m[2])
    for m in _COUNT.finditer(text):
        out.setdefault(("数量", re.sub(r"\s", "", m[1])), m[1])
    return out


def _flat(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _names(block: str) -> list[str]:
    """这一条写的名字：书名号、加粗里的；没有就是打头那几个字、表格的头一两格。"""
    got = [(a or b).strip() for a, b in _NAMED.findall(block)]
    if not got and (lead := _LEAD.match(block)):
        rest = block[lead.end():]
        got = [x.strip() for x in rest.split("|")[:2]] if "|" in lead[0] else [_LEAD_END.split(rest, maxsplit=1)[0].strip()]
    return [n for n in got if _flat(n) and not _BARE.fullmatch(n) and not _values(n)]


def mixed(answer: str, entries: Iterable[str]) -> list[Mixed]:
    """回答里把两条拼成一条的。entries：读到的一条条原文。"""
    records = list(dict.fromkeys(plain(t) for t in entries if t.strip()))
    rows = blocks(plain(answer))
    flat = [_flat(r) for r in records]
    codes = {c for r in records for c in _CODE.findall(r)}
    if len(codes) < CODES_MIN:
        codes = set()
    names = {n for b in rows for n in _names(b)
             if NAME[0] <= len(_flat(n)) <= NAME[1] and not _CODE.search(n) and any(_flat(n) in f for f in flat)}
    owners = [{c for c in _CODE.findall(r) if c in codes} | {n for n in names if _flat(n) in f}
              for r, f in zip(records, flat, strict=True)]
    held = [_values(r) for r in records]
    out: list[Mixed] = []
    for block in rows:
        keys = ({c for c in _CODE.findall(block) if c in codes} or {n for n in _names(block) if n in names})
        if len(keys) != 1:  # 一条里提到两样：在比较，不知道数是谁的
            continue
        key = keys.pop()
        if block.find(key) > HEAD and not _LEAD.match(block):  # 一段话说到一半才提它：前面的数是别的
            continue
        if (found := _foreign(key, block, records, owners, held)) is not None:
            out.append(found)
    return out[:SHOWN]


def _bare(text: str, values: dict[tuple[str, str], str]) -> bool:
    """只有一个数、没说是谁的（「14:00」「6.2 万人评」）：和它同一条的那段另有一份，不能当依据。"""
    return len(_flat(text)) <= sum(len(_flat(v)) for v in values.values()) + BARE_REST


def _foreign(key: str, block: str, records: Sequence[str], owners: Sequence[set[str]],
             held: Sequence[dict[tuple[str, str], str]]) -> Mixed | None:
    """这一条里不是它自己的数：它自己有这一类的数，写的那个却只在别的条里。"""
    mine = [held[i] for i, who in enumerate(owners) if key in who]
    own = {kind for h in mine for kind, _ in h}
    shapes = [s for h in mine if len(s := {kind for kind, _ in h}) > 1]
    wrong: list[str] = []
    where: list[int] = []
    for value, shown in _values(block).items():
        at = [i for i, h in enumerate(held) if value in h]
        if value[0] not in own or any(key in owners[i] for i in at):
            continue
        # 别的条：写着别的编号，或者和这一条长得一样（几类数都对得上）。只有名字的要长得一样才算：聊天、文章里提到谁不等于是谁的
        others = [i for i in at if (owners[i] and _CODE.fullmatch(key)) or {kind for kind, _ in held[i]} in shapes]
        if others and all(i in others or _bare(records[i], held[i]) for i in at):
            wrong.append(shown)
            where.append(others[0])
    if not wrong:
        return None
    i = max(where, key=lambda i: sum(v in held[i] for v in _values(block)))
    return Mixed(key, tuple(wrong), min(owners[i], default=""), records[i][:QUOTE])
