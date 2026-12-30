"""一长列记录（车次、航班、商品）读下来，由程序排「用时最短、价格最低」，不让模型在几十条里用眼睛比。

两处用它：读完把排好的前几条告诉模型；交差时核对「最快、最便宜」说得对不对。
认不准的（字被挡住、只有半个价格、看不出有没有）不参加排，不拿没把握的去驳回答。
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

ROWS_MIN = 6      # 至少这么多条才排：几条的列表自己看得清
KNOWN = 0.6       # 有这一项的至少占这么多，才算这列记录有这一项
TOP = 5           # 每样告诉模型前几条
SAME_DIGITS = 0.8  # 这一列价格里这么多都是同样几位数：位数更少的是被挡住了一截
SHOWN = 3         # 驳回答时最多举几条
NAME_CHARS = 32

# 用时：「1小时14分」「2小时整」「59分」
_CLOCK = re.compile(r"(?<![\d:：.])([01]?\d|2[0-3])[:：]([0-5]\d)(?![\d:：])")
_TOOK = re.compile(r"(?<!\d)(\d{1,2})\s*(?:小时|时)\s*(?:(\d{1,2})\s*分|整)?|(?<!\d)(\d{1,3})\s*分(?!之|享|类|期|店)")
_PRICE = re.compile(r"[¥￥]\s*(\d{1,6}(?:\.\d{1,2})?)(?=\s*(?:起|$|[\s｜|，,。；;（(/+*]))"
                    r"|(?<![\d.])(\d{1,6}(?:\.\d{1,2})?)\s*元")
_FROM = re.compile(r"[¥￥]\s*\d+(?:\.\d+)?\s*起")
_GONE = "候补|售罄|无票|无货|缺货|已满|约满|抢光"
_STATE = re.compile(rf"([\u4e00-\u9fffA-Za-z]{{2,4}}?)({_GONE}|有票|有货|有房|充足|\d+\s*张|无)\S?")
_TITLE = re.compile(r"[^¥￥]*[\u4e00-\u9fffA-Za-z]{2}")
_GONE_ALONE = re.compile(r"售罄|无货|缺货|约满|抢光")

FAST = re.compile(r"最快(?!捷|的话|也)|最省时间?|(?:用时|耗时|时间|全程|路上)最短")
CHEAP = re.compile(r"最便宜|(?:价格|票价|价钱|价)最低(?!档)|最低价")
_ITEM = re.compile(r"^\s*(?:\d+\s*[.、)）]|[-*•]\s|#+\s|\|)")
_CODE = re.compile(r"[A-Za-z]{1,3}\d{1,5}")
_STOPS = "，,。；;！!\n|｜"
_ENDS = "。；;！!\n|｜"  # 一整句到哪为止
_COUNTS = {c: i for i, c in enumerate("一二三四五六七八九十", 1)} | {"两": 2}
_HOW_MANY = re.compile(r"的?(?:前)?\s*(\d{1,2}|[一二两三四五六七八九十])\s*[趟个班款家条部件种次辆]")
SETTLED = "读到这里就够了"  # 读的结果里的话：列表本来就排好序、要的几个齐了（settled）
SORTED_MIN = 8    # 至少看到这么多样，才说得准这一列是排好序的
SORTED_KINDS = 4  # 里面至少有这么多个不同的数
STRAY = 0.1       # 这么多以内的颠倒不算乱：夹着广告、推荐
TOP_LEAST = 2     # 要的是几个里面的前几名
_ONLY_IF = re.compile(r"如果|要是|若|只(?:从|看|算|坐|想|选)|限(?:定|于)|(?:出发|直达|直飞|到达|上车)的(?:话|里|车|班)")
_NOT_ALL = re.compile(r"(?:里|中|其中|这[两三几]\S?|之中|不是|不算|并非)\S{0,2}$")


@dataclass(frozen=True)
class Row:
    name: str
    start: int | None      # 开始的钟点（一天里第几分钟）
    minutes: int | None    # 用时
    price: float | None
    states: tuple[tuple[str, bool], ...] = ()  # （哪一种, 还有没有）
    gone: bool = False     # 整条写着卖完了


def _took(text: str) -> set[int]:
    out = set()
    for h, m, only in _TOOK.findall(text):
        out.add(int(only) if only else int(h) * 60 + int(m or 0))
    return {x for x in out if x > 0}


def _prices(text: str) -> list[float]:
    return [float(a or b) for a, b in _PRICE.findall(text)]


def _parse(text: str, whole: bool = False) -> Row | None:
    """一条记录。写着两种用时的（两条粘在一起了）不要。whole：这一列的价格都带「起」，没带的是被挡住了半截，不算。"""
    took, prices = _took(text), _prices(" ".join(_FROM.findall(text)) if whole else text)
    if len(took) > 1 or not (took or prices):
        return None
    parts = [p.strip() for p in re.split(r"[｜\n]", text) if p.strip()]
    titled = next((p for p in parts if _TITLE.match(p)), "")
    head = next((p for p in parts if _CLOCK.search(p)), titled)
    clock = _CLOCK.search(head)
    states = tuple(dict.fromkeys((k, not re.fullmatch(rf"{_GONE}|无|0\s*张", v))
                                 for word in re.split(r"[\s｜]+", text) for k, v in _STATE.findall(word)[:1]))
    name = re.sub(r"\s*[¥￥].*$", "", head)[:NAME_CHARS].strip()
    return Row(name, int(clock.group(1)) * 60 + int(clock.group(2)) if clock else None, next(iter(took), None),
               min(prices) if prices else None, states, bool(_GONE_ALONE.search(text)) and not any(ok for _, ok in states))


def _merge(same: Sequence[Row]) -> Row:
    """同一条读到了几遍（两屏重叠、接的地方）：每一项取出现最多的。"""
    def most(values: Iterable) -> object:
        got = Counter(v for v in values if v is not None)
        return got.most_common(1)[0][0] if got else None
    minutes, price = most(r.minutes for r in same), most(r.price for r in same)
    return Row(same[0].name, same[0].start, minutes if isinstance(minutes, int) else None,
               price if isinstance(price, float) else None,
               max((r.states for r in same), key=len), any(r.gone for r in same))


def _drop_cut_prices(rows: list[Row]) -> list[Row]:
    """「¥147」的后一位被按钮挡住，认出来是「¥14」：别的都是三位数，这个不当价格。"""
    digits = Counter(len(str(int(r.price))) for r in rows if r.price is not None)
    if not digits:
        return rows
    usual, n = digits.most_common(1)[0]
    if n < SAME_DIGITS * sum(digits.values()):
        return rows
    return [replace(r, price=None) if r.price is not None and len(str(int(r.price))) < usual else r for r in rows]


def rows_of(entries: Iterable[str], request: str = "", span: tuple[int, int] | None = None) -> list[Row]:
    """读到的一条条 → 能参加排的。request：用户的话，他点名要的那一种（「二等座」）没有了、看不清有没有的不算。
    span：只要这段钟点里开始的（第几分钟到第几分钟）。"""
    entries = list(entries)
    groups: dict[str, list[Row]] = {}
    priced = [t for t in entries if _prices(t)]
    whole = bool(priced) and sum(bool(_FROM.search(t)) for t in priced) >= KNOWN * len(priced)
    for text in entries:
        if (row := _parse(text, whole)) is not None:
            groups.setdefault(re.sub(r"\s+", "", row.name), []).append(row)
    rows = _drop_cut_prices([_merge(g) for g in groups.values()])
    if span is not None and sum(r.start is not None for r in rows) >= KNOWN * len(rows):
        rows = [r for r in rows if r.start is not None and span[0] <= r.start <= span[1]]
    named = Counter(k for r in rows for k in {k for k, _ in r.states} if k in request)
    wanted = [k for k, n in named.items() if n >= KNOWN * len(rows)]
    return [r for r in rows if not r.gone and all(dict(r.states).get(k, False) for k in wanted)]


def _with(rows: list[Row], key: str) -> list[Row]:
    got = [r for r in rows if getattr(r, key) is not None]
    return sorted(got, key=lambda r: getattr(r, key)) if len(got) >= ROWS_MIN and len(got) >= KNOWN * len(rows) else []


def said_minutes(n: int) -> str:
    h, m = divmod(n, 60)
    return f"{h} 小时 {m} 分" if h and m else f"{h} 小时" if h else f"{m} 分"


def _said(r: Row) -> str:
    return " ".join(x for x in (r.name, said_minutes(r.minutes) if r.minutes else "", f"¥{r.price:g}" if r.price else "") if x)


def digest(rows: list[Row]) -> str:
    """告诉模型的话：每样排前几条。没有可排的是空的。"""
    out = [f"{what}：" + "；".join(_said(r) for r in got[:TOP])
           for what, key in (("用时最短", "minutes"), ("价格最低", "price")) if (got := _with(rows, key))]
    if not out:
        return ""
    return "程序从读到的里排好了（用户点名要的那种没有了的、看不清的没算），说最快、最便宜照这个：" + "。".join(out)


def blocks(answer: str) -> list[str]:
    """回答按一条一条分开：编号那行带着下面缩进的几行。"""
    out: list[str] = []
    for line in answer.splitlines():
        if not line.strip():
            out.append("")
        elif _ITEM.match(line) or not out or not out[-1]:
            out.append(line)
        else:
            out[-1] += "\n" + line
    return [b for b in out if b]


def _clauses(block: str, word: re.Pattern[str]) -> list[str]:
    """这一条里说「最……」的那几小句；说的是「三趟里最快」「最快的之一」的不算。"""
    out = []
    for m in word.finditer(block):
        if _NOT_ALL.search(block[:m.start()]) or block[m.end():].startswith(("之一", "的之一")):
            continue
        a = max(block.rfind(x, 0, m.start()) for x in _STOPS) + 1
        whole = max(block.rfind(x, 0, m.start()) for x in _ENDS) + 1
        if _ONLY_IF.search(block[whole:m.start()]):  # 「只从虹桥走，最快也要 45 分」
            continue
        b = min((k for x in _STOPS if (k := block.find(x, m.end())) >= 0), default=len(block))
        out.append(block[a:b])
    return out


def _value(clause: str, block: str, key: str, rows: list[Row]) -> float | None:
    """说「最……」的那一条是多少：先看这小句写的数，再看它点的是哪一条（「G1916」），最后看整条里唯一的那个数。"""
    def written(text: str) -> set[float]:
        return {float(x) for x in (_took(text) if key == "minutes" else _prices(text))}
    if len(got := written(clause)) == 1:
        return got.pop()
    codes = {c.upper() for c in _CODE.findall(clause)}
    named = {getattr(r, key) for r in rows if codes & {c.upper() for c in _CODE.findall(r.name)}} - {None}
    if len(named) == 1:
        return float(named.pop())
    got = written(block)
    return got.pop() if len(got) == 1 else None


def how_many(request: str, word: re.Pattern[str]) -> int:
    """「最快的三趟」→ 3；没说几个是 0。"""
    asked = next((m for w in word.finditer(request) if (m := _HOW_MANY.match(request, w.end()))), None)
    return _COUNTS.get(asked[1]) or int(asked[1]) if asked and (asked[1] in _COUNTS or asked[1].isdigit()) else 0


def settled(rows: list[Row], wanted: list[Row], request: str) -> str:
    """这一列本来就是按用户要比的那样从小到大排的，而且要的那几个已经齐了：后面不用读，返回告诉模型的话。看不准是空的。
    rows：按页面先后读到的全部；wanted：里面符合用户条件的（那个时段的）。同一趟车有几条的，按它最小的那条排。"""
    for word, key, what, worse in ((FAST, "minutes", "用时从短到长", "慢"), (CHEAP, "price", "价格从低到高", "贵")):
        if not word.search(request):
            continue
        best: dict[str, float] = {}
        for r in rows:
            if (v := getattr(r, key)) is not None:
                name = code[0].upper() if (code := _CODE.search(r.name)) else r.name
                best[name] = min(best.get(name, v), v)
        order = list(best.values())
        if len(order) < SORTED_MIN or len(set(order)) < SORTED_KINDS \
                or sum(b < a for a, b in pairwise(order)) > STRAY * len(order):
            return ""
        n = how_many(request, word) or 1
        got = sorted(v for r in wanted if (v := getattr(r, key)) is not None)
        reached = min(order[-SORTED_KINDS:])  # 最后几样里最小的：夹着一个大的不算读到那了
        if len(got) < n or got[n - 1] >= reached:
            return ""
        return f"这一列本来就是按{what}排的，要的 {n} 个已经齐了，没读的只会更{worse}"
    return ""


def _left_out(answer: str, request: str, rows: list[Row], key: str, word: re.Pattern[str], what: str) -> str:
    """用户要最快、最便宜的几个，回答列的那几个里混进了排不上的：没列的那几个明明更靠前。"""
    n = how_many(request, word)
    listed = [b for b in blocks(answer) if _ITEM.match(b)]
    values = [_took(b) if key == "minutes" else set(_prices(b)) for b in listed]
    mine = [(b, float(min(v))) for b, v in zip(listed, values, strict=True) if len(v) == 1][:n]
    if n < TOP_LEAST or len(mine) < n:
        return ""
    worst = max(v for _, v in mine)
    said = {c.upper() for b, _ in mine for c in _CODE.findall(b)}
    better = [r for r in rows if getattr(r, key) < worst
              and (codes := {c.upper() for c in _CODE.findall(r.name)}) and not codes & said]
    if not said or not better:
        return ""
    shown = said_minutes(int(worst)) if key == "minutes" else f"¥{worst:g}"
    more = "；".join(_said(r) for r in better[:SHOWN])
    return f"列出的{what} {n} 个里有一个是 {shown}，读到的里还有更{what[1:]}、却没列的：{more}"


def wrong(answer: str, rows: list[Row], request: str = "") -> list[str]:
    """回答里说「最快、最便宜」的那一条，读到的里明明有更快、更便宜的：每样一句。看不出说的是多少的不查。
    request：用户的话，他要的是「最快的三趟」就把列的那几个一起核对。"""
    out = []
    for word, key, what in ((FAST, "minutes", "最快"), (CHEAP, "price", "最便宜")):
        if not (got := _with(rows, key)):
            continue
        said = [v for b in blocks(answer) for c in _clauses(b, word) if (v := _value(c, b, key, rows)) is not None]
        mine = max(said, default=0.0)
        if short := _left_out(answer, request, got, key, word, what):
            out.append(short)
        elif better := [r for r in got if getattr(r, key) < mine]:
            shown = said_minutes(int(mine)) if key == "minutes" else f"¥{mine:g}"
            more = "；".join(_said(r) for r in better[:SHOWN])
            out.append(f"说{what}的那一条是 {shown}，读到的里还有更{what[1:]}的：{more}")
    return out
