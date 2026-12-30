"""按内容剪下一段（video_edit 的 clip / what）：把这段内容的开头和结尾找准，再交给出片。

助手自己的录像按旁边的操作记录找，别的视频往两头看画面找（engine/clip_range）；换画面的那一刻由子进程量（automation/media/frame_probe）。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from cyber_worker.automation import run_trace
from cyber_worker.automation.media.frame_probe import EVENT
from cyber_worker.automation.vision import motion_roi
from cyber_worker.automation.vision.motion_roi import Box
from cyber_worker.engine.clip_range import Edge, Extent

PROBE_CMD = ["-m", "cyber_worker.automation.media.frame_probe"]
PROBE_TIMEOUT = 180
ALL_OF_IT = 0.9  # 找出来的占整个视频这么多，而大概的位置只有一小段：不是找准了
CLIP_MIN = 0.3  # 找出来的一段比这还短就是没找对

Span = tuple[float, float | None]


class ClipRange(Protocol):
    """engine/clip_range 的三个函数，接好了模型（studio/wiring/clip_range）。"""
    def from_steps(self, what: str, steps: list[dict], near: tuple[float, float] | None,
                   summary: str) -> Extent | None: ...
    def from_frames(self, what: str, near: tuple[float, float], duration: float,
                    grab: Callable[[list[float]], list[bytes]], stop: Callable[[], bool]) -> Extent | None: ...
    def locate(self, what: str, duration: float, grab: Callable[[list[float]], list[bytes]],
               stop: Callable[[], bool]) -> list[tuple[float, float]]: ...
    def share(self, what: str, span: tuple[float, float], length: float, duration: float,
              grab: Callable[[list[float]], list[bytes]]) -> tuple[float, float, str]: ...


@dataclass
class ClipPlan:
    """剪哪几段；note 给模型看的说明；error 没法剪的原因。"""
    spans: list[tuple[float, float]] = field(default_factory=list)
    note: str = ""
    error: str = ""
    rough: bool = False  # 起止只是大概的（没按画面核对出来）：出片时挪到整句话的边上
    fixed: bool = False  # 用户说了多留几秒、要多长：起止不能再挪


def probe(*args: str) -> dict:
    """跑一次 frame_probe，返回 done；出错抛 RuntimeError。"""
    got = subprocess.run([sys.executable, *PROBE_CMD, *args], capture_output=True, text=True, timeout=PROBE_TIMEOUT)
    for line in got.stdout.splitlines():
        if line.startswith(EVENT):
            ev = json.loads(line[len(EVENT):])
            if "done" in ev:
                return ev["done"]
            raise RuntimeError(ev.get("error") or "读不了这个视频")
    raise RuntimeError((got.stderr.strip().splitlines() or ["没有输出"])[-1])


def _roi_flag(roi: Box | None) -> list[str]:
    return ["--roi=" + ",".join(f"{v:.4f}" for v in roi)] if roi else []


def roi_of(video: Path) -> Box | None:
    """录屏、小窗里在变的那一块；普通视频、量不出来是 None（看整幅）。"""
    try:
        return motion_roi.parse(probe("roi", str(video)).get("roi"))
    except (RuntimeError, subprocess.TimeoutExpired):
        return None


def grab(video: Path, times: list[float], roi: Box | None = None) -> list[bytes]:
    with tempfile.TemporaryDirectory() as d:
        done = probe("grab", str(video), d, ",".join(f"{t:g}" for t in times), *_roi_flag(roi))
        return [Path(p).read_bytes() for p in done["files"]]


def measure(video: Path, extent: Extent, roi: Box | None = None) -> tuple[float, float]:
    """两头各圈定的时间里量出换画面的那一刻：(开始, 结束) 秒。"""
    edges = [e for e in (extent.start, extent.end) if e is not None]

    def spec(e: Edge) -> str:
        return f"{'first:' if e.first else ''}{e.lo:g}-{e.hi:g}"

    done = probe("change", str(video), *(spec(e) for e in edges), *_roi_flag(roi))
    changes = dict(zip(edges, done["changes"], strict=True))

    def at(edge: Edge, side: int) -> float:
        return changes[edge][side] if changes.get(edge) else edge.fallback

    return (at(extent.start, 1) if extent.start else 0.0,
            at(extent.end, 0) if extent.end else float(done["duration"]))


def complete(video: Path, what: str, near: tuple[float, float] | None, duration: float, ranges: ClipRange,
             stop: Callable[[], bool], roi: Box | None = None) -> tuple[float, float] | None:
    """「what」那一段的完整起止（秒）；找不准是 None。near：大概在哪。"""
    trace = run_trace.load(video) or {}
    steps = trace.get("steps")
    extent = ranges.from_steps(what, steps, near, str(trace.get("answer") or "")) if steps else None
    if extent is None and near is not None and not stop():
        extent = ranges.from_frames(what, near, duration, lambda times: grab(video, times, roi), stop)
    if extent is None or stop():
        return None
    start, end = measure(video, extent, roi)
    return (start, end) if end - start >= CLIP_MIN else None


def padded(spans: list[tuple[float, float]], before: float, after: float, duration: float) -> list[tuple[float, float]]:
    """每段前后多留几秒、不超出片头片尾，连上的并成一段。"""
    out: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        lo, hi = max(0.0, a - before), min(duration, b + after)
        if hi <= lo:
            continue
        if out and lo <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


ROUNDED = 2.0  # 助手抄找到的时间常取整到秒：头尾各差不到这么多秒算同一处


def only_found(spans: list[Span], pieces: list[tuple[float, float]]) -> list[Span]:
    """把一大段换成里面真正找到的几处（找全过才有 pieces）：中间没找到的镜头不带上。
    只含一处的，差不到 ROUNDED 秒是抄时间时取了整，用找到的准时间；差得多的是有意多留，照旧。"""
    out: list[Span] = []
    for a, b in spans:
        inside = [(x, y) for x, y in pieces if y > a and (b is None or x < b)]
        near = len(inside) == 1 and b is not None and max(abs(inside[0][0] - a), abs(inside[0][1] - b)) <= ROUNDED
        out += [p for p in inside if p not in out] if len(inside) > 1 or near else [(a, b)]
    return out


def clock(t: float) -> str:
    return f"{int(t) // 60}:{t % 60:04.1f}"


def plan(video: Path, what: str, given: list[Span], args: dict, ranges: ClipRange | None,
         stop: Callable[[], bool]) -> ClipPlan:
    """定下剪哪几段：内容找全开头结尾 → 前后按用户说的多留 → 要凑够总长就分剩下的。"""
    duration = float(probe("change", str(video))["duration"])
    spans = [(a, min(duration, duration if b is None else b)) for a, b in given if a < duration]
    if given and not spans:
        return ClipPlan(error=f"要的那段超出片长了，这个视频只有 {clock(duration)}")
    notes = []
    rough = not what
    if what and ranges is not None and len(spans) < 2:  # 一次给了好几段：每段已经找准了，再各自往两头找会连成一整段
        nears: list[tuple[float, float] | None] = [*spans] or [None]
        roi = roi_of(video)
        found = [complete(video, what, near, duration, ranges, stop, roi) for near in nears]
        if not spans and found[0] is None and not stop():  # 操作记录里看不出来：整个视频按画面找一遍
            places = ranges.locate(what, duration, lambda times: grab(video, times, roi), stop)
            if places and not stop():
                nears = [places[0]]
                found = [complete(video, what, places[0], duration, ranges, stop, roi)]
                spans = [places[0]]
                if len(places) > 1:
                    notes.append("另外还有几处也有点像，没剪：" + "、".join(f"{clock(a)}–{clock(b)}" for a, b in places[1:4])
                                 + "，回答时说一声，用户要的是那里就换")
        if stop():
            return ClipPlan()
        if not spans and found[0] is None:
            return ClipPlan(error=f"整个视频的画面看了一遍，没找到「{what}」。要是靠说的话才认得出（谁说了什么），"
                                  "用 video_find 按台词找到"
                                  "大概几分几秒，再把 clip 写上；还找不到就问用户大概在几分几秒")
        # 画面一直没变过（一个人对着镜头讲）：往两头找一直找到了片头片尾，等于没找到
        found = [None if f and near and f[1] - f[0] >= duration * ALL_OF_IT and near[1] - near[0] < duration / 2 else f
                 for f, near in zip(found, nears, strict=True)]
        if None in found:
            rough = True
            notes.append("画面上分不出这一段的开头和结尾，是按大概的时间剪的；没写两头挪到了整句话边上的，照实告诉用户可能不完整")
        spans = [s for f, near in zip(found, nears, strict=True) if (s := f or near) is not None]
    notes.insert(0, "这段在原片的 " + "、".join(f"{clock(a)}–{clock(b)}" for a, b in spans))
    before, after = args.get("pad_before"), args.get("pad_after")
    if target := args.get("target"):
        a, b = spans[0]
        size = b - a + (before or 0) + (after or 0)
        if size > target + 1:
            return ClipPlan(error=f"「{what or '这段'}」完整的有 {round(b - a)} 秒"
                                  + (f"，加上要多留的 {round(size - (b - a))} 秒" if before or after else "")
                                  + f"，超过了要的 {round(target)} 秒。用 ask_user 问用户：整段都留（不写 target 重剪），"
                                  "还是压到要的长度（先整段剪下来，再对剪好的那个文件 video_edit 写 target）")
        spare = max(0.0, target - size)
        if before is not None:
            after = spare
        elif after is not None:
            before = spare
        elif ranges is not None:
            before, after, why = ranges.share(what, (a, b), target, duration, lambda times: grab(video, times))
            notes += [f"前后各补多少是看画面定的：{why}"] if why else []
        else:
            before = after = spare / 2
    before, after = before or 0.0, after or 0.0
    final = padded(spans, before, after, duration)
    if before or after:
        lead, tail = min(before, spans[0][0]), min(after, duration - spans[-1][1])
        notes.append(f"前面多留了 {lead:.1f} 秒，后面多留了 {tail:.1f} 秒"
                     + ("（到片头 / 片尾了，没有更多）" if lead < before - 0.1 or tail < after - 0.1 else ""))
    else:
        notes.append("前后没有多留")
    if target and sum(b - a for a, b in final) < target - 1:
        notes.append(f"凑不够 {round(target)} 秒：两头能补的都补上了")
    fixed = bool(before or after or target)
    return ClipPlan(final, "；".join(notes) + "。", rough=rough and not fixed, fixed=fixed)
