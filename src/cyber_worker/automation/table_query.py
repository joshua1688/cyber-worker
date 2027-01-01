"""表格文件（Excel、csv）里筛选、分组、合计：程序照文件算，模型不用把几十个数一个个抄出来。

列名对得上就行（多写少写几个字也认，对上几列的不猜）；数里的逗号、¥、「元」不影响；空的、写着字的（缺考）不算进去，会说有几个。
"""
from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable, Sequence
from pathlib import Path

from cyber_worker.automation import documents, json_table, kit

KINDS = (*documents.SHEET, ".csv", ".tsv")
READ_KINDS = (*KINDS, *json_table.SUFFIXES)
GROUPS_MAX = 60
SHOWN_MAX = 30
REPEATED = 0.6  # 不同的值不超过行数的这么多，才算「同一样出现好几回」
HEAD_ROWS = 10  # 表头在最前面这么多行里找
_NUMBER = re.compile(r"[-+−]?[¥￥$€]?\s*[-+]?\d[\d,]*(?:\.\d+)?\s*(?:[万亿]?元?|%)?")
_SCALE = {"万": 1e4, "亿": 1e8}

Row = list[str]


def number(text: str) -> float | None:
    """一格里的数；不是数的（缺考、—）是 None。括号括起来的是负数（记账的写法）。"""
    t = text.strip().replace("−", "-")
    wrapped = re.fullmatch(r"\((.+)\)", t)
    t = wrapped[1] if wrapped else t
    if not _NUMBER.fullmatch(t):
        return None
    m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    assert m is not None
    value = float(m[0].replace(",", "")) * next((s for k, s in _SCALE.items() if k in t), 1)
    return -value if wrapped or "-" in t[:m.start()] else value


def tables(path: Path) -> dict[str, list[Row]]:
    """每张工作表的行。csv 只有一张。"""
    if path.suffix.lower() in documents.SHEET:
        out: dict[str, list[Row]] = {}
        for line in documents.lines_of(path):
            if m := re.fullmatch(r"【工作表：(.*)】", line):
                out[m[1]] = []
            else:
                out[next(reversed(out))].append(line.split("\t"))
        return out
    if path.suffix.lower() in json_table.SUFFIXES:
        if not (found := json_table.tables(path)):
            raise ValueError(f"「{path.name}」里不是一条条的记录，摊不成表")
        return found
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError(f"「{path.name}」认不出编码")
    mark = "\t" if path.suffix.lower() == ".tsv" else ","
    return {"": [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=mark) if any(c.strip() for c in r)]}


def split_head(rows: list[Row]) -> tuple[Row, list[Row]]:
    """表头和下面的内容：表头是最前面几行里格子最满、又没有数的那行（上面可能有大标题）。"""
    best = max(range(min(len(rows), HEAD_ROWS)), key=lambda i: (
        sum(bool(c) for c in rows[i]) - 2 * sum(number(c) is not None for c in rows[i]), -i), default=None)
    if best is None:
        raise ValueError("表里没有内容")
    return rows[best], rows[best + 1:]


def column(head: Row, name: str) -> int:
    want = "".join(name.split())
    names = ["".join(c.split()) for c in head]
    hits = [i for i, c in enumerate(names) if c == want] or [i for i, c in enumerate(names) if c and (want in c or c in want)]
    if len(hits) != 1:
        raise ValueError(f"{'没有' if not hits else '不止一列叫'}「{name}」，列名有：{'、'.join(c for c in head if c)}")
    return hits[0]


_DAY_END = r"\s*[日号]?(?=$|[\sT（(,，周星上下])"
_DAY = re.compile(r"(?:(\d{4})\s*[-/.年]\s*)?(\d{1,2})\s*[-/月]\s*(\d{1,2})" + _DAY_END)
_DAY_DOTS = re.compile(r"(\d{4})\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})\.?" + _DAY_END)  # 没写年份的「12.5」是数
_DAY_PACKED = re.compile(r"((?:19|20)\d{2})(\d{2})(\d{2})$")


def day_of(cell: str) -> tuple[int, ...]:
    """一格里的日期（年, 月, 日）；没写年份的只有（月, 日）；不是日期是空的。"""
    cell = cell.strip()
    m = _DAY.match(cell) or _DAY_DOTS.match(cell) or _DAY_PACKED.match(cell)
    if m is None or not (1 <= int(m[2]) <= 12 and 1 <= int(m[3]) <= 31):
        return ()
    return tuple(int(x) for x in m.groups() if x)


