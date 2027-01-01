"""回答里写出来的算式和合计，程序重算一遍（arithmetic verification）：算错一个数，后面的结论跟着错。

只查写明白了的：等式、表格里「计算 | 金额」两格、每列的合计行、单价乘次数、每月和一年。看不懂的一律不管。
"""
from __future__ import annotations

import itertools
import re
from collections.abc import Iterator

from cyber_worker.engine.cite import MARK
from cyber_worker.engine.voice import settlement

EXACT, ROUGH = 0.01, 0.06   # 差这么多以内算对得上：写「=」的 / 写「约」「≈」、带万的
SHOWN = 5                   # 一次最多说几处
_N = r"\d+(?:,\d{3})*(?:\.\d+)?\s*[%％万]?"
_UNIT = r"(?:\s*(?:元|块|个月|月|年|天|次|节|斤|克|人|张|份|盒|小时|分钟|g|kg)(?:/[\u4e00-\u9fffa-z]{1,2})?)?"
_OP = r"\s*[×xX*+＋÷/\-−–]\s*"
_EXPR = re.compile(rf"(?<![\d.\w])({_N}{_UNIT}(?:{_OP}{_N}{_UNIT})+)"
                   rf"\s*(=|＝|≈|约等于|就是|，?约)\s*(?:约\s*)?((?>{_N}))(?![\d:：…])")
_SIDE = re.compile(rf"{_N}{_UNIT}(?:{_OP}{_N}{_UNIT})*")  # 等号右边接着写的一段：「= 413 − 388.5 = 24.5」
_BARE = re.compile(rf"\s*({_N}{_UNIT}(?:{_OP}{_N}{_UNIT})+)\s*")
_AMOUNT = re.compile(rf"[\s*约≈]*({_N})\s*(?:元|块)?[\s*※]*")
_TOKEN = re.compile(rf"({_N}){_UNIT}|([×xX*+＋÷/\-−–])")
_RANGE = r"(\d+(?:\.\d+)?)(?:\s*[-–—~～到至]\s*(\d+(?:\.\d+)?))?"
_PER = re.compile(rf"{_RANGE}\s*(?:元|块)(?:钱)?\s*[/一每]\s*(节|次|斤|张|晚|份|小时|课时)")
_YEARLY = re.compile(r"每(?:个)?月[^\d，。；\n]{0,5}(\d+(?:\.\d+)?)\s*(?:元|块)[^。；\n\d]{0,12}"
                     r"(?:一年|全年|每年)[^\d，。；\n]{0,5}(\d+(?:\.\d+)?)\s*(万)?")
_TOTAL_ROW = re.compile(r"合计|总计|共计|总共")
_SUBTOTAL = re.compile(r"合计|总计|小计|共计|^\**(?:不)?含")
_SPREAD = re.compile(r"(\d+(?:\.\d+)?)(?:\s*[-–—~～]\s*(\d+(?:\.\d+)?))?")
_PLAIN_CELL = re.compile(r"[\s*约≈~～¥￥]*\d+(?:\.\d+)?(?:\s*[-–—~～]\s*\d+(?:\.\d+)?)?\s*"
                         r"(?:元|块|g|克|千卡|kcal|分钟|小时)?[\s*※]*")

SAME_RUN = 3  # 名字里连着这么多字一样，就当说的是同一项
_MONEY = re.compile(r"(\d+(?:\.\d+)?)\s*(?:元|块)")
_PRICE = re.compile(r"[\s~～约≈¥￥]*(\d+(?:\.\d+)?)\s*(?:元|块)?\s*")
_SAVED = re.compile(r"(?:能|可以?)?省(?:了|下)?\s*(?:约|大约)?\s*(\d+(?:\.\d+)?)\s*(?:元|块)")


def _num(text: str) -> float:
    text = text.replace(",", "").strip()
    if text[-1:] in "%％":
        return float(text[:-1]) / 100
    return float(text[:-1]) * 1e4 if text.endswith("万") else float(text)


