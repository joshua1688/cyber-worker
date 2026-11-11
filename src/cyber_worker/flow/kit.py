"""给模型调用的小工具：程序算、程序连着做，比模型一步步想快得多。结果只给模型几个字。

这里只放纯计算（不碰屏幕），连着操作的部分在 live.LiveRunner 里。
"""

from __future__ import annotations

import ast
import operator
import re
from collections import deque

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


def calc(expr: str = "", numbers=None, op: str = "sum") -> str:
    """只认数字和 + - * / ( )，不执行别的东西。"""
    if numbers is not None:
        values = [float(str(n).replace(",", "")) for n in numbers]
        if not values:
            raise ValueError("没有数字")
        got = {"sum": sum, "min": min, "max": max}[op](values)
    else:
        tree = ast.parse(expr.replace("×", "*").replace("÷", "/").replace("，", ","), mode="eval")

        def ev(node):
            if isinstance(node, ast.Expression):
                return ev(node.body)
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return node.value
            if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
                return _OPS[type(node.op)](ev(node.left), ev(node.right))
            if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
                return _OPS[type(node.op)](ev(node.operand))
            raise ValueError("只能算数字和 + - * / ( )")

        got = ev(tree)
    return str(int(got)) if float(got).is_integer() else f"{got:.6g}"