def _bound(cell: str, limit: str, ok: Callable[[int], bool]) -> bool:
    """比大小：两边都是日期按先后比（写法不同也行），都是数按数比，不然按字比。"""
    if (x := day_of(cell)) and (y := day_of(limit)):
        short = 3 - min(len(x), len(y))  # 有一边没写年份（12/5）：只比月和日
        x, y = x[-(3 - short):], y[-(3 - short):]
        return ok((x > y) - (x < y))
    a, b = number(cell), number(limit)
    if a is not None and b is not None:
        return ok((a > b) - (a < b))
    return bool(cell) and a is None and b is None and not day_of(limit) and ok((cell > limit) - (cell < limit))


WORDS = {"is": "是「{}」", "has": "含「{}」", "not": "不是「{}」", "lacks": "不含「{}」", "min": "≥ {}", "max": "≤ {}"}


def _meets(cell: str, key: str, want: str) -> bool:
    if key == "is":
        return cell == want or (number(cell) is not None and number(cell) == number(want))
    if key == "has":
        return want in cell
    if key == "not":
        return cell != want
    if key == "lacks":
        return want not in cell
    return _bound(cell, want, (lambda sign: sign >= 0) if key == "min" else (lambda sign: sign <= 0))


def _unreadable(cell: str, limit: str) -> bool:
    """比大小时这一格既不是日期也不是数，和要比的对不上：不能当成不符合悄悄丢掉。"""
    if day_of(limit):
        return bool(cell) and not day_of(cell)
    return bool(cell) and number(limit) is not None and number(cell) is None


def _tests(rule: dict) -> list[tuple[str, str]]:
    out = [(k, str(v).strip()) for k, v in rule.items() if k != "col"]
    if odd := [k for k, _ in out if k not in WORDS]:
        raise ValueError(f"where 里没有「{odd[0]}」，能写 is、has、not、lacks、min、max")
    if not out:
        raise ValueError("where 每项要写 col 和 is / has / not / lacks / min / max 里的一个")
    return out


def _limit(head: Row, at: int, rows: list[Row], key: str, want: str) -> int | None:
    """条件写的是另一列的名字（现有 max 最低库存）：是第几列；是个值就是 None。拿数比不是数的东西直接说，不当成一行都没有。"""
    if key in ("has", "lacks") or number(want) is not None:
        return None
    names = ["".join(c.split()) for c in head]
    if (name := "".join(want.split())) in names and not (key in ("is", "not") and any(cell_at(r, at) == want for r in rows)):
        return names.index(name)
    cells = [c for r in rows if (c := cell_at(r, at))]
    if key in ("min", "max") and not day_of(want) and cells and all(number(c) is not None for c in cells):
        raise ValueError(f"「{want}」不是数，也不是列名，不能拿来和「{head[at]}」比；列名有：{'、'.join(c for c in head if c)}")
    return None


def _operand(cell: str) -> float | str | None:
    """放进算式的一格：数，或者写全了年月日的日期；都不是的是 None。"""
    day = day_of(cell)
    if len(day) == 3 and day[0] > 999:
        return f"{day[0]:04d}-{day[1]:02d}-{day[2]:02d}"
    return number(cell)


def with_columns(head: Row, rows: list[Row], add: str) -> tuple[Row, list[Row]]:
    """照算式多出一列：「缺口=最低库存-现有」，几个用分号隔开，后面的能用前面的。有一格不是数的那行空着。"""
    for one in filter(None, (x.strip() for x in re.split("[;；]", add))):
        name, sign, expr = one.replace("＝", "=").partition("=")
        if not sign or not name.strip() or not expr.strip():
            raise ValueError("add 写成「新列名=算式」，算式里用列名，比如 差额=应收-实收")
        known = {c: i for i, c in enumerate(head) if c}
        names = re.compile("|".join(re.escape(c) for c in sorted(known, key=len, reverse=True)))
        if not names.search(expr):
            raise ValueError(f"「{expr.strip()}」里没有列名，列名有：{'、'.join(known)}")
        out = []
        for r in rows:
            values = {c: _operand(cell_at(r, known[c])) for c in names.findall(expr)}
            filled = expr
            for c in sorted(values, key=len, reverse=True):
                filled = filled.replace(c, f"({values[c]})")
            try:
                got = "" if None in values.values() else kit.calc(filled)
            except ZeroDivisionError:
                got = ""
            except SyntaxError as e:
                raise ValueError(f"「{expr.strip()}」算不了：只能用列名、数字和 + - * / ( )") from e
            out.append([*(cell_at(r, i) for i in range(len(head))), got])
        head, rows = [*head, name.strip()], out
    return head, rows