def _value(expr: str) -> float | None:
    """只有加减乘除、没有括号：先乘除后加减。"""
    terms: list[float] = []
    op = "+"
    for number, sign in _TOKEN.findall(expr):
        if sign:
            op = {"×": "*", "x": "*", "X": "*", "＋": "+", "÷": "/", "−": "-", "–": "-"}.get(sign, sign)
            continue
        x = _num(number)
        if op == "*":
            terms[-1] *= x
        elif op == "/":
            if not x:
                return None
            terms[-1] /= x
        else:
            terms.append(-x if op == "-" else x)
    return sum(terms) if terms else None


def _off(right: float, said: float, near: float) -> bool:
    return abs(right - said) > max(0.6, abs(right) * near)


def _show(x: float) -> str:
    return f"{x:.0f}" if abs(x) >= 100 else f"{x:.4g}"


def _is_span(expr: str) -> bool:
    """不是算式的：「100-150」是一段，「12/26」「2026-12-31」是日期，「65 元 / 85g」是标价。"""
    if "/" in expr and re.search(r"[\u4e00-\u9fffa-zA-Z]", re.sub(r"[xX]", "", expr)):
        return True
    if re.fullmatch(r"\d{1,4}[/\-–]\d{1,2}(?:[/\-–]\d{1,2})?", expr.strip()):
        return True
    return not re.search(r"[×xX*+＋÷/−]|\s[-–]\s|\d-\d+-\d", expr)


def _mixed(expr: str) -> bool:
    """乘除里夹着一段（80-100 × 3）：算不出一个数。"""
    return bool(re.search(r"\d[-–]\d", expr)) and bool(re.search(r"[×xX*÷]", expr))


def _checked(text: str) -> Iterator[tuple[re.Match[str], float, bool]]:
    """每个写明白的等式：（位置，正确的值，写的对不对）。"""
    for m in _EXPR.finditer(text):
        if re.search(r"[×xX*+＋÷/\-−–)）]\s*$", text[:m.start()]):
            continue  # 前面还连着括号、算式：只截到了后半截
        expr, sign, said = m[1].strip(), m[2], m[3].strip()
        if _is_span(expr) or _mixed(expr) or (right := _value(expr)) is None:
            continue
        side = _SIDE.match(text, m.start(3))
        if side and len(side[0].rstrip()) > len(m[0]) + m.start() - m.start(3) and not _is_span(side[0]) \
                and (worth := _value(side[0])) is not None and not _off(right, worth, EXACT):
            continue  # 右边又是一个算式，两边相等：没写错
        rough = sign not in "=＝" or said[-1:] in "%％万"
        scale = 100 if said[-1:] in "%％" else 1
        yield m, right * scale, not _off(right * scale, _num(said) * scale, ROUGH if rough else EXACT)


def _equations(text: str) -> Iterator[str]:
    for m, right, fits in _checked(text):
        if not fits:
            yield f"{m[1].strip()} 应该是 {_show(right)}{'%' if m[3].strip()[-1:] in '%％' else ''}，不是 {m[3].strip()}"


_CHAIN = re.compile(r"[\d(（][\d,.()（）\s×xX*+＋÷/−–\-]*(?:[=＝][\d,.()（）\s×xX*+＋÷/−–\-]+){1,6}")
_NESTED = 4  # 括号最多几层


def _grouped(expr: str) -> float | None:
    """带括号的加减乘除：从里往外一层层算；括号配不上、看不懂是 None。"""
    expr = expr.replace("（", "(").replace("）", ")").strip()
    for _ in range(_NESTED):
        inner = re.search(r"\(([^()]*)\)", expr)
        if inner is None:
            break
        value = _value(inner[1])
        if value is None or value < 0:
            return None
        expr = f"{expr[:inner.start()]}{value:.6f}{expr[inner.end():]}"
    if re.search(r"[()]", expr) or not re.fullmatch(rf"{_N}(?:{_OP}{_N})*", expr):
        return None
    return _value(expr)


def _without_right_chains(text: str) -> str:
    """「(15000×12 + 60000) − 2600×12 = 240000 − 31200 = 208800」：几段算出来都相等的，只留第一段的原数。"""
    def one(m: re.Match[str]) -> str:
        sides = re.split(r"[=＝]", m[0].rstrip())
        values = [_grouped(x) for x in sides]
        first = values[0]
        if first is None or _is_span(sides[0]):
            return m[0]
        return sides[0] if all(v is not None and not _off(first, v, EXACT) for v in values[1:]) else m[0]
    return _CHAIN.sub(one, text)


