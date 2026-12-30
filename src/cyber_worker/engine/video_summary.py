"""视频分析的总结（video summary）：看完全部分镜和每段说的话，写整个视频一段话 + 按时间分成几段（章节）、每段一句。

给模型的是按时间顺序编了行号的分镜（画面会切回之前的镜头，所以分段按行号，不按镜头号）。
回答要过检查：各段按顺序、首尾相接盖住所有行，每段有字；不合格就带上错在哪再问一次，还不行 → None（卡片照样出，只是不带总结）。
每段带开始、结束时间（秒），页面按时间段显示，像视频的章节。
"""
from __future__ import annotations

import json
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMUnavailable, Message

PROMPT = Path(__file__).parent / "prompts" / "video_summary.md"
LINE_MAX = 300      # 一行说的话最多给这么多字
OVERALL_MAX = 400
PART_MAX = 120
GRIDS_MAX = 3       # 没人说话的视频：给模型看几张分镜网格图


def _clock(seconds: float) -> str:
    """m:ss，一小时以上 h:mm:ss（同视频平台）。"""
    h, rest = divmod(int(seconds or 0), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def silent(shots: list[dict]) -> bool:
    """整个视频没有一句话：总结只能照画面写。"""
    return not any((r.get("text") or "").strip() for r in shots)


def spread(grids: list[str]) -> list[str]:
    """均匀挑几张网格图，头尾都有。"""
    if len(grids) <= GRIDS_MAX:
        return list(grids)
    return [grids[round(i * (len(grids) - 1) / (GRIDS_MAX - 1))] for i in range(GRIDS_MAX)]


def shot_lines(shots: list[dict]) -> str:
    """行号　开始时间　（回到镜头 N）说的话：行号按时间顺序从 1 编。"""
    out = []
    for i, r in enumerate(shots, 1):
        said = (r.get("text") or "").strip()[:LINE_MAX] or ("（接上一段）" if r.get("continued") else "没有说话")
        back = f"（回到镜头 {r.get('index')}）" if r.get("repeat") and not r.get("talk") else ""
        out.append(f"{i}　{_clock(r.get('start') or 0)}　{back}{said}")
    return "\n".join(out)


def problem(raw: dict | None, rows: int) -> str:
    """回答哪里不合格（给模型看的一句）；合格返回空。"""
    if not isinstance(raw, dict):
        return "回答不是一个 JSON 对象"
    if not str(raw.get("overall") or "").strip():
        return "overall 是空的"
    parts = raw.get("parts")
    if not isinstance(parts, list) or not parts:
        return "parts 是空的"
    at = 1
    for p in parts:
        try:
            a, b = int(p.get("from")), int(p.get("to"))
        except (AttributeError, TypeError, ValueError):
            return "每段的 from、to 要是行号（整数）"
        if not str(p.get("text") or "").strip():
            return f"第 {a} 行开始的那段没有写 text"
        if a != at or b < a or b > rows:
            return (f"分段要从第 {at} 行接着往下，to 不能小于 from、不能超过第 {rows} 行"
                    f"（这一段写的是 {a} 到 {b}）")
        at = b + 1
    if at != rows + 1:
        return f"分段没有盖到最后：要一直分到第 {rows} 行"
    return ""


def check(raw: dict | None, shots: list[dict], seconds: float = 0) -> dict | None:
    """各段按行号顺序、首尾相接盖住全部分镜行；不合格 → None。每段加上开始、结束时间（秒）。"""
    if not shots or problem(raw, len(shots)):
        return None
    starts = [float(r.get("start") or 0) for r in shots]

    def end_of(row: int) -> float:  # 这一行结束 = 下一行开始；最后一行到视频结尾
        return starts[row] if row < len(shots) else float(shots[-1].get("end") or seconds or starts[-1])

    parts = [{"from": int(p["from"]), "to": int(p["to"]), "text": str(p["text"]).strip()[:PART_MAX],
              "start": starts[int(p["from"]) - 1], "end": end_of(int(p["to"]))} for p in raw["parts"]]
    return {"overall": str(raw["overall"]).strip()[:OVERALL_MAX], "parts": parts}


def summarize(llm: LLM | None, title: str, shots: list[dict], seconds: float = 0,
              grids: tuple[bytes, ...] = ()) -> dict | None:
    """grids：分镜网格图（没人说话的视频才给，照画面写）。
    {overall, parts: [{from, to, text, start, end}]}；模型不在或问两次都不合格 → None。"""
    if llm is None or not shots:
        return None
    seen = ("\n\n附的图是这个视频的分镜：一格一个画面，左上角是镜头号，右下角是开始时间；"
            "按时间和上面的行对上，照图写看得到的。") if grids else ""
    messages = [Message("system", PROMPT.read_text(encoding="utf-8").strip()),
                Message("user", f"视频：{title}\n\n{shot_lines(shots)}{seen}", images=grids)]
    try:
        # 要想：只写一次、在后台写，值得想清楚（不想时会凭印象把外语名字套成别的角色、别的地方）
        raw = ask_json(llm, messages, temperature=0.3, think=True)
        why = problem(raw, len(shots))
        if why and raw is not None:  # 写错了：告诉它错在哪，再问一次
            messages += [Message("assistant", json.dumps(raw, ensure_ascii=False)),
                         Message("user", f"不合格：{why}。改好后只回 JSON。")]
            raw = ask_json(llm, messages, temperature=0.3, think=True)
    except LLMUnavailable:
        return None
    return check(raw, shots, seconds)