def sorted_by(rows: list[Row], at: int, top: int) -> list[Row]:
    """这一列最大的前几行；top 是负的：最小的几行。不是数的不排。"""
    kept = [(n, r) for r in rows if (n := number(cell_at(r, at))) is not None]
    return [r for _, r in sorted(kept, key=lambda x: x[0], reverse=top > 0)[:abs(top)]]


def _sum_up(rows: list[Row], at: int | None, name: str) -> str:
    if at is None:
        return f"{len(rows)} 行"
    values = [n for r in rows if (n := number(cell_at(r, at))) is not None]
    odd = len(rows) - len(values)
    if not values:
        return f"{len(rows)} 行，{name}里没有数"
    total = round(sum(values), 6)
    return (f"{len(rows)} 行，{name}合计 {total:.10g}，平均 {total / len(values):.6g}，"
            f"最大 {max(values):.10g}，最小 {min(values):.10g}"
            + (f"（有 {odd} 行这一格不是数，没算进去）" if odd else ""))


def _weight(rows: list[Row], at: int | None) -> float:
    """分组按这个从大到小排：合计，没说合计哪列就按行数。"""
    return len(rows) if at is None else abs(sum(number(cell_at(r, at)) or 0 for r in rows))


def cell_at(row: Row, i: int) -> str:
    return row[i] if i < len(row) else ""


def picked(path: Path, *, sheet: str = "", where: list[dict] | None = None,
           add: str = "") -> tuple[Row, list[Row], list[str]]:
    """表头、符合条件的行、开头那句说明（一共几行、筛出几行、还有哪些工作表）。"""
    if path.suffix.lower() not in READ_KINDS:
        raise ValueError(f"只能算表格文件（{' '.join(READ_KINDS)}）")
    every = tables(path)
    names = [n for n, rows in every.items() if rows]
    if sheet and sheet not in every:
        raise ValueError(f"没有「{sheet}」这张工作表，有：{'、'.join(names)}")
    if not names:
        raise ValueError(f"「{path.name}」是空的")
    head, rows = split_head(every[sheet or names[0]])
    if add:
        head, rows = with_columns(head, rows, add)
    total, said, odd = len(rows), [], []
    for rule in where or []:
        at = column(head, str(rule.get("col") or ""))
        for key, want in _tests(rule):
            other = _limit(head, at, rows, key, want)
            if key in ("min", "max") and other is None:
                odd += [c for r in rows if _unreadable(c := cell_at(r, at), want)]
            rows = [r for r in rows if _meets(cell_at(r, at), key, want if other is None else cell_at(r, other))]
            said.append(f"{head[at]} {WORDS[key].format(want)}")
    lines = [f"「{path.name}」{f'工作表「{sheet or names[0]}」' if len(names) > 1 else ''}一共 {total} 行"
             + (f"，{'、'.join(said)} 的 {len(rows)} 行" if said else "")]
    if odd:
        lines.append(f"注意：有 {len(odd)} 行认不出是多少、没算进去：{'、'.join(dict.fromkeys(odd[:6]))}。自己看看该不该算")
    if len(names) > 1 and not sheet:
        lines.append(f"还有工作表：{'、'.join(names[1:])}（要算它就写 sheet）")
    return head, rows, lines


def _repeated(head: Row, rows: list[Row], skip: set[int]) -> list[int]:
    """哪几列是「同一样出现好几回」的名字（商品、店、人）：数、日期、只有一种的不算。"""
    out = []
    for i, name in enumerate(head):
        cells = [c for r in rows if (c := cell_at(r, i).strip())]
        if not name or i in skip or len(cells) < len(rows) or any(number(c) is not None or day_of(c) for c in cells):
            continue
        if 1 < len(set(cells)) <= len(cells) * REPEATED:
            out.append(i)
    return out[:2]


