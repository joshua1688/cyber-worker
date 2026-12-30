"""命令行程序画出来的选择菜单：有哪几项、现在停在哪项、它在问什么。

只认通用的样子：一列对齐的选项，其中一行前面有个箭头。不认是哪个程序。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

NEAR = 30       # 菜单只会在最后这么多行里
ASK_LINES = 14  # 菜单上面最多带几行：它在问什么、要执行什么
_EDGE = re.compile(r"^[ \t]*[│┃|]|[│┃|][ \t]*$")
_MARK = re.compile(r"^(\s*)([›❯▶▸➤→>])(\s+)(\S.*)$")
_NUMBERED = re.compile(r"^(\d{1,2})[.)]\s+(\S.*)$")
_RULE = re.compile(r"^[\s─━═╌╭╮╰╯┌┐└┘—-]*$")
_NO = re.compile(r"^(?:(?:no|not|don'?t|deny|reject|cancel|skip|exit|quit|abort|keep)\b"
                 r"|否|不|取消|拒绝|跳过|退出|算了|保留)", re.I)


@dataclass(frozen=True)
class Menu:
    options: tuple[str, ...]
    at: int               # 箭头停在第几项（从 0 数）
    ask: tuple[str, ...]  # 菜单上面那几行：它在问什么
    numbers: tuple[str, ...] = ()

    def find(self, said: str) -> int | None:
        """说的是哪一项：序号，或那一项的字。对不上、对上好几项都返回 None。"""
        said = said.strip().rstrip(".)").casefold()
        if not said:
            return None
        if said.isdigit():
            names = self.numbers or tuple(str(i + 1) for i in range(len(self.options)))
            return names.index(said) if said in names else None
        same = [i for i, o in enumerate(self.options) if o.casefold() == said]
        hits = same or [i for i, o in enumerate(self.options) if len(said) > 1 and o.casefold().startswith(said)]
        return hits[0] if len(hits) == 1 else None

    def declines(self, i: int) -> bool:
        """第 i 项是不同意、跳过。"""
        return bool(_NO.match(self.options[i]))


def _plain(line: str) -> str:
    return _EDGE.sub(lambda m: " " * len(m.group()), line).rstrip()


def menu(text: str) -> Menu | None:
    """画面最底下的菜单；没有返回 None。"""
    lines = [_plain(x) for x in text.rstrip().split("\n")][-NEAR - ASK_LINES:]
    marked = next((i for i in range(len(lines) - 1, max(-1, len(lines) - NEAR), -1) if _MARK.match(lines[i])), None)
    if marked is None:
        return None
    m = _MARK.match(lines[marked])
    assert m is not None
    col = len(m[1]) + 1 + len(m[3])

    def option(i: int) -> str:
        """第 i 行和箭头那行对齐时，返回那一项的字。"""
        line = m[1] + " " + m[3] + m[4] if i == marked else lines[i]
        return line[col:] if len(line) > col and not line[:col].strip() and line[col] != " " else ""
    numbered = bool(_NUMBERED.match(m[4]))
    rows = [marked]
    for way in (-1, 1):
        i, gap = marked + way, 0
        while 0 <= i < len(lines) and gap < 5:
            got = option(i)
            if got and (not numbered or _NUMBERED.match(got)):
                rows.append(i)
                gap = 0
            elif numbered and not _RULE.match(lines[i].strip() or "x"):
                gap += 1  # 选项下面的说明
            else:
                if not numbered or lines[i].strip():
                    break
                gap += 1
            i += way
    rows.sort()
    if len(rows) < 2:
        return None
    names, numbers = [], []
    for i in rows:
        got = option(i)
        n = _NUMBERED.match(got)
        names.append((n[2] if n else got).strip())
        numbers.append(n[1] if n else "")
    if numbered and [int(n) for n in numbers] != list(range(int(numbers[0]), int(numbers[0]) + len(numbers))):
        return None  # 序号不连着：是正文里的列表
    ask: list[str] = []
    for line in reversed(lines[:rows[0]]):
        if len(ask) >= ASK_LINES or (ask and line.strip() and _RULE.match(line)):
            break
        if line.strip() and not _RULE.match(line):
            ask.append(line.strip())
    return Menu(tuple(names), rows.index(marked), tuple(reversed(ask)), tuple(numbers) if numbered else ())
