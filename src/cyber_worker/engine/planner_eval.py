"""规划评测：同一批指令问模型，看它选的工具和参数对不对。只测决策，不操作电脑。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from cyber_worker.engine.planner import Decision, Situation, plan
from cyber_worker.engine.ports.llm import LLM
from cyber_worker.engine.ports.platform import Operation

CASES = Path(__file__).parent / "planner_cases.yaml"


@dataclass(frozen=True)
class Outcome:
    case: str
    ok: bool
    why: str
    got: str


def load_cases(path: Path = CASES, split: str | None = None) -> list[dict]:
    """split：tune = 调提示词时看的题；holdout = 保留题，只在决定能不能用时才看，不拿来调提示词，
    否则分数再高也可能只是背会了这些题。None = 全部。"""
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [c for c in cases if split is None or c.get("partition", "tune") == split]


def situation(case: dict) -> Situation:
    ops = tuple(Operation(f["name"], f.get("description", ""), f.get("inputs", {}), f.get("sends", False))
                for f in case.get("flows", []))
    return Situation(task=case["task"], operations=ops, building=case.get("building"),
                     variables=case.get("variables", {}), done=tuple(case.get("done", [])),
                     screen=tuple(tuple(x) for x in case.get("screen", [])),
                     history=tuple(tuple(x) for x in case.get("history", [])))


def _same(a: object, b: object) -> bool:
    return str(a).replace(" ", "").casefold() == str(b).replace(" ", "").casefold()


def judge(want: dict, d: Decision | None) -> str:
    """对了返回空字符串，错了返回原因。"""
    if d is None:
        return "模型没有给出能执行的回答"
    tools = want["tool"] if isinstance(want["tool"], list) else [want["tool"]]
    batch = d.args.get("list") if d.tool == "steps" and "steps" not in tools else None
    if batch and isinstance(batch[0], dict):  # 一次多步：下一步做什么看第一步
        d = Decision(d.think, str(batch[0].get("tool")), batch[0].get("args") or {})
    if d.tool not in tools:
        return f"工具应该是 {'/'.join(tools)}，实际是 {d.tool}"
    a = d.args
    if "flow" in want and a.get("flow") != want["flow"]:
        return f"流程应该是 {want['flow']}，实际是 {a.get('flow')}"
    for k, v in want.get("inputs", {}).items():
        if not _same((a.get("inputs") or {}).get(k, ""), v):
            return f"变量 {k} 应该是 {v}，实际是 {(a.get('inputs') or {}).get(k)}"
    if "app" in want and want["app"] not in str(a.get("app", "")):
        return f"应用应该是 {want['app']}，实际是 {a.get('app')}"
    if "name_not_has" in want and want["name_not_has"] in str(a.get("name", "")):
        return f"流程名不该带这次的内容：{a.get('name')}"
    if "variables_any" in want and not any(w in v for v in (a.get("variables") or []) for w in want["variables_any"]):
        return f"变量应该包含搜索内容，实际是 {a.get('variables')}"
    if "target_not" in want and a.get("target") in want["target_not"]:
        return f"不该点 {a.get('target')}"
    if "target_any" in want and a.get("target") not in want["target_any"]:
        return f"应该点 {want['target_any']}，实际是 {a.get('target')}"
    if "text_has" in want and want["text_has"] not in str(a.get("text", "")):
        return f"输入内容应该含 {want['text_has']}，实际是 {a.get('text')}"
    if "key_any" in want and a.get("key") not in want["key_any"]:
        return f"应该按 {want['key_any']}，实际是 {a.get('key')}"
    for key, field_name in (("result_has", "result"), ("reason_has", "reason"), ("to_has", "to")):
        if key in want and want[key] not in str(a.get(field_name, "")):
            return f"{field_name} 应该含 {want[key]}，实际是 {a.get(field_name)}"
    if "result_not_has" in want:
        hit = [w for w in want["result_not_has"] if w in str(a.get("result", ""))]
        if hit:
            return f"结果里不该有 {hit}（画面上没看到），实际是 {a.get('result')}"
    if want.get("has_text") and not str(a.get("text", "")).strip():
        return "应该写好要发的内容"
    return ""


def evaluate(llm: LLM, cases: list[dict] | None = None, on_case=None) -> list[Outcome]:
    out = []
    for case in cases if cases is not None else load_cases():
        d = plan(llm, situation(case))
        why = judge(case["want"], d)
        got = f"{d.tool} {d.args}" if d else "（无）"
        outcome = Outcome(case["id"], not why, why, got)
        out.append(outcome)
        if on_case:
            on_case(outcome)
    return out
