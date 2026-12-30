"""证据表（evidence table）：读完网页，把要用的记成一条条「谁 · 说了什么 · 哪年 · 哪里 · 哪个来源」，写回答时照着写。

由模型在读完的下一步顺手记（决定里的 facts 字段），不多问一次；程序核对名字和数字真在那一页原文里才收。
交差前照表对：回答把一个数安到甲头上，而表里那条讲的是乙，就算对不上。
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from cyber_worker.engine.cite import MARK, Source, Sources
from cyber_worker.engine.fuzzy import syllables

FACTS_MAX = 12   # 一步最多记几条
WHAT_MAX = 80    # 一条最多几个字
ASK = "下一步带上 facts：要用的数、排名、规定各记一条（谁、说了什么、哪年、哪里、出处编号），名字和数照原文；没有要用的就不写"

_FIGURE = re.compile(r"\d+(?:[.,]\d+)*")
_YEAR = re.compile(r"(?:19|20)\d\d")
_BRAG = re.compile(r"第[一二三]|前[一二三四五十]|最|领先|知名|首选|口碑|明星|顶级|一流|唯一|满意")
# 适用范围，不是哪一家：「全国」「浙江省」「灵活就业人员」的数，用在说某个人、某件东西的句子里不算安错
_SCOPE = re.compile(r"全国|国家|行业|市场|各地|(?:省|市|区|县)$|人员$|人群$|用户$|消费者$|平均")
_SPACE = re.compile(r"[\s，,]+")


@dataclass(frozen=True)
class Fact:
    who: str
    what: str
    n: int  # 出处编号
    year: str = ""
    where: str = ""


def _flat(text: str) -> str:
    return _SPACE.sub("", text)


def _name(text: str) -> str:
    return re.sub(r"[（(].*?[)）]", "", text).strip()


def same(a: str, b: str) -> bool:
    """是不是同一家：简称的每个字按顺序都在全名里（浙大一院、浙江大学医学院附属第一医院）。"""
    short, full = sorted((_name(a), _name(b)), key=len)
    rest = iter(full)
    return bool(short) and all(ch in rest for ch in short)


def read_facts(raw: object, sources: Sources) -> tuple[list[Fact], list[str]]:
    """模型记的几条：（收下的，没收的和原因）。"""
    kept, refused = [], []
    for x in (raw if isinstance(raw, list) else [])[:FACTS_MAX]:
        if not isinstance(x, dict):
            continue
        who, what = str(x.get("who") or "").strip(), str(x.get("what") or "").strip()[:WHAT_MAX]
        n = x.get("from")
        source = sources.get(n) if isinstance(n, int) else None
        if not what or source is None:
            continue
        text = _flat(source.text + source.title)
        if who and _flat(_name(who)) not in text:
            refused.append(f"[{n}] 里没有「{who}」这个名字")
        elif lost := [f for f in _FIGURE.findall(what) if _flat(f) not in text]:
            refused.append(f"[{n}] 里没有 {'、'.join(lost)}")
        else:
            kept.append(Fact(who, what, source.n, str(x.get("year") or "")[:10], str(x.get("where") or "")[:12]))
    return kept, refused


def own_site(who: str, source: Source) -> bool:
    """是不是它自己的网站：域名里有它名字的拼音（连着三个字以上）。"""
    sounds = syllables(_name(who))
    host = source.site.lower()
    return any("".join(sounds[i:i + 3]) in host for i in range(len(sounds) - 2))


def noted(kept: Sequence[Fact], refused: Sequence[str], sources: Sources) -> str:
    """记完告诉模型的话；都收下、也没有自己夸自己的就是空的。"""
    lines = [f"没收：{r}，照原文重记或者不用" for r in dict.fromkeys(refused)]
    for f in kept:
        source = sources.get(f.n)
        if source and _BRAG.search(f.what) and own_site(f.who, source):
            lines.append(f"[{f.n}] 是「{f.who}」自己的网站，「{f.what[:20]}」是它夸自己：写成「它自己说」，不当口碑、排名")
    return "；".join(dict.fromkeys(lines))


def subject(text: str, facts: Sequence[Fact]) -> str:
    """用户问的是表里的哪一个：他的话里只提到一个名字才算，几个放一起比的不猜。"""
    names = {_name(f.who) for f in facts if f.who and _flat(_name(f.who)) in _flat(text)}
    longest = {n for n in names if not any(n != other and n in other for other in names)}
    return longest.pop() if len(longest) == 1 else ""


def misplaced(text: str, topic: str, nums: Iterable[int], facts: Sequence[Fact], about: str = "") -> str:
    """这句把别家的数安到了别处：返回表里那个数讲的是谁，没有是空的。topic：这句在哪个名字的小标题下面；
    about：整份回答讲的是谁（句子、小标题都没点名时，说的就是它）。"""
    cited, bare = set(nums), MARK.sub("", text)
    names = list(dict.fromkeys(f.who for f in facts if f.who))
    inside = [w for w in names if _name(w) in bare]
    mine = inside or [w for w in names if topic and same(w, topic)] or ([about] if about else [topic] if topic else [])
    if not mine or not names:
        return ""
    for figure in dict.fromkeys(_FIGURE.findall(bare)):
        if len(figure) < 2 or _YEAR.fullmatch(figure):
            continue
        share = f"{figure}%"  # 没标出处的只认百分比：别的数碰巧一样的太多
        owners = [f.who for f in facts if f.who and not _SCOPE.search(_name(f.who)) and (
            (f.n in cited and figure in _FIGURE.findall(f.what)) or (not cited and share in bare and share in f.what))]
        if owners and not any(same(o, m) for o in owners for m in mine):
            return owners[0]
    return ""
