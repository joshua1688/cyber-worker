"""数据透视表（行 × 列的汇总）：照表格文件算好每一格，日期能按年、季度、月、周合并。写错的抛 ValueError，说清楚能写什么。"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from pathlib import Path

from cyber_worker.automation import table_query as tq

UNITS = ("年", "季度", "月", "周", "日")
COLUMNS_MAX = 60
SHARES_MAX = 15
EMPTY = "（空的）"
_DATE = re.compile(r"(?:(\d{4})\s*[-/.年]\s*)?(\d{1,2})\s*[-/.月]\s*(\d{1,2})")

Key = tuple[str, str]  # （排序用的, 显示的）


def split_unit(name: str) -> tuple[str, str]:
    """「日期:月」→（列名, 按什么合并）；没写单位的是空的。"""
    head, _, unit = name.replace("：", ":").rpartition(":")
    if not head:
        return name.strip(), ""
    unit = unit.strip().removeprefix("按")
    if unit not in UNITS:
        raise ValueError(f"「{name}」冒号后面只能写 {'、'.join(UNITS)}")
    return head.strip(), unit


def _bucket(cell: str, unit: str) -> Key:
    """一格落在哪一组。日期认不出来的单独一组，不丢。"""
    if not unit:
        return (cell, cell) if cell else ("\uffff", EMPTY)
    m = _DATE.match(cell.strip())
    if m is None:
        return "\uffff", f"{cell or EMPTY}（不是日期）"
    y, mo, d = m[1] or "", int(m[2]), int(m[3])
    year = f"{y}-" if y else ""
    if unit == "年":
        return y, f"{y}年" if y else "没写年份"
    if unit == "季度":
        return f"{year}{(mo + 2) // 3}", f"{year}{(mo + 2) // 3}季度"
    if unit == "月":
        return f"{year}{mo:02}", f"{year}{mo:02}" if y else f"{mo}月"
    if unit == "日" or not y:
        return f"{year}{mo:02}-{d:02}", f"{year}{mo:02}-{d:02}"
    first = date(int(y), mo, d) - timedelta(days=date(int(y), mo, d).weekday())
    return first.isoformat(), f"{first:%m-%d} 起的一周"


def _short(keys: Iterable[Key]) -> dict[Key, str]:
    """都是同一年的月份：写「1月」，不写「2026-01」。"""
    every = list(keys)
    months = [re.fullmatch(r"(\d{4})-(\d\d)", k[1]) for k in every]
    same = len({m[1] for m in months if m}) == 1
    return {k: f"{int(m[2])}月" if m and same else k[1] for k, m in zip(every, months, strict=True)}


def grid(path: Path, *, by: str, across: str = "", of: str = "", sheet: str = "", where: list[dict] | None = None,
         ) -> list[list[str]]:
    """表头、一行一组、最后一行合计。of 没写的数行数，写几列（顿号隔开）就一列列合计。日期按先后排，别的按合计从大到小排。"""
    head, rows, _ = tq.picked(path, sheet=sheet, where=where)
    (row_name, row_unit), (col_name, col_unit) = split_unit(by), split_unit(across) if across else ("", "")
    at = tq.column(head, row_name)
    wanted = [x.strip() for x in re.split(r"[、,，]", of) if x.strip()]
    if across and len(wanted) > 1:
        raise ValueError("写了 across，of 就只能写一列")
    values = [tq.column(head, x) for x in wanted]
    over = tq.column(head, col_name) if across else None
    sums: dict[Key, dict[Key, float]] = {}
    for r in rows:
        line = sums.setdefault(_bucket(tq.cell_at(r, at), row_unit), {})
        col = _bucket(tq.cell_at(r, over), col_unit) if over is not None else ("", "")
        if not values:
            line[col] = line.get(col, 0.0) + 1
        for i, value in enumerate(values):
            if (n := tq.number(tq.cell_at(r, value))) is not None:
                key = col if across else (str(i), head[value])
                line[key] = line.get(key, 0.0) + n
    if not any(sums.values()):
        raise ValueError("没有能算的行")
    cols = sorted({c for line in sums.values() for c in line}, key=lambda c: c[0]) if across or len(wanted) > 1 else []
    if len(cols) > COLUMNS_MAX:
        raise ValueError(f"「{across}」有 {len(cols)} 种，横着排不下：日期写「{col_name}:月」这样合并，或者换一列")
    if across and not col_unit:
        cols.sort(key=lambda c: -sum(line.get(c, 0) for line in sums.values()))
    lines = sorted(sums, key=lambda k: k[0]) if row_unit else sorted(sums, key=lambda k: -abs(sum(sums[k].values())))
    names, titles = _short(lines), _short(cols)
    whole = not cols or bool(across)  # 几列不同的东西（公里、用时）加在一起没有意义
    out = [[row_unit or head[at], *(titles[c] for c in cols), *([("合计" if of else "行数")] if whole else [])]]
    for k in lines:
        out.append([names[k], *(_shown(sums[k].get(c, 0)) for c in cols), *([_shown(sum(sums[k].values()))] if whole else [])])
    out.append(["合计", *(_shown(sum(line.get(c, 0) for line in sums.values())) for c in cols),
                *([_shown(sum(n for line in sums.values() for n in line.values()))] if whole else [])])
    return out


def shares(rows: list[list[str]]) -> str:
    """每组占合计的几成（写回答常要用，省得再算一遍）；组太多、有负数的不写。"""
    whole, parts = tq.number(rows[-1][-1]), [(r[0], tq.number(r[-1])) for r in rows[1:-1]]
    if not whole or not 2 <= len(parts) <= SHARES_MAX or any(n is None or n < 0 for _, n in parts):
        return ""
    return "占合计：" + "、".join(f"{name} {100 * (n or 0) / whole:.1f}%" for name, n in parts)


def _shown(n: float) -> str:
    return f"{round(n, 2):.10g}"


FOUND_MIN = 3   # 这么多个数找不到来历才算编的：一两个可能是四舍五入
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _values(text: str) -> set[float]:
    return {round(float(x.replace(",", "")), 2) for x in _NUM.findall(text) if x.replace(",", "")}


def made_up(rows: Sequence[Sequence[object]], sources: Sequence[Path], material: str) -> list[str]:
    """照着表格做的新表里，哪些数在原表、算出来的结果、读到的内容里都没有：多半是模型心算的。小整数（序号、个数）不管。"""
    known = _values(material)
    for path in sources:
        try:
            for sheet in tq.tables(path).values():
                known |= {round(abs(n), 2) for r in sheet for c in r if (n := tq.number(c)) is not None}
        except (OSError, ValueError):
            return []
    odd = [str(c).strip() for r in rows[1:] for c in r if (n := tq.number(str(c if c is not None else ""))) is not None
           and round(abs(n), 2) not in known and not (float(n).is_integer() and abs(n) < 100)]
    return odd if len(odd) >= FOUND_MIN else []
