"""在浏览器里打开、读到的网页也是来源（browsed-page attribution）：查过网的回答里，没标出处、但字和数都在打开过的网页上的句子，
由程序编上号。模型手里没有这几页的编号，以前只能为「没标出处」一遍遍重写。对不上的不标，照旧退回。"""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from cyber_worker.engine.attribution import sentences
from cyber_worker.engine.cite import NOT_FOUND, Sources
from cyber_worker.engine.passages import units

_OPENED = re.compile(r"^打开 (https?://[^\s（），]+)")
_NUM = re.compile(r"\d+(?:\.\d+)*")
_TAIL = re.compile(r"[\s。；;！!？?|]*$")
SAME = 0.6       # 没有数的句子：这么多字词在网页上才算从那里来的
TEXT_MAX = 20000


@dataclass(frozen=True)
class Page:
    url: str
    text: str  # 在这一页上由工具交回的内容（查找、读全部……）


def pages(done: Iterable[str], opening: str) -> list[Page]:
    """这件事里打开过的网页，按先后；opening：工具结果里数据开始的标记，只有它后面的才是网页上的字（前面是要找的词）。"""
    out: list[tuple[str, list[str]]] = []
    for line in done:
        if m := _OPENED.match(line):
            out.append((m[1], []))
        elif line.startswith("打开 "):  # 换到别的程序了：后面读到的不是网页上的
            out.append(("", []))
        elif out and opening in line:
            out[-1][1].append(line.partition(opening)[2])
    return [Page(url, "\n".join(texts)) for url, texts in out if url]


def _figures(text: str) -> set[str]:
    """一段话里的数；「08」和「8」算一个。"""
    return {".".join(p.lstrip("0") or "0" for p in n.split(".")) for n in _NUM.findall(text)}


def mark(answer: str, opened: Sequence[Page], shown: str, sources: Sources) -> str:
    """给没标出处的句子编上打开过的网页的号。shown：这件事里画面上看过的字。"""
    if not opened or not sources.items:
        return answer
    read = [(_figures(p.text), set(units(p.text))) for p in opened]
    seen, words = _figures(shown), set(units(shown))
    out, used = "", 0
    for c, heading in sentences(answer):
        if heading or c.nums or NOT_FOUND.search(c.text):
            continue
        figures, said = _figures(c.text), set(units(c.text))
        # 几页都有时看更独特的数：版本号「3.14.10」比日期里的「10」认得准
        best = max(range(len(opened)), key=lambda i: (sum(len(f) ** 2 for f in figures & read[i][0]), len(said & read[i][1]), i))
        on_page, on_words = read[best][0] | seen, read[best][1] | words
        if not (figures <= on_page if figures else len(said) > 2 and len(said & on_words) >= SAME * len(said)):
            continue
        page = opened[best]
        host = re.sub(r"^www\.", "", urllib.parse.urlparse(page.url).hostname or page.url)
        n = sources.add(host, page.url, f"{page.text}\n{shown}"[:TEXT_MAX])
        at = c.start + len(_TAIL.sub("", answer[c.start:c.end]))
        out += f"{answer[used:at]}[{n}]"
        used = at
    return out + answer[used:]
