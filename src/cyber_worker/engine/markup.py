"""Markdown（CommonMark / GFM 子集）→ 文档树（AST），给各聊天软件的渲染器（renderer）共用：
解析只写一次，每个渠道只管把树画成自己认的格式（Telegram HTML、飞书卡片 Markdown、钉钉 Markdown……）。

块：标题、段落、列表（有序 / 无序，最多三层）、引用（含 GFM 提示框 > [!WARNING]）、代码块、表格、分割线。
行内：**加粗**、*斜体*、~~删除线~~、`代码`、[字](网址)。不认 HTML。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

DEPTH = 3  # 列表最多几层

ALERTS = {"NOTE": ("ℹ️", "说明"), "TIP": ("💡", "小贴士"), "IMPORTANT": ("❗", "重要"),
          "WARNING": ("⚠️", "注意"), "CAUTION": ("⛔", "小心")}


_CODE = re.compile(r"(?s)```.*?(?:```|$)|`[^`\n]*`")
_STARS = re.compile(r"(?<!\*)\*\*(?!\*)")


def close_bold(text: str) -> str:
    """一行里落单的 ** 去掉：改句子、截引文时常丢了另一半，页面上会露出星号。代码里的不动。"""
    code = [m.span() for m in _CODE.finditer(text)]
    lone, start = [], 0
    for line in text.split("\n"):
        marks = [m.start() + start for m in _STARS.finditer(line)
                 if not any(a <= m.start() + start < b for a, b in code)]
        if len(marks) % 2:
            lone.append(marks[-1])
        start += len(line) + 1
    for at in reversed(lone):
        text = text[:at] + text[at + 2:]
    return text


@dataclass
class Heading:
    level: int
    text: str


@dataclass
class Para:
    text: str


@dataclass
class Item:
    text: str
    children: list = field(default_factory=list)  # 下一层的 ListBlock
    quote: str = ""  # 条目下面缩进的「> 原话」：这一条引用的话


@dataclass
class ListBlock:
    ordered: bool
    start: int
    items: list[Item]


@dataclass
class Quote:
    children: list
    alert: str = ""  # NOTE / TIP / IMPORTANT / WARNING / CAUTION


@dataclass
class Code:
    lang: str
    text: str


@dataclass
class Table:
    head: list[str]
    rows: list[list[str]]


@dataclass
class Rule:
    pass


_FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*([\w+#.-]*)")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_ITEM = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_RULE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_ALERT = re.compile(r"^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION|说明|提示|小贴士|重要|注意|警告|小心)\]\s*(.*)$", re.I)
# 「**注意**：……」「风险提示：……」开头的一段也是提示框（和页面 markdown.js 的 LABELED 一样）
_LABELED = re.compile(r"^\*{0,2}(注意|风险提示|风险|提醒|小心|警告|小贴士|提示)\*{0,2}\s*[:：]\s*(.+)$")
_TONE = {"说明": "NOTE", "提示": "TIP", "小贴士": "TIP", "重要": "IMPORTANT", "注意": "WARNING", "警告": "WARNING",
         "风险提示": "WARNING", "风险": "WARNING", "提醒": "WARNING", "小心": "CAUTION"}
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", line)]


def parse(text: str) -> list:
    """Markdown → 块的列表。"""
    return _blocks(text.replace("\r\n", "\n").split("\n"))


def _blocks(lines: list[str]) -> list:
    out: list = []
    para: list[str] = []
    i = 0

    def flush() -> None:
        if para:
            out.append(Para("\n".join(x.strip() for x in para)))
            para.clear()

    while i < len(lines):
        line = lines[i]
        if not line.strip():
            flush()
            i += 1
            continue
        m = _FENCE.match(line)
        if m:
            flush()
            mark, body = m.group(1), []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(mark):
                body.append(lines[i])
                i += 1
            out.append(Code(m.group(2), "\n".join(body)))
            i += 1
            continue
        m = _HEADING.match(line)
        if m:
            flush()
            out.append(Heading(len(m.group(1)), m.group(2)))
            i += 1
            continue
        if _RULE.match(line) and not para:
            out.append(Rule())
            i += 1
            continue
        if _QUOTE.match(line):
            flush()
            body = []
            while i < len(lines) and (m := _QUOTE.match(lines[i])):
                body.append(m.group(1))
                i += 1
            alert = ""
            if body and (a := _ALERT.match(body[0].strip())):
                alert = _TONE.get(a.group(1), a.group(1).upper())
                body = ([a.group(2)] if a.group(2) else []) + body[1:]
            out.append(Quote(_blocks(body), alert))
            continue
        if "|" in line and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            flush()
            head = _cells(line)
            i += 2
            rows = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i]))
                i += 1
            out.append(Table(head, rows))
            continue
        if not para and (m := _LABELED.match(line.strip())):
            out.append(Quote([Para(m.group(2))], _TONE[m.group(1)]))
            i += 1
            continue
        if _ITEM.match(line):
            flush()
            block, i = _list(lines, i, 1)
            out.append(block)
            continue
        para.append(line)
        i += 1
    flush()
    return out


def _indent(s: str) -> int:
    return len(s.expandtabs(4)) - len(s.expandtabs(4).lstrip(" "))


def _list(lines: list[str], i: int, depth: int) -> tuple[ListBlock, int]:
    first = _ITEM.match(lines[i])
    assert first is not None
    base = _indent(first.group(1))
    ordered = first.group(2)[0].isdigit()
    start = int(first.group(2)[:-1]) if ordered else 1
    items: list[Item] = []
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            # 空行后面接着同一层的条目：列表没断
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            nxt = _ITEM.match(lines[j]) if j < len(lines) else None
            if nxt and _indent(nxt.group(1)) >= base:
                i = j
                continue
            break
        m = _ITEM.match(line)
        if m and _indent(m.group(1)) <= base + 1:
            if _indent(m.group(1)) < base or m.group(2)[0].isdigit() != ordered:
                break
            items.append(Item(m.group(3).strip()))
            i += 1
            continue
        if m and items and _indent(m.group(1)) >= base + 2:
            if depth < DEPTH:
                sub, i = _list(lines, i, depth + 1)
                items[-1].children.append(sub)
            else:  # 太深：并进上一条
                items[-1].text += " " + m.group(3).strip()
                i += 1
            continue
        if items and _indent(line) > base and line.strip().startswith(">"):  # 条目下面缩进的引用：归这一条
            said = line.strip()[1:].strip()
            items[-1].quote = f"{items[-1].quote}\n{said}".strip()
            i += 1
            continue
        if items and (_indent(line) > base or not (_HEADING.match(line) or _QUOTE.match(line) or _FENCE.match(line))):
            items[-1].text = f"{items[-1].text}\n{line.strip()}".strip()  # 续行：照原来另起一行（和页面 markdown.js 一样）
            i += 1
            continue
        break
    return ListBlock(ordered, start, items), i


# ---------- 行内 ----------
_INLINE = re.compile(
    r"(?P<code>`+)(?P<code_text>.+?)(?P=code)"
    r"|\[(?P<link_text>[^\]\n]+)\]\((?P<url>[^)\s]+)\)"
    r"|\*\*(?P<bold>.+?)\*\*|__(?P<bold2>.+?)__"
    r"|~~(?P<strike>.+?)~~"
    r"|(?<![\w*])\*(?P<em>[^*\s](?:[^*\n]*[^*\s])?)\*(?!\*)"
    r"|(?<![\w_])_(?P<em2>[^_\s](?:[^_\n]*[^_\s])?)_(?![\w_])")


def inline(text: str) -> list[tuple[str, str, str]]:
    """一行字 → [(种类, 字, 网址)]；种类 text / bold / em / strike / code / link。不嵌套：加粗里的标记当字。"""
    out: list[tuple[str, str, str]] = []
    pos = 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            out.append(("text", text[pos:m.start()], ""))
        if m.group("code") is not None:
            out.append(("code", m.group("code_text"), ""))
        elif m.group("url") is not None:
            out.append(("link", m.group("link_text"), m.group("url")))
        elif m.group("bold") is not None or m.group("bold2") is not None:
            out.append(("bold", m.group("bold") or m.group("bold2"), ""))
        elif m.group("strike") is not None:
            out.append(("strike", m.group("strike"), ""))
        else:
            out.append(("em", m.group("em") or m.group("em2"), ""))
        pos = m.end()
    if pos < len(text):
        out.append(("text", text[pos:], ""))
    return out


def unmark(text: str) -> str:
    """去掉行内标记，只留字（链接写成「字（网址）」，字就是网址时只写一次）。"""
    parts = []
    for kind, t, url in inline(text):
        parts.append(f"{t}（{url}）" if kind == "link" and url != t else t)
    return "".join(parts)


def width(text: str) -> int:
    """等宽字体里占几格：中日韩全角字两格。"""
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def aligned(head: list[str], rows: list[list[str]]) -> str:
    """表格排成等宽文字（放进代码块）。"""
    table = [[unmark(c) for c in head]] + [[unmark(c) for c in r] for r in rows]
    n = max(len(r) for r in table)
    table = [r + [""] * (n - len(r)) for r in table]
    ws = [max(width(r[k]) for r in table) for k in range(n)]
    lines = ["  ".join(c + " " * (ws[k] - width(c)) for k, c in enumerate(r)).rstrip() for r in table]
    lines.insert(1, "  ".join("-" * w for w in ws))
    return "\n".join(lines)


def table_width(head: list[str], rows: list[list[str]]) -> int:
    table = [head, *rows]
    n = max(len(r) for r in table)
    return sum(max(width(unmark(r[k])) if k < len(r) else 0 for r in table) for k in range(n)) + 2 * (n - 1)


def has_wide(head: list[str], rows: list[list[str]]) -> bool:
    """表里有中日韩全角字：手机上等宽字体里全角字常常不正好两格宽，排不齐，改一行一条。"""
    return any(width(c) != len(c) for r in [head, *rows] for c in r)


_IMAGE_LINE = re.compile(r"^\s*!\[[^\]]*\]\((?:<(?P<angle>[^>\n]+)>|(?P<src>[^)\s]+))\)\s*$")  # 路径带空格用 <…>


def split_images(text: str) -> list[str | list[str]]:
    """正文按图拆开（图单独占一行的 ![](路径)）：[文字, [图, 图], 文字, ……]，按原来的先后。
    聊天软件里图和字是分开发的，这样图出现在它在卡片上的位置（网格图在分镜清单前面），不是全堆在最后。"""
    out: list[str | list[str]] = []
    lines: list[str] = []
    fence = False
    for line in text.split("\n"):
        if _FENCE.match(line):
            fence = not fence
        m = None if fence else _IMAGE_LINE.match(line)
        if m is None:
            lines.append(line)
            continue
        if "\n".join(lines).strip():
            out.append("\n".join(lines).strip("\n"))
        lines = []
        if out and isinstance(out[-1], list):
            out[-1].append(m.group("angle") or m.group("src"))
        else:
            out.append([m.group("angle") or m.group("src")])
    if "\n".join(lines).strip():
        out.append("\n".join(lines).strip("\n"))
    return out


def without_images(text: str) -> str:
    """去掉单独占一行的图（只认字的地方用）。"""
    return "\n\n".join(x for x in split_images(text) if isinstance(x, str))
