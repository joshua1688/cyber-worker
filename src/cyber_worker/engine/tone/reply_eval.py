"""回复评测：同一批内容问模型，看它判断对不对、写得像不像。只测决策和文字，不发任何东西。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.engine.ports.llm import LLM
from cyber_worker.engine.tone.generator import Draft, Edit, Item, Persona, draft

CASES = Path(__file__).parent / "reply_cases.jsonl"  # 一行一道题
PERSONA = Path(__file__).parent / "reply_persona.json"  # 题里没写人格时用的


@dataclass(frozen=True)
class Outcome:
    case: str
    ok: bool
    why: str
    got: str


def load(path: Path = CASES, split: str | None = None) -> tuple[dict, list[dict]]:
    """题目内容和名字都是虚构的。want：reply 该不该回；not_has / has_any 草稿里的字；check 要有核对项。
    partition: holdout = 保留题，只在决定能不能用时才看。"""
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    persona = json.loads(PERSONA.read_text(encoding="utf-8"))
    return persona, [c for c in cases if split is None or c.get("partition", "tune") == split]


def persona_of(base: dict, case: dict) -> Persona:
    d = {**base, **case.get("persona", {})}
    d["never_people"] = tuple(d.get("never_people", ()))
    return Persona(**d)


def item_of(case: dict) -> Item:
    return Item(case["platform"], case["where"], case["who"], case["said"], tuple(case.get("before", ())))


def judge(want: dict, d: Draft | None) -> str:
    """对了返回空字符串，错了返回原因。"""
    if d is None:
        return "模型没有给出能用的回答"
    if d.reply != want["reply"]:
        return f"应该{'回' if want['reply'] else '不回'}，实际{'回了' if d.reply else '没回'}（{d.why}）"
    hit = [w for w in want.get("not_has", ()) if w in d.text]
    if hit:
        return f"草稿不该有 {hit}"
    if "has_any" in want and not any(w in d.text for w in want["has_any"]):
        return f"草稿应该有 {want['has_any']} 之一"
    if want.get("check") and d.reply and not d.check:
        return "有要核对的事，check 不能空"
    return ""


def evaluate(llm: LLM, base: dict, cases: list[dict], on_case=None) -> list[Outcome]:
    out = []
    for c in cases:
        edits = tuple(Edit(*e) for e in c.get("edits", ()))
        d = draft(llm, persona_of(base, c), item_of(c), edits)
        why = judge(c["want"], d)
        got = "（无）"
        if d:
            got = f"回「{d.text}」核对：{d.check or '无'}（{d.why}）" if d.reply else f"不回（{d.why}）"
        outcome = Outcome(c["id"], not why, why, got)
        out.append(outcome)
        if on_case:
            on_case(outcome)
    return out
