"""一件事的一句说明（引用回复对上原来那件事时给助手看）：目标、做成没有、为什么没成、做到哪一步。"""
from __future__ import annotations

STATES = {"done": "做完了", "failed": "没做成", "stopped": "被停下了", "running": "还在做", "waiting": "在等你回答"}
STEPS_SHOWN = 3   # 最后几步
PART_MAX = 120    # 每段最多多少字


def _cut(text: object) -> str:
    t = " ".join(str(text or "").split())
    return t[:PART_MAX] + "…" if len(t) > PART_MAX else t


def describe(snap: dict) -> str:
    """Run.snapshot() 或聊天记录里的那件事 → 一句话；看不出什么回空。"""
    goal = _cut(snap.get("objective") or snap.get("text"))
    if not goal:
        return ""
    parts = [f"目标「{goal}」", STATES.get(str(snap.get("status")), str(snap.get("status") or ""))]
    if snap.get("error"):
        parts.append(f"原因：{_cut(snap['error'])}")
    elif snap.get("result"):
        parts.append(f"结果：{_cut(snap['result'])}")
    steps = [s.get("name", "") + ("（没成）" if s.get("failed") else "") for s in snap.get("steps") or [] if s.get("name")]
    if steps:
        parts.append("最后几步：" + "、".join(_cut(x) for x in steps[-STEPS_SHOWN:]))
    return "，".join(x for x in parts if x)
