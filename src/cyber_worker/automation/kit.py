"""给模型调用的小工具：程序算、程序连着做，比模型一步步想快得多。结果只给模型几个字。

这里只放纯计算（不碰屏幕），连着操作的部分在 live.LiveRunner 里。
"""

from __future__ import annotations

import ast
import datetime
import operator
import re
from collections import deque
from collections.abc import Callable

from cyber_worker.automation import date_math
from cyber_worker.engine import solve
from cyber_worker.engine.bands import amount

_ROW = re.compile(r"^第\s*(\d+)\s*行\s*[：:]?\s*(.*)$")
MOVES = {"Up": (-1, 0), "Down": (1, 0), "Left": (0, -1), "Right": (0, 1)}


def parse_grid(texts) -> list[list[str]]:
    """画面上「第 N 行：口 墙 头 …」这样的格子地图（一段字里有好几行也认）。没有就是空的。"""
    texts = list(texts)  # 可能是只能走一遍的生成器：下面要看两遍
    rows: dict[int, list[str]] = {}
    for text in texts:
        for part in re.split(r"(?=第\s*\d+\s*行)", text):
            m = _ROW.match(part.strip())
            if not m:
                continue
            body = m[2].strip()
            cells = body.split() if " " in body else list(body)
            if cells:
                rows[int(m[1])] = cells
    if not rows:
        return plain_map(texts)
    return [rows.get(r, []) for r in range(max(rows) + 1)]


MAP_ROWS, MAP_COLS = 3, 3  # 至少这么多行、每行这么多格才当成地图：短的可能只是几个词


def plain_map(texts) -> list[list[str]]:
    """没有写「第 N 行」的地图：就是一行行一样长的字符（"#####" / "#我.G#" / "#####"），一个字符一格。
    画面上读出来时，可能整张地图是一段字（换行变成了空格），也可能一行是一段：所以把所有的字按空白切开，
    找连着的、一样长的那一串，够多行才算，取最长的一串。"""
    rows = [row for text in texts for row in text.split()]
    best: list[str] = []
    run: list[str] = []
    for row in [*rows, ""]:
        if run and len(row) == len(run[0]):
            run.append(row)
            continue
        if len(run) >= MAP_ROWS and len(run) > len(best):
            best = run
        run = [row] if len(row) >= MAP_COLS else []
    return [list(r) for r in best]


def find(grid: list[list[str]], symbol: str) -> list[tuple[int, int]]:
    return [(r, c) for r, row in enumerate(grid) for c, cell in enumerate(row) if cell == symbol]


def route(grid: list[list[str]], me: str, to: str, avoid) -> list[str] | None:
    """从 me 走到最近的 to 的最短按键（不走 avoid 的格子、不出地图）。走不到返回 None。"""
    starts, goals = find(grid, me), set(find(grid, to))
    if not starts or not goals:
        return None
    blocked = set(avoid)
    start = starts[0]
    prev: dict[tuple[int, int], tuple[tuple[int, int], str] | None] = {start: None}
    queue = deque([start])
    while queue:
        at = queue.popleft()
        if at in goals:
            keys = []
            while prev[at] is not None:
                at, key = prev[at]
                keys.append(key)
            return keys[::-1]
        for key, (dr, dc) in MOVES.items():
            nxt = (at[0] + dr, at[1] + dc)
            r, c = nxt
            if nxt in prev or not (0 <= r < len(grid) and 0 <= c < len(grid[r])):
                continue
            if grid[r][c] in blocked and nxt not in goals:
                continue
            prev[nxt] = (at, key)
            queue.append(nxt)
    return None


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
POWER_MAX = 1000  # 次方最多到这么大：利息按月滚几十年也够，再大会算到卡住


def _power(base: float, exponent: float) -> float:
    if abs(exponent) > POWER_MAX or abs(base) > 1e6:
        raise ValueError("次方太大")
    got = float(base) ** exponent
    if isinstance(got, complex):
        raise ValueError("负数不能开方")
    return got


FAR = 10  # 往后推这么多年以上，那时的钱和今天的钱就差得多了
_GROWTH = re.compile(r"(?<![\d./])\(?\s*1(?:\.(?:0\d+|1\d*)|\s*\+\s*0\.[01]\d*)\s*\)?\s*(?:\^|\*\*)\s*\(?\s*(\d+)")


def far_money(exprs: list[str]) -> str:
    """算式里按每年涨一点推了很多年（1.05^23）：提醒写清是那时候的钱。没有是空的。"""
    years = [n for x in exprs for m in _GROWTH.finditer(str(x)) if FAR <= (n := int(m[1])) <= 60]
    if not years:
        return ""
    return (f"（往后推了 {max(years)} 年：结果要是钱，那是那时候的钱，看着比今天多。给用户写结论时写明这一点，"
            "同时写折成今天大约多少：没乘这个涨幅、照现在的标准算出来的那个数）")


