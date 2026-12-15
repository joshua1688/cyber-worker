"""助手一件事的过程记录（trace），跟录像存在一起：<录像名>.trace.json。

给人看的那一层：你的原话、中途插的话 / 回答它的问题、每一步怎么想的、做了什么、成没成、用了多久（读提示、出字速度），
最后的回答。时间点 t 是录像里的第几秒；录像开始前（在后台查的，没有画面）是 None。
调试模式下另存一层：每一步发给模型的完整内容和模型原话，压缩成 <录像名>.prompts.json.gz，按步骤号取。
"""
from __future__ import annotations

import gzip
import json
from contextlib import suppress
from pathlib import Path

from cyber_worker.engine.planner import plain_think
from cyber_worker.engine.shown import for_user

TRACE = ".trace.json"
PROMPTS = ".prompts.json.gz"
SIDECARS = (TRACE, PROMPTS)  # 录像旁边跟着留、跟着删的文件
EARLY = 3.0  # 早于录像开头不到这么多秒的一步：就是打开画面的那一步，算第 0 秒
DID_MAX = 120  # 一步「做了什么」最多几个字
_ANSWER_TOOLS = ("finish", "show")
ARG_MAX = 300  # 记下的工具参数里一段字最多几个字
ARG_ITEMS = 40  # 记下的工具参数里一个列表最多几项


def brief_args(x):
    """工具参数照原样记下来，只把太长的字和太长的列表截短（事后排查用，不撑大记录）。"""
    if isinstance(x, str):
        return x if len(x) <= ARG_MAX else x[:ARG_MAX] + "…"
    if isinstance(x, (list, tuple)):
        return [brief_args(v) for v in x[:ARG_ITEMS]] + (["…"] if len(x) > ARG_ITEMS else [])
    if isinstance(x, dict):
        return {str(k): brief_args(v) for k, v in x.items()}
    return x if x is None or isinstance(x, (bool, int, float)) else str(x)


def _video_time(at: float | None, began: float, recorded: float | None) -> float | None:
    """这一步在录像里第几秒：at = 问完模型时离这件事开始几秒。"""
    if at is None or recorded is None:
        return None
    t = began + at - recorded
    if t < -EARLY:
        return None
    return round(max(0.0, t), 1)


def _speed(llm: dict) -> tuple[float | None, float | None]:
    """读提示（prefill）和出字（decode）各多快，词元 / 秒。"""
    pre = llm.get("prefill")
    out, first, spent = llm.get("out") or 0, llm.get("first") or 0.0, llm.get("all") or 0.0
    dec = out / (spent - first) if out and spent > first else None
    return (round(pre) if pre else None), (round(dec, 1) if dec else None)


def _did(ask: dict, last: bool) -> tuple[str, bool]:
    """这一步做了什么（给人看的一句）和成没成。"""
    names = [n for n in ask.get("steps") or [] if n]
    tool = ask.get("tool") or ""
    if names:
        return "、".join(names)[:DID_MAX], not ask.get("failed")
    if tool in _ANSWER_TOOLS:
        return ("回答了你", True) if last else ("写好的回答没过检查，重写", False)
    did = [x for x in ask.get("did") or [] if x]
    return (did[0][:DID_MAX] if did else tool or "想了一下"), not ask.get("failed")


def build(run, recorded: float | None, status: str, answer: str, prompts: bool = False) -> dict:
    """一件事做完时的过程记录。run：flow.live.Run；recorded：录像开始的时刻（time.monotonic）。"""
    asks = list(run.asks)
    steps = []
    for i, a in enumerate(asks):
        did, ok = _did(a, i == len(asks) - 1)
        pre, dec = _speed(a.get("llm") or {})
        steps.append({"t": _video_time(a.get("at"), run.began, recorded), "think": for_user(plain_think(a.get("thought") or "")),
                      "did": for_user(did), "ok": ok, "tool": a.get("tool") or "",
                      "think_s": a.get("think"), "act_s": a.get("act"), "read_s": a.get("read"),
                      "pre": pre, "dec": dec, "tokens": (a.get("llm") or {}).get("prompt"),
                      **({"args": a["args"]} if a.get("args") else {}),
                      **({"record": a["record"]} if a.get("record") else {}),
                      **({"prompts": True} if prompts and i < len(run.exchanges) and run.exchanges[i] else {})})
    # 干活时你说的：插话（它回的那句）、随口说的闲话（总管回的那句），按录像里的时刻排进步骤中间
    talk = [{"t": _video_time(t.get("when"), run.began, recorded), "text": t.get("shown") or t["you"],
             **({"reply": t["reply"]} if t.get("reply") else {}),
             **({"sticker": t["sticker"]} if t.get("sticker") else {}),
             **({"q": t["q"]} if t.get("answer") and t.get("q") else {})}
            for t in run.talk if t.get("you") and not t.get("secrets") and t.get("when") is not None]
    talk += [{"t": _video_time(c.get("when"), run.began, recorded), "text": c["you"],
              **({"reply": c["text"]} if c.get("text") else {}),
              **({"sticker": c["sticker"]} if isinstance(c.get("sticker"), dict) and c["sticker"].get("src") else {})}
             for c in getattr(run, "chats", []) if c.get("you") and c.get("when") is not None]
    talk.sort(key=lambda x: -1.0 if x["t"] is None else x["t"])
    return {"text": run.text, "status": status, "answer": answer, "objective": getattr(run, "objective", ""),
            "steps": steps, "talk": talk}


def write(video: Path, trace: dict, exchanges: list | None = None) -> None:
    """存到录像旁边。exchanges：调试模式记下的每一步的完整提示词和原话（和 steps 一一对应），没有就不存。"""
    video.with_suffix(TRACE).write_text(json.dumps(trace, ensure_ascii=False), encoding="utf-8")
    if exchanges and any(exchanges):
        with gzip.open(video.with_suffix(PROMPTS), "wt", encoding="utf-8") as f:
            json.dump(exchanges, f, ensure_ascii=False)


def load(video: Path) -> dict | None:
    """读过程记录给页面看：字里的内部参数去掉（以前录的记录里还有编号、占位说明）。"""
    with suppress(OSError, ValueError):
        got = json.loads(video.with_suffix(TRACE).read_text(encoding="utf-8"))
        for st in got.get("steps") or []:
            for k in ("think", "did"):
                if isinstance(st.get(k), str):
                    st[k] = for_user(st[k])
        if isinstance(got.get("answer"), str):
            got["answer"] = for_user(got["answer"], strict=False)
        return got
    return None


def prompts_of(video: Path, step: int) -> list | None:
    """第 step 步（从 0 数）发给模型的完整内容和模型原话；没记 = None。"""
    with suppress(OSError, ValueError, EOFError), gzip.open(video.with_suffix(PROMPTS), "rt", encoding="utf-8") as f:
        every = json.load(f)
        return every[step] if 0 <= step < len(every) and every[step] else None
    return None
