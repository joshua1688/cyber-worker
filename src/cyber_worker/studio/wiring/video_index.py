"""闲聊那一路认视频：名字全给、简介按需给（retrieval instead of stuffing）。

全部简介塞进系统提示词有七千字、每下一个视频还会变长，「刚才在聊的」一换整段就要重读。
所以固定部分只放名字，按分析的先后往后加（前缀不变，模型服务的缓存接得上）；简介只给和这句话对得上的几个，跟着这句话走。
"""
from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from cyber_worker.automation.media import library

NAMES_MAX = 200    # 最多给多少个名字（最近分析的）
RELATED = 5        # 简介最多给几个
ABOUT = 80         # 一条简介多少字
COMMON = 0.3       # 三成以上的视频里都有的词认不出是哪一个
AUTO = "（名字是下载时自动起的，不是真标题）"
_LATIN = re.compile(r"[A-Za-z0-9]{3,}")
_CJK = re.compile(r"[\u4e00-\u9fff]+")
# 虚词、代词、问词用的字：带着它们的两个字（「怎么」「在干」「你说」）哪个视频里都可能碰巧有，不拿来认
_FUNCTION = set("的了吗呢吧啊呀嘛么什怎哪谁几多少是在有和跟把被给让就都也还又很太不没这那个我你他她它们说要会能可以今昨明好")


@lru_cache(maxsize=512)
def _overall(folder: str, stamp: float) -> str:
    return library.about(Path(folder), 2000)


def _folders(root: Path) -> list[Path]:
    """分析过的视频，先分析的在前。"""
    found = sorted(library.briefs(root), key=lambda f: (f.stat().st_mtime, f.parent.name))
    return [b.parent for b in found][-NAMES_MAX:]


def _summary(folder: Path) -> str:
    try:
        return _overall(str(folder), (folder / library.SUMMARY).stat().st_mtime)
    except OSError:
        return ""


def _words(text: str) -> set[str]:
    """拿来对的词：汉字两个两个切，字母数字整段。"""
    pairs = {run[i:i + 2] for run in _CJK.findall(text) for i in range(len(run) - 1)
             if not _FUNCTION & set(run[i:i + 2])}
    return pairs | {w.lower() for w in _LATIN.findall(text)}


def names(root: Path) -> tuple[str, ...]:
    return tuple(f.name + (AUTO if library.auto_named(f.name) else "") for f in _folders(root))


def related(root: Path, text: str, recent: Path | str | None = None) -> tuple[str, ...]:
    """这句话可能说的是哪几个视频：名字加简介。刚才在聊的那个（recent）总在第一。越少见的词越算数。"""
    folders = _folders(root)
    last = Path(recent) if recent is not None else None
    said = _words(text)
    has = {f: said & _words(f"{f.name}\n{_summary(f)}") for f in folders} if said else {}
    often = Counter(w for ws in has.values() for w in ws)
    most = max(2, COMMON * len(folders))
    score = {f: sum(1 / often[w] for w in ws if often[w] <= most) for f, ws in has.items()}
    picked = [f for f in sorted(folders, key=lambda f: -score.get(f, 0.0)) if score.get(f) and f != last][:RELATED]
    if last in folders:
        picked = [last, *picked[:RELATED - 1]]

    def line(f: Path) -> str:
        about = _summary(f)
        return (f.name + ("（刚才在聊的就是这个）" if f == last else "")
                + (f"：{about[:ABOUT]}{'…' if len(about) > ABOUT else ''}" if about else ""))
    return tuple(map(line, picked))