def without_right_results(text: str) -> str:
    """算式后面算对了的结果去掉：是算出来的，不用出处。表格一行里「算式 | 结果」也算。"""
    text = _without_right_chains(text)
    for m, _right, fits in reversed(list(_checked(text))):
        if fits:
            text = text[:m.start(3)] + text[m.end(3):]
    if "|" in text:
        cells = text.split("|")
        for k, (a, b) in enumerate(itertools.pairwise(cells), 1):
            if (got := _pair(a, b)) and not _off(*got, ROUGH):
                cells[k] = " "
        text = "|".join(cells)
    return text


def right_results(text: str) -> set[str]:
    """写着算式、又算对了的那些结果（照原样的数字）。算式里代进去的数不在内，那些要另有来历。"""
    return {re.sub(r"[\s%％万]", "", m[3]) for m, _right, fits in _checked(text) if fits}


def has_right_sum(text: str) -> bool:
    """这句里写着算式，而且程序验过都算对了。"""
    fits = [ok for _m, _right, ok in _checked(text)]
    return bool(fits) and all(fits)


def _pair(a: str, b: str) -> tuple[float, float] | None:
    """相邻两格是「算式 | 结果」：（正确的值，写的值）。"""
    expr, said = _BARE.fullmatch(a.replace("*" * 2, "")), _AMOUNT.fullmatch(b)
    if not expr or not said or _is_span(expr[1]) or _mixed(expr[1]) or (right := _value(expr[1])) is None:
        return None
    return right, _num(said[1])


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


_WORKING = re.compile(r"计算|算式|怎么算|公式|算法|过程")
_RESULT = re.compile(r"结果|金额|小计|合计|总|费|钱|工资|应付|实付|花|得数|等于")


def _worked_cells(rows: list[list[str]]) -> Iterator[str]:
    """挨着的两列是「算式 | 结果」：哪几行算错了。表头没写明、又一行都对不上的，只是两列凑巧挨着
    （内存「12+512」旁边是评分「4.5」），不是算式。"""
    for k in range(max((len(r) for r in rows), default=0) - 1):
        got = [(r[k], r[k + 1], pair) for r in rows if k + 1 < len(r) and (pair := _pair(r[k], r[k + 1]))]
        off = [(a, b, right) for a, b, (right, said) in got if _off(right, said, ROUGH)]
        head = rows[0] if k + 1 < len(rows[0]) else ["", ""] * (k + 1)
        if off and (len(off) < len(got) or _WORKING.search(head[k]) or _RESULT.search(head[k + 1])):
            for a, b, right in off:
                yield f"{a.replace('**', '')} 应该是 {_show(right)}，不是 {b.strip('* 约≈※')}"


def _in_tables(text: str) -> Iterator[str]:
    """一行里一格是算式、下一格是结果；每列的合计行和上面各行加起来对不对。"""
    lines = text.split("\n")
    rows: list[list[str]] = []
    for line in [*lines, ""]:
        if line.lstrip().startswith("|"):
            rows.append(_cells(line))
            continue
        yield from _worked_cells(rows)
        yield from _columns(rows)
        rows = []


def _spread(cell: str) -> tuple[float, float] | None:
    if not _PLAIN_CELL.fullmatch(cell) or not (m := _SPREAD.search(cell)):
        return None
    return float(m[1]), float(m[2] or m[1])


