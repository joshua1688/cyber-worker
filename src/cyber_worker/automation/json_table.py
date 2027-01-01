"""json 里一条条的记录（网站、软件导出的订单、账单）摊成表（flatten）：一行一条，里面再套着的明细各占一行。"""
from __future__ import annotations

import json
import re
from pathlib import Path

SUFFIXES = (".json", ".jsonl", ".ndjson")
ROWS_MIN = 3             # 少于这么多条的是配置，不当表
COLUMNS_MAX = 40
SIZE_MAX = 30 * 2 ** 20
DEPTH = 4

Row = list[str]


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    return " ".join(str(value).split())


_AMOUNT = re.compile(r"[-+]?[¥￥$€]?\d[\d,]*\.\d+")  # 带小数的字当金额，编号、日期不算


def _amount(value: object) -> bool:
    return isinstance(value, float) or (isinstance(value, str) and bool(_AMOUNT.fullmatch(value.strip())))


def _records(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(x, dict) for x in value)


def _flat(record: dict, prefix: str = "") -> list[dict[str, str]]:
    """一条记录摊开：套着的对象写成「外面.里面」，套着的明细一条占一行、外面的格子跟着重复。
    外面的金额只写在第一行，有两组明细的只展开第一组，别的写有几条：重复了合计会算多。"""
    base: dict[str, str] = {}
    amounts: set[str] = set()
    inner: tuple[str, list[dict]] | None = None
    for key, value in record.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            base |= _flat({k: v for k, v in value.items() if not _records(v)}, f"{name}.")[0]
        elif _records(value) and inner is None:
            inner = name, value
        elif _records(value):
            base[name] = f"{len(value)} 条"
        elif isinstance(value, list):
            base[name] = "、".join(_cell(x) for x in value if not isinstance(x, (dict, list)))
        else:
            base[name] = _cell(value)
            if _amount(value):
                amounts.add(name)
    if inner is None:
        return [base]
    rows = [row for item in inner[1] for row in _flat(item, f"{inner[0]}.")]
    later = {k: "" if k in amounts else v for k, v in base.items()}
    return [(later if i else base) | row for i, row in enumerate(rows)]


def _found(value: object, name: str = "", depth: int = 0) -> list[tuple[str, list[dict]]]:
    """几组记录和各自的名字。"""
    if _records(value):
        assert isinstance(value, list)
        return [(name, value)] if len(value) >= ROWS_MIN else []
    if isinstance(value, dict) and depth < DEPTH:
        return [x for k, v in value.items() for x in _found(v, str(k), depth + 1)]
    return []


def tables(path: Path) -> dict[str, list[Row]]:
    """每组记录一张表，第一行是列名；不是一条条记录的（配置、一段嵌套的数据）是空的。"""
    if path.stat().st_size > SIZE_MAX:
        return {}
    try:
        text = path.read_text("utf-8-sig")
        value = json.loads(text) if path.suffix.lower() == ".json" else [json.loads(x) for x in text.splitlines() if x.strip()]
    except (ValueError, RecursionError):
        return {}
    out: dict[str, list[Row]] = {}
    for name, records in _found(value):
        rows = [row for r in records for row in _flat(r)]
        head = list(dict.fromkeys(k for row in rows for k in row))
        if 1 < len(head) <= COLUMNS_MAX:
            out[name if name not in out else f"{name} {len(out) + 1}"] = [head, *([row.get(k, "") for k in head] for row in rows)]
    return out


def lines_of(path: Path) -> list[str]:
    """照表格文件的样子一行一行写；摊不成表的是空的。"""
    return [line for name, rows in tables(path).items()
            for line in (f"【工作表：{name}】", *("\t".join(r) for r in rows))]