def _together(head: Row, rows: list[Row], value: int, top: int, skip: set[int]) -> list[str]:
    """要最多的前几个、没说按什么分组：把同一样加在一起的前几个也写上，单独一行最大的不一定是它要的。"""
    out = []
    for at in _repeated(head, rows, skip | {value}):
        groups: dict[str, list[Row]] = {}
        for r in rows:
            groups.setdefault(cell_at(r, at), []).append(r)
        best = sorted(groups.items(), key=lambda g: -_weight(g[1], value))[:max(top, 3)]
        out.append(f"同一个「{head[at]}」的加在一起，{head[value]}最多的："
                   + "、".join(f"{k} {sum(number(cell_at(r, value)) or 0 for r in g):.10g}（{len(g)} 行）" for k, g in best))
    if out:
        out.append("（用户问的是哪几样、哪几家，看加在一起的；问的是哪一笔、哪一行，看上面列的）")
    return out


def query(path: Path, *, sheet: str = "", where: list[dict] | None = None, by: str = "", of: str = "",
          top: int = 0, add: str = "") -> str:
    """筛出来的有几行、每组合计多少；top：of 这一列最大的前几行（负数是最小的几行）。写错的抛 ValueError，说清楚能写什么。"""
    head, rows, lines = picked(path, sheet=sheet, where=where, add=add)
    said = where or []
    if top and not of and not by and add:  # 要前几个、没说按哪列：就是刚算出来的那列
        of = head[-1]
    value = column(head, of) if of else None
    if by and rows:
        at = column(head, by)
        groups: dict[str, list[Row]] = {}
        for r in rows:
            groups.setdefault(cell_at(r, at) or "（空的）", []).append(r)
        ranked = sorted(groups.items(), key=lambda g: -_weight(g[1], value))
        minus = value is not None and any((number(cell_at(r, value)) or 0) < 0 for r in rows)
        whole = 0 if minus or len(ranked) < 2 else sum(_weight(g, value) for _, g in ranked)  # 有负数的说不清占几成
        for k, g in ranked[:GROUPS_MAX]:
            lines.append(f"- {k}：{_sum_up(g, value, of)}" + (f"，占 {100 * _weight(g, value) / whole:.1f}%" if whole else ""))
        if len(ranked) > GROUPS_MAX:
            lines.append(f"（一共 {len(ranked)} 组，只列了最大的 {GROUPS_MAX} 组）")
    if rows:
        lines.append(f"全部：{_sum_up(rows, value, of)}")
    together = _together(head, rows, value, top, {column(head, str(w.get("col") or "")) for w in said}) \
        if top > 0 and value is not None and not by else []
    if top and value is not None:
        rows = sorted_by(rows, value, max(-SHOWN_MAX, min(top, SHOWN_MAX)))
    if (top or said or (add and not by)) and len(rows) > 0:  # 多算了一列：不列出来就看不到
        lines.append("\t".join(head))
        lines += ["\t".join(r) for r in rows[:SHOWN_MAX]]
        if len(rows) > SHOWN_MAX:
            lines.append(f"（还有 {len(rows) - SHOWN_MAX} 行没列）")
    return "\n".join(lines + together)


LEFT_SHARE = 0.5  # 没进新表的超过这么多：本来就是挑几行出来，不提醒
LEFT_SHOWN = 8


def _marks(row: Sequence[object]) -> set[str]:
    """一行靠什么认：第一格的名字，和长号码（电话、单号；写法里的空格、横杠、+86 不算）。"""
    cells = [str(c or "").strip() for c in row]
    out = {c for c in cells[:1] if len(c) >= 2 and number(c) is None}
    for c in cells:
        digits = re.sub(r"^(?:\+?86)(?=1\d{10}$)", "", re.sub(r"[\s\-]", "", c))
        if re.fullmatch(r"\d{7,}", digits):
            out.add(digits)
    return out


def left_out(path: Path, new: Sequence[Sequence[object]]) -> list[str]:
    """原表里哪几行在新表里一点影子都没有：整理、去重时拿不准的常常就这么丢了。"""
    try:
        rows = [r for sheet in tables(path).values() if sheet for r in split_head(sheet)[1]]
    except (OSError, ValueError):
        return []
    kept = set().union(*(_marks(r) for r in new)) if new else set()
    known = [(r, m) for r in rows if (m := _marks(r))]
    gone = [r for r, m in known if not m & kept]
    return [" ".join(c for c in r if c) for r in gone] if known and len(gone) <= len(known) * LEFT_SHARE else []
