"""照一份文件换掉里面的几处字，另存一份：排版、表格、图片都不动。

Word、Excel、PPT 都是装着 XML 的压缩包：直接改里面的字，别的原样搬过去。用整本读进来再存的办法，图表、批注会丢。
"""
from __future__ import annotations

import re
import zipfile
from collections.abc import Sequence
from pathlib import Path

OFFICE = {".docx": re.compile(r"word/(?:document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml"),
          ".xlsx": re.compile(r"xl/(?:sharedStrings|worksheets/sheet\d+|comments\d*|drawings/drawing\d+)\.xml"),
          ".pptx": re.compile(r"ppt/(?:slides/slide\d+|notesSlides/notesSlide\d+|diagrams/data\d+)\.xml")}
ENCODINGS = ("utf-8-sig", "utf-8", "gb18030")
_BLOCKS = {"p", "si", "is"}  # 一段（Word、PPT）、一个格子的字（Excel）
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

Pair = tuple[str, str]


def _name(node) -> str:
    return node.tag.rsplit("}", 1)[-1] if isinstance(node.tag, str) else ""


def _swap(texts: list[str], old: str, new: str) -> int:
    """一段字分成好几截（字体不同就分开存）：跨截的也找得到，新字放在第一截里，跟着它的格式。"""
    n, at = 0, 0
    while (at := "".join(texts).find(old, at)) >= 0:
        left, start = len(old), at
        for i, t in enumerate(texts):
            if start >= len(t):
                start -= len(t)
                continue
            cut = min(left, len(t) - start)
            texts[i] = t[:start] + (new if left == len(old) else "") + t[start + cut:]
            left, start = left - cut, 0
            if not left:
                break
        n, at = n + 1, at + len(new)
    return n


def _in_xml(data: bytes, pairs: Sequence[Pair], counts: list[int]) -> bytes:
    from lxml import etree
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    hit = 0
    for block in root.iter():
        if _name(block) not in _BLOCKS:
            if _name(block) == "c" and block.get("t") in (None, "n"):  # Excel 里直接存的数
                hit += _number_cell(block, pairs, counts)
            continue
        nodes = [t for t in block.iter() if _name(t) == "t"
                 and next(a for a in t.iterancestors() if _name(a) in _BLOCKS) is block]
        texts = [t.text or "" for t in nodes]
        for k, (old, new) in enumerate(pairs):
            n = _swap(texts, old, new)
            counts[k] += n
            hit += n
        for node, text in zip(nodes, texts, strict=True):
            if node.text != text:
                node.text = text
                node.set(_SPACE, "preserve")
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True) if hit else data


def _number_cell(cell, pairs: Sequence[Pair], counts: list[int]) -> int:
    value = next((v for v in cell if _name(v) == "v"), None)
    if value is None or any(_name(x) == "f" for x in cell):  # 公式算出来的不动
        return 0
    for k, (old, new) in enumerate(pairs):
        if value.text == old and re.fullmatch(r"-?\d+(?:\.\d+)?", new):
            value.text = new
            counts[k] += 1
            return 1
    return 0


def text_of(path: Path) -> tuple[str, str]:
    data = path.read_bytes()
    for code in ENCODINGS:
        if code == "utf-8-sig" and not data.startswith(b"\xef\xbb\xbf"):
            continue
        try:
            return data.decode(code), code
        except UnicodeDecodeError:
            continue
    raise ValueError(f"「{path.name}」不是文字文件，换不了里面的字")


def _changed(old: str, new: str) -> str:
    """这一对里真正换掉的那几个字：「负责人：小周」换成「负责人：小吴」是「小周」。"""
    a, b = list(re.finditer(r"\w+", old)), [m[0] for m in re.finditer(r"\w+", new)]
    start = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x[0] != y), min(len(a), len(b)))
    end = next((i for i, (x, y) in enumerate(zip(a[start:][::-1], b[start:][::-1], strict=False)) if x[0] != y), 0)
    left = a[start:len(a) - end]
    return old[left[0].start():left[-1].end()] if left else ""


def leftovers(lines: Sequence[str], pairs: Sequence[Pair]) -> list[tuple[str, list[str]]]:
    """换完以后别处还写着旧说法的：[(旧说法, 那几行)]。只剩数字的不算，多半是别的数。"""
    out = []
    for old, new in pairs:
        said = _changed(old, new)
        if said != old and len(said) >= 2 and re.search(r"[^\W\d_]", said) and said not in new and (
                rows := [x.strip() for x in lines if said in x]):
            out.append((said, rows))
    return out


def replace(source: Path, target: Path, pairs: Sequence[Pair]) -> list[int]:
    """照 source 换字存成 target（不能已经有）。返回每一对换了几处；一处都没换到就不存。"""
    counts = [0] * len(pairs)
    kind = source.suffix.lower()
    if kind not in OFFICE:
        text, code = text_of(source)
        for k, (old, new) in enumerate(pairs):
            counts[k] = text.count(old)
            text = text.replace(old, new)
        if any(counts):
            with target.open("x", encoding=code, newline="") as f:
                f.write(text)
        return counts
    try:
        with zipfile.ZipFile(source) as box:
            parts = [(i, _in_xml(box.read(i), pairs, counts) if OFFICE[kind].fullmatch(i.filename) else box.read(i))
                     for i in box.infolist()]
    except zipfile.BadZipFile as e:
        raise ValueError(f"「{source.name}」打不开：加了密码，或者文件坏了") from e
    if any(counts):
        with zipfile.ZipFile(target, "x") as out:
            for info, data in parts:
                out.writestr(info, data)
    return counts