def _columns(rows: list[list[str]]) -> Iterator[str]:
    if len(rows) < 5 or not _TOTAL_ROW.search(rows[-1][0]):
        return
    # 小计行（「不含门票」「含门票」「基础合计」）是前面几行加出来的，不再加一遍；「可选」的加不加都算对
    head, last = rows[0], rows[-1]
    body = [r for r in rows[2:-1] if not _SUBTOTAL.search(r[0])]
    fixed = [r for r in body if "可选" not in " ".join(r)]
    for k in range(1, min(len(head), len(last))):
        total, parts = _spread(last[k]), [_spread(r[k]) if k < len(r) else None for r in body]
        if total is None or any(p is None for p in parts) or "单价" in head[k]:
            continue
        low, high = sum(p[0] for p in parts if p), sum(p[1] for p in parts if p)
        if len(fixed) < len(body):
            least = [p for r in fixed if k < len(r) and (p := _spread(r[k]))]
            if not _off(sum(p[0] for p in least), total[0], ROUGH) and not _off(sum(p[1] for p in least), total[1], ROUGH):
                continue
        if _off(low, total[0], ROUGH) or _off(high, total[1], ROUGH):
            yield f"「{head[k]}」那一列加起来是 {_say(low, high)}，合计写的是 {_say(*total)}"


def _say(low: float, high: float) -> str:
    return _show(low) if low == high else f"{_show(low)}–{_show(high)}"


def _by_the_count(text: str) -> Iterator[str]:
    """「80–120 元/节，一年 80–100 节，3000–4000」：单价乘次数和写的总数一点不沾边才说。"""
    for sentence in re.split(r"[。；\n]", text):
        for price in _PER.finditer(sentence):
            rest = sentence[price.end():]
            counts = list(re.finditer(rf"(?:一年|全年|一共|总共|共)[^\d，]{{0,4}}{_RANGE}\s*{price[3]}", rest))
            if not counts:
                continue
            total = re.match(rf"[，,\s（(]*(?:一年|全年|一共|总共|合计|就是|大约|约|也就)*\s*{_RANGE}\s*"
                             r"(?:元|块)?(?![\d\s]*(?:节|次|斤|张|晚|份|小时|课时|分钟|%))",
                             rest[counts[-1].end():])
            if not total or float(total[1]) < 100:
                continue
            low = float(price[1]) * float(counts[-1][1])
            high = float(price[2] or price[1]) * float(counts[-1][2] or counts[-1][1])
            a, b = float(total[1]), float(total[2] or total[1])
            if b < low * (1 - ROUGH) or a > high * (1 + ROUGH):
                yield (f"「{price[0]}」乘「{counts[-1][0]}」应该是 {_say(low, high)}，不是 {_say(a, b)}")


def _by_the_year(text: str) -> Iterator[str]:
    for m in _YEARLY.finditer(text):
        right, said = float(m[1]) * 12, float(m[2]) * (1e4 if m[3] else 1)
        if said >= 12 and _off(right, said, ROUGH):
            yield f"每月 {m[1]} 元，一年应该是 {_show(right)}，不是 {m[2]}{m[3] or ''}"


def _prices(rows: list[list[str]]) -> list[float]:
    """价格表里各行的价：表头正好一列是「价」、两行以上写着单独一个价才算。"""
    column = [k for k, name in enumerate(rows[0]) if "价" in name] if len(rows) >= 4 else []
    if len(column) != 1:
        return []
    got = [_PRICE.fullmatch(r[column[0]]) for r in rows[2:] if column[0] < len(r)]
    return [float(m[1]) for m in got if m]


def _savings(text: str) -> Iterator[str]:
    """价格表下面紧跟着的「最便宜：甲，省 N 元」：N 要等于最低价和表里某一家的差。"""
    rows: list[list[str]] = []
    prices: list[float] = []
    for line in text.split("\n"):
        if line.lstrip().startswith("|"):
            rows.append(_cells(line))
            continue
        if rows:
            prices, rows = _prices(rows), []
        if not line.strip():
            continue
        if len(prices) >= 2 and "最便宜" in line and (m := _SAVED.search(line)):
            low, said = min(prices), float(m[1])
            gaps = [p - low for p in prices if p > low]
            if gaps and all(_off(g, said, ROUGH) for g in gaps):
                yield f"「{m[0]}」和上面的表对不上：最低 {low:g} 元，比别家便宜 {'、'.join(f'{g:.4g}' for g in gaps[:3])} 元"
        prices = []  # 只认紧跟着表的那一行


