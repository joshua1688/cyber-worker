"""规划评测：同一批指令问模型，看它选的工具和参数对不对。只测决策，不操作电脑。

题在 planner_cases.jsonl，一行一道。画面都是假的，名字都是虚构的。workflows：现有工作流（name / description / inputs / sends）；
want：期望的工具和参数。partition: holdout = 保留题，只在决定能不能用时才看，不拿来调提示词；调过就挪走，另出新题。
"""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass, replace
from pathlib import Path

from cyber_worker.engine.planner import Decision, Situation, plan
from cyber_worker.engine.ports.llm import LLM, LLMTooLong
from cyber_worker.engine.ports.platform import Operation
from cyber_worker.engine.taste import from_persona

CASES = Path(__file__).parent / "planner_cases.jsonl"  # 一行一道题（JSONL，评测题集的通用格式）


@dataclass(frozen=True)
class Outcome:
    case: str
    ok: bool
    why: str
    got: str


def load_cases(path: Path = CASES, split: str | None = None) -> list[dict]:
    """split：tune = 调提示词时看的题；holdout = 保留题，只在决定能不能用时才看，不拿来调提示词，
    否则分数再高也可能只是背会了这些题。None = 全部。"""
    cases = _read_lines(path)
    return [c for c in cases if split is None or c.get("partition", "tune") == split]


def _read_lines(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def situation(case: dict, actions: tuple = ()) -> Situation:
    """actions：真的软件操作清单，题里写 "actions": "all" 时用它。"""
    ops = tuple(Operation(f["name"], f.get("description", ""), f.get("inputs", {}), f.get("sends", False))
                for f in case.get("workflows", []))
    return Situation(task=case["task"], operations=ops, building=case.get("building"),
                     variables=case.get("variables", {}), done=tuple(case.get("done", [])),
                     screen=tuple(tuple(x) for x in case.get("screen", [])),
                     history=tuple(tuple(x) for x in case.get("history", [])),
                     steers=tuple(case.get("steers", [])), thoughts=tuple(case.get("thoughts", [])),
                     tolerant=bool(case.get("tolerant", False)), programs=tuple(case.get("programs", [])),
                     screen_note=case.get("note", ""), requests=tuple(case.get("requests", [])),
                     now=datetime.datetime.fromisoformat(case["now"]) if "now" in case else None,
                     actions=actions if case.get("actions") == "all" else tuple(tuple(x) for x in case.get("actions", [])),
                     opened=tuple(case.get("opened", ())),
                     schedules=tuple((i, text) for i, text in case.get("schedules", [])),
                     taste=from_persona(case.get("taste", {})))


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
    if "workflow" in want and a.get("workflow") != want["workflow"]:
        return f"工作流应该是 {want['workflow']}，实际是 {a.get('workflow')}"
    for k, v in want.get("inputs", {}).items():
        if not _same((a.get("inputs") or {}).get(k, ""), v):
            return f"变量 {k} 应该是 {v}，实际是 {(a.get('inputs') or {}).get(k)}"
    for k, v in want.get("inputs_has", {}).items():  # 只要包含这几个字（片名写全写半都对）
        got = str((a.get("inputs") or {}).get(k, ""))
        if v.casefold() not in got.replace(" ", "").casefold():
            return f"变量 {k} 应该包含 {v}，实际是 {got}"
    if "app" in want and want["app"] not in str(a.get("app", "")):
        return f"应用应该是 {want['app']}，实际是 {a.get('app')}"
    if "name_not_has" in want and want["name_not_has"] in str(a.get("name", "")):
        return f"工作流名不该带这次的内容：{a.get('name')}"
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
    if d.tool == "show":  # 用卡片交差：配的那句回答就是结果
        a = {**a, "result": a.get("answer", "")}
    for key, field_name in (("result_has", "result"), ("reason_has", "reason"), ("to_has", "to")):
        if key in want and want[key] not in str(a.get(field_name, "")):
            return f"{field_name} 应该含 {want[key]}，实际是 {a.get(field_name)}"
    if "result_not_has" in want:
        said = f"{a.get('result', '')}{json.dumps(a.get('blocks', ''), ensure_ascii=False)}{a.get('answer', '')}"
        hit = [w for w in want["result_not_has"] if w in said]
        if hit:
            return f"结果里不该有 {hit}（画面上没看到），实际是 {a.get('result')}"
    if "skill" in want and a.get("name") != want["skill"]:
        return f"应该加载技能 {want['skill']}，实际是 {a.get('name')}"
    for k, v in want.get("args", {}).items():
        if a.get(k) != v:
            return f"参数 {k} 应该是 {v}，实际是 {a.get(k)}"
    inner = a.get("args")
    given = inner if isinstance(inner, dict) else {}
    for k, v in want.get("action_args", {}).items():  # app_do 那一项的参数
        if not _same(given.get(k, ""), v):
            return f"{a.get('action')} 的 {k} 应该是 {v}，实际是 {given.get(k)}"
    if missing := [k for k in want.get("args_with", []) if k not in a]:
        return f"参数里应该有 {missing}，实际是 {a}"
    if extra := [k for k in want.get("args_without", []) if k in a]:
        return f"参数里不该有 {extra}，实际是 {a}"
    if want.get("has_text") and not str(a.get("text", "")).strip():
        return "应该写好要发的内容"
    return ""


AUTO_MAX = 300  # 自动记下的题最多留多少


SAID_CHARS = 1500  # 每次被拦下的回答最多留这么多字


def record_miss(path: Path, s: Situation, rejected: list[str], category: str = "",
                said: list[dict] | None = None) -> None:
    """真实使用时被硬规矩拦下的一步，存成一道题：以后改说明书、提示词，先跑这些，看还会不会再犯。"""
    cases = _read_lines(path)
    key = f"{s.task}|{rejected[0]}"
    if any(c.get("key") == key for c in cases):
        return
    cases.append({"id": f"自动-{len(cases) + 1}", "key": key, "task": s.task, "building": s.building,
                  "variables": dict(s.variables), "done": list(s.done[-8:]),
                  "screen": [list(x) for x in s.screen[:60]], "rejected": rejected[:4],
                  "said": [json.dumps(x, ensure_ascii=False, default=str)[:SAID_CHARS] for x in (said or [])[:4]],
                  "want": {"first_try": True},
                  **({"category": category} if category else {})})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases[-AUTO_MAX:]), encoding="utf-8")


