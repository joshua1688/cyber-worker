"""剪掉的清单（核对用）：同一段时间只算一次。

停顿、快进这类是按「没人说话」整段认出来的，里面可能又有单独删掉的句子（不太重要的、说错重来……）。
单独删掉的有自己的一条，整段的那条就只算剩下的部分，各条时长加起来才等于真正少掉的。纯标准库，工作室读旧的剪辑计划也用它。
"""
from __future__ import annotations

from collections.abc import Sequence

GAPS = frozenset({"pause", "head", "tail", "idle", "fast_forward", "wait", "burst"})  # 按整段空档认出来的
MIN_LEFT = 0.2  # 扣完剩下不到这么长的不列：只是两刀之间的缝

Segment = Sequence[float]  # [开始, 结束, 倍速]


def out_time(segments: Sequence[Segment], t: float) -> float:
    """原片第 t 秒在剪后的视频里是第几秒（落在剪掉的地方就算它后面那一刻）。"""
    done = 0.0
    for a, b, k in segments:
        if t < a:
            return done
        if t < b:
            return done + (t - a) / k
        done += (b - a) / k
    return done


def settle(removed: list[dict], segments: Sequence[Segment]) -> list[dict]:
    """空档那几类扣掉里面单独删掉的，每条写上在剪后的第几秒（out）。"""
    named = sorted((r["from"], r["to"]) for r in removed if r["kind"] not in GAPS)
    listed: list[dict] = []
    for r in removed:
        if r["kind"] not in GAPS:
            listed.append(r)
            continue
        at, whole = r["from"], True
        for a, b in named:
            if b <= at or a >= r["to"]:
                continue
            whole = False
            if a - at >= MIN_LEFT:
                listed.append({**r, "from": round(at, 3), "to": round(a, 3)})
            at = max(at, b)
        if whole or r["to"] - at >= MIN_LEFT:
            listed.append({**r, "from": round(at, 3)})
    listed.sort(key=lambda r: r["from"])
    return [{**r, "out": round(out_time(segments, r["from"]), 2)} for r in listed]


def of_plan(plan: dict) -> list[dict]:
    """存好的剪辑计划（edit.json）里的清单：以前剪的没扣过，读的时候扣。"""
    tempo = plan.get("tempo") or 1.0
    segments = sorted([(a, b, tempo) for a, b in plan.get("spans") or []] + [tuple(x) for x in plan.get("ff") or []])
    return settle(plan.get("removed") or [], segments)
