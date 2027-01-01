"""字幕时间轴平移（subtitle retiming）：从哪儿到哪儿挪几秒，每条的开始和结束一起挪，字不动。认 srt、vtt、ass、lrc。"""
from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from cyber_worker.automation import doc_replace

KINDS = (".srt", ".vtt", ".ass", ".lrc")
_CLOCK = r"(?:\d+:)?\d{1,2}:\d{2}(?:[.,:]\d{1,3})?"
_CUE = {".ass": re.compile(rf"^(Dialogue:[^,]*,\s*)({_CLOCK})(\s*,\s*)({_CLOCK})", re.M),
        ".lrc": re.compile(rf"(\[)({_CLOCK})(?=\])")}
_ARROW = re.compile(rf"^(\s*)({_CLOCK})(\s*-->\s*)({_CLOCK})", re.M)
Move = tuple[float, float, float]  # 从第几秒、到第几秒、挪几秒（正的往后，负的往前）


def seconds(clock: str) -> float:
    """「0:10:00,500」「10:00.5」是第几秒。"""
    if not re.fullmatch(_CLOCK, clock.strip()):
        raise ValueError(f"时间写成 时:分:秒，比如 0:10:00，不认识「{clock}」")
    m = re.match(r"((?:\d+:)?\d{1,2}:\d{2})(?:[.,:](\d+))?$", clock.strip())
    assert m is not None
    whole = 0
    for part in m[1].split(":"):
        whole = whole * 60 + int(part)
    return whole + (int(m[2]) / 10 ** len(m[2]) if m[2] else 0)


def _like(clock: str, at: float) -> str:
    """换成新的时间，写法和原来的一样（几位小时、几位小数、用逗号还是点）。"""
    m = re.match(r"(?:(\d+):)?(\d{1,2}):\d{2}(?:([.,:])(\d+))?$", clock)
    assert m is not None
    digits = len(m[4] or "")
    ticks = round(max(0.0, at) * 10 ** digits)
    whole, part = divmod(ticks, 10 ** digits)
    minutes, sec = divmod(whole, 60)
    hours, left = divmod(minutes, 60)
    if m[1] is None and hours:  # 原来没写小时，挪过了一小时
        head = f"{minutes}" if minutes < 100 else f"{hours}:{left:02d}"
    else:
        head = f"{hours:0{len(m[1])}d}:{left:02d}" if m[1] is not None else f"{left:0{len(m[2])}d}"
    return f"{head}:{sec:02d}" + (f"{m[3]}{part:0{digits}d}" if digits else "")


def moves_of(raw: Sequence[dict]) -> list[Move]:
    out = []
    for x in raw:
        start, end = str(x.get("from") or "").strip(), str(x.get("to") or "").strip()
        out.append((seconds(start) if start else 0.0, seconds(end) if end else float("inf"), float(x["by"])))
    return out


def shifted(text: str, kind: str, moves: Sequence[Move]) -> tuple[str, list[tuple[str, str]]]:
    """（新的字幕，每条挪了的开始时间「原来 → 现在」）。按原来的开始时间看它在哪一段里。"""
    changed: list[tuple[str, str]] = []

    def move(m: re.Match) -> str:
        at = seconds(m[2])
        by = next((by for start, end, by in moves if start <= at < end), 0.0)
        if not by:
            return m[0]
        changed.append((m[2], _like(m[2], at + by)))
        rest = f"{m[3]}{_like(m[4], seconds(m[4]) + by)}" if m.re.groups > 2 else ""
        return f"{m[1]}{changed[-1][1]}{rest}"

    return _CUE.get(kind, _ARROW).sub(move, text), changed


def save(source: Path, target: Path, raw: Sequence[dict]) -> str:
    """挪好另存成 target，说清楚挪了几条、头尾两条变成什么。一条都没挪的抛 ValueError。"""
    text, encoding = doc_replace.text_of(source)
    kind = source.suffix.lower()
    new, changed = shifted(text, kind, moves_of(raw))
    if not changed:
        raise ValueError("这一段里没有字幕，一条都没挪：看看 from、to 写得对不对")
    with target.open("x", encoding=encoding, newline="") as f:
        f.write(new)
    total = len(_CUE.get(kind, _ARROW).findall(text))
    ends = "；".join(f"{a} → {b}" for a, b in dict.fromkeys((changed[0], changed[-1])))
    return f"一共 {total} 条，挪了 {len(changed)} 条、开始和结束一起挪，别的没动（头尾两条的开始时间：{ends}）"