def top(items, count: int = 0) -> str:
    """按数从大到小排好，一行一个（写法不一样的先换算成同一种）：[{name, value}]，count = 只要前几名。"""
    rows = [(str(x["name"]), str(x["value"]), amount(x["value"])) for x in items or []]
    if not rows:
        raise ValueError("没有要排的：items 每项写 name 和 value")
    rows.sort(key=lambda r: -r[2])
    kept = rows[:count] if count > 0 else rows
    lines = [f"{i}. {name}（{value}）" for i, (name, value, _) in enumerate(kept, 1)]
    if left := rows[len(kept):]:
        lines.append(f"没排进来的第一个：{left[0][0]}（{left[0][1]}）")
    return "\n".join(lines)


_UNKNOWN = re.compile(r"(?<![A-Za-z])[xX](?![A-Za-z])")


def shown(expr: str, got: str) -> str:
    """算完的一行怎么写：求 x 的写「式子，x = 多少」。"""
    return f"{expr}，解出 x = {got}" if "=" in expr and _UNKNOWN.search(expr) else f"{expr} = {date_math.described(got)}"


def calc_all(items: list[dict], given: dict[str, str] | None = None) -> str:
    """一次算好几个式子，按先后来：后面的能用前面的名字，given 是先列好的条件（名字 → 数）。哪个算不了只说那一个，别的照算。"""
    known: dict[str, str] = dict(given or {})
    out = []
    for i, item in enumerate(items, 1):
        name, expr = str(item.get("name") or f"第{i}个").strip(), str(item.get("expr") or "")
        filled = expr
        if known:  # 长的名字先认：「基础」不能把「基础养老金」切开；一遍换完，换进去的数不再动
            names = "|".join(re.escape(n) for n in sorted(known, key=len, reverse=True))
            filled = re.sub(names, lambda m: f"({known[m[0]]})", expr)
        try:
            got = calc(filled)
            out.append(f"{name}：{shown(expr, got)}")
            if not re.fullmatch(r"[\d.\s]*", name):  # 名字就是个数的不拿去换
                known[name] = got
        except (ValueError, KeyError, SyntaxError, ArithmeticError, TypeError) as e:
            out.append(f"{name}：{expr} 算不了（{e}）")
    return "\n".join(out)


def _solved(plain: str, ev: Callable[[ast.AST, float], float]) -> str:
    """「3050*(1-(1+x)^-36)/x = 100000」：x 是多少。"""
    sides = plain.split("=")
    if len(sides) != 2:
        raise ValueError("求 x 的式子要有一个等号")
    left, right = (ast.parse(side.strip(), mode="eval") for side in sides)
    for tree in (left, right):  # 写错的式子当场说，不当成没有解
        try:
            ev(tree, 1.0)
        except ArithmeticError:
            pass
    roots = solve.positive_roots(lambda x: ev(left, x) - ev(right, x))
    if not roots:
        raise ValueError("没有大于 0 的解")
    return " 或 ".join(f"{r:.6g}" for r in roots)


def calc(expr: str = "", numbers=None, op: str = "sum") -> str:
    """只认数字和 + - * / ( )、次方（^ 或 **）、百分号，不执行别的东西；带一个 x 和等号的求 x。"""
    if numbers is not None:
        values = [float(str(n).replace(",", "")) for n in numbers]
        if not values:
            raise ValueError("没有数字")
        got = {"sum": sum, "min": min, "max": max}[op](values)
    else:
        plain = date_math.literals(expr)
        plain = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", plain.replace("，", ","))  # 千分位的逗号
        plain = re.sub(r"(\d+(?:\.\d+)?)\s*[%％]", r"(\1/100)", plain)
        for shown, code in (("×", "*"), ("÷", "/"), ("−", "-"), ("（", "("), ("）", ")"), ("^", "**")):
            plain = plain.replace(shown, code)

        def ev(node, x=None):
            if isinstance(node, ast.Expression):
                return ev(node.body, x)
            if x is not None and isinstance(node, ast.Name) and node.id in "xX":
                return x
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return node.value
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return date_math.value(node.value)
            if isinstance(node, ast.BinOp):
                left, right = ev(node.left, x), ev(node.right, x)
                if isinstance(left, (datetime.date, str)) or isinstance(right, (datetime.date, str)):
                    return date_math.combine(node.op, left, right)
                if isinstance(node.op, ast.Pow):
                    return _power(left, right)
                if type(node.op) in _OPS:
                    return _OPS[type(node.op)](left, right)
            if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
                return _OPS[type(node.op)](ev(node.operand, x))
            raise ValueError("只能算数字和 + - * / ( ) ^")

        if _UNKNOWN.search(plain):
            return _solved(plain, ev)
        got = ev(ast.parse(plain.strip(), mode="eval"))
        if isinstance(got, datetime.date):
            return got.isoformat()
        if isinstance(got, str):
            raise ValueError("几个月、几年要加在日期上")
    return str(int(got)) if float(got).is_integer() else f"{got:.6g}" if abs(got) < 1e5 else f"{got:.2f}"