def _totals_against_details(text: str) -> Iterator[str]:
    """前面一张表写明细、后面一张表写合计：合计表里的一项，和明细里名字对得上的那几行，一行都对不上、加起来也对不上。"""
    tables: list[list[list[str]]] = []
    rows: list[list[str]] = []
    for line in [*text.split("\n"), ""]:
        if line.lstrip().startswith("|"):
            rows.append(_cells(line))
        elif rows:
            tables.append(rows)
            rows = []
    for before, after in itertools.pairwise(tables):
        if min(len(before), len(after)) < 4 or not _TOTAL_ROW.search(after[-1][0]) or len(after[0]) != 2:
            continue
        for name, amount in (r for r in after[2:-1] if len(r) == 2):
            said = _spread(amount)
            alike = [r for r in before[2:] if _shares(name, " ".join(r[:-1]))]
            costs = [m for r in alike if (m := _MONEY.search(r[-1]))]
            if said is None or said[0] != said[1] or not costs or len(costs) != len(alike):
                continue
            each = [float(m[1]) for m in costs]
            if all(_off(x, said[0], ROUGH) for x in [*each, sum(each)]):
                shown = "、".join(f"{x:g}" for x in each[:3])
                yield (f"「{name}」合计里写 {said[0]:g} 元，前面的明细里是 {shown} 元："
                       "弄清哪个对，两处写成一样，总数重算")


_LISTED = re.compile(r"^\s*(?:#+\s*)?(?:\d{1,2}\s*[.、．)）](?!\d)"
                     r"|第\s*[一二三四五六七八九\d]\s*[样件款个]|[一二三四五六七八九]、)")
_ITS_PRICE = re.compile(r"价格?\s*[:：]\s*(?:约|大约|≈)?\s*[¥￥]?\s*(\d+(?:\.\d+)?)"
                        r"\s*(?:元|块)?(?!\s*(?:[-–—~～到至]|\d))")
_ALL_OF = re.compile(r"(?:([两二三四五六七八九2-9])\s*[样件款个种])?[^，。；\n|\d]{0,8}"
                     r"(?:加起来|合计|总共|一共|总价|总计)[^，。；\n|\d]{0,6}"
                     r"(\d+(?:\.\d+)?)\s*(?:元|块)")
_COUNT = {c: i for i, c in enumerate("一二三四五六七八九", 1)} | {"两": 2}


def _listed_total(text: str) -> Iterator[str]:
    """一条条列了几样、每样写着一个价，又写了「三样加起来 N 元」：把几样的价加一遍。"""
    prices: list[list[float]] = []
    rest = []
    for line in text.split("\n"):
        if _LISTED.match(line):
            prices.append([])
        if prices and (m := _ITS_PRICE.search(line)):
            prices[-1].append(float(m[1]))
        else:
            rest.append(line)
    if len(prices) < 2 or any(len(p) != 1 for p in prices):  # 有哪样没写价、写了几个价：不知道该加哪个
        return
    each = [p[0] for p in prices]
    for m in _ALL_OF.finditer("\n".join(rest)):
        many = (_COUNT.get(m[1]) or int(m[1])) if m[1] else len(each)
        if many == len(each) and _off(sum(each), float(m[2]), ROUGH):
            shown = " + ".join(f"{x:g}" for x in each)
            yield f"{shown} = {sum(each):g} 元，不是「{m[0].strip()}」：价格、总价哪个错了改哪个，有预算的重新看超没超"
            return


def _shares(name: str, other: str) -> bool:
    return any(name[i:i + SAME_RUN] in other for i in range(len(name) - SAME_RUN + 1))


def certain(answer: str) -> list[str]:
    """不会看错的几种算错（明写的算式、一条条列着的价）：可以直接写给用户看的更正。"""
    text = MARK.sub("", answer).replace("**", "")
    return list(dict.fromkeys([*_equations(text), *(x.partition("：")[0] for x in _listed_total(text))]))[:SHOWN]


def wrong(answer: str) -> list[str]:
    """算错的几处，每处一句（正确的数写在里面）；没有是空的。"""
    text = MARK.sub("", answer).replace("**", "")
    found = [*_equations(text), *_in_tables(text), *_by_the_count(text), *_by_the_year(text),
             *_savings(text), *_totals_against_details(text), *_listed_total(text), settlement.wrong(text)]
    return list(dict.fromkeys(filter(None, found)))[:SHOWN]