def with_skills(case: dict, store, actions: tuple = ()) -> Situation:
    """题目加上真实使用时会给的技能层（大类 → 小类 → 具体程序）：改技能以后跑评测才看得出影响。"""
    s = situation(case, actions)
    if store is None:
        return s
    programs = tuple(x[3:] for x in s.done if x.startswith("打开 ") and "失败" not in x)
    layers = store.layers(" ".join([s.task, *s.steers, s.building or ""]), programs, also=tuple(case.get("loaded", ())))
    return replace(s, skills=layers.texts(), allowed_tools=layers.tools,
                   tolerant=bool(case.get("tolerant", layers.tolerant)),
                   catalog=store.catalog(), loaded=tuple(e.key for e in layers.entries))


def evaluate(llm: LLM, cases: list[dict] | None = None, on_case=None, skills=None, actions: tuple = ()) -> list[Outcome]:
    """skills：SkillStore，给了就照真实使用那样带上技能层；actions：软件操作清单（同样照真实使用）。"""
    out = []
    for case in cases if cases is not None else load_cases():
        if case["want"].get("first_try"):  # 自动记下的题：一次就给出合规矩的回答才算过
            stopped: list[str] = []
            d = plan(llm, with_skills(case, skills, actions), why=stopped)
            why = "" if d is not None and not stopped else f"又被拦下：{(stopped or ['没有回答'])[0]}"
            got = f"{d.tool} {d.args}" if d else "（无）"
            outcome = Outcome(case["id"], not why, why, got)
            out.append(outcome)
            if on_case:
                on_case(outcome)
            continue
        try:
            d = plan(llm, with_skills(case, skills, actions))
            want_tools = case["want"]["tool"] if isinstance(case["want"]["tool"], list) else [case["want"]["tool"]]
            for _ in range(3):  # 先加载了一项本事：像真用时那样带上它再问（下一步才是要评的那一步）
                if d is None or d.tool != "use_skill" or "use_skill" in want_tools:
                    break
                if kinds := d.args.get("open"):
                    case = {**case, "opened": [*case.get("opened", ()), *kinds]}
                else:
                    case = {**case, "loaded": [*case.get("loaded", ()), d.args.get("name", "")]}
                d = plan(llm, with_skills(case, skills, actions))
        except LLMTooLong as e:  # 一道题想超时不该让整轮评测停掉：记成没过
            out.append(outcome := Outcome(case["id"], False, f"想超时：{e}", "（无）"))
            if on_case:
                on_case(outcome)
            continue
        why = judge(case["want"], d)
        got = f"{d.tool} {d.args}" if d else "（无）"
        outcome = Outcome(case["id"], not why, why, got)
        out.append(outcome)
        if on_case:
            on_case(outcome)
    return out
