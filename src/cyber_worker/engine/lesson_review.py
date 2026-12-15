"""经验的回头整理（experience consolidation）和升级判断：
- review：一个程序的全部经验 + 最近几次的执行记录一起看，合并重复的、删错的和矛盾的、从反复出错 / 慢的地方补新的；
- promote：几个同类程序都学到的一条，要不要变成这一类共用的：模型判断，拿不准交给调用方去问用户。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

PROMPTS = Path(__file__).parent / "prompts"
REVIEW_KEEP = 12  # 整理完一个程序最多留几条
STEP_CHARS = 120  # 记录里每一步最多给模型看多少字
STEPS_MAX = 60  # 一次记录最多给模型看几步：失败的、想得久的优先
SLOW = 20.0  # 想了这么多秒以上的一步算慢


def run_lines(record: dict) -> list[str]:
    """一次执行记录（runs/<天>.jsonl 的一行）→ 给模型看的几行：头一行这件事，下面每步一行。"""
    asks = [a for a in record.get("asks") or [] if isinstance(a, dict)]
    head = f"【{record.get('text', '')}】{record.get('status', '')}，{round(float(record.get('sec') or 0))} 秒，{len(asks)} 步"

    def line(a: dict) -> str:
        did = "；".join(map(str, a.get("did") or a.get("steps") or [])) or str(a.get("tool", ""))
        text = f"{round(float(a.get('think') or 0))}s 想：{a.get('thought', '')} → {did}"
        return text[:STEP_CHARS] + ("（没成）" if a.get("failed") else "")
    if len(asks) > STEPS_MAX:  # 太长：留失败的、想得久的和它们前后一步，其余略过
        keep = {i for i, a in enumerate(asks) if a.get("failed") or float(a.get("think") or 0) >= SLOW}
        keep |= {j for i in keep for j in (i - 1, i + 1) if 0 <= j < len(asks)}
        shown = sorted(keep)[:STEPS_MAX]
        lines, last = [], -1
        for i in shown:
            if i > last + 1:
                lines.append("…")
            lines.append(line(asks[i]))
            last = i
        return [head, *lines]
    return [head, *map(line, asks)]


def _state(x: dict) -> str:
    runs = x.get("runs") or []
    if x.get("off"):
        return "（停用了）"
    if x.get("trial"):
        return "（还在试）"
    return f"（照着做成了 {runs.count(True)} 次 / 带错 {runs.count(False)} 次）" if runs else ""


def review(llm: LLM, program: str, lessons: list[dict], records: list[dict]) -> tuple[list[dict], list[dict]] | None:
    """整理一个程序的经验：回 (整理后的全部经验, 删掉的 [{situation, why}])；问不出来回 None（原样不动）。
    整理后的每条带上原来那几条里的验证次数、做成 / 带错的记录。"""
    if not lessons:
        return None
    listed = "\n".join(f"{i}. {x['situation']} → {x['action']}{_state(x)}" for i, x in enumerate(lessons, 1))
    runs = "\n\n".join("\n".join(run_lines(r)) for r in records)
    material = f"<program>{program}</program>\n\n<lessons>\n{listed}\n</lessons>\n\n<runs>\n{runs}\n</runs>"
    raw = ask_json(llm, [Message("system", (PROMPTS / "lesson_review.md").read_text(encoding="utf-8")),
                         Message("user", material)], temperature=0, think=True)
    if not isinstance(raw, dict) or not isinstance(raw.get("keep"), list):
        return None
    out: list[dict] = []
    used: set[int] = set()
    for k in raw["keep"]:
        if not isinstance(k, dict) or not str(k.get("situation", "")).strip() or not str(k.get("action", "")).strip():
            continue
        src = [int(n) - 1 for n in k.get("from") or [] if isinstance(n, int | float) and 1 <= int(n) <= len(lessons)]
        olds = [lessons[i] for i in src if i not in used]
        used.update(src)
        merged: dict[str, Any] = {"situation": str(k["situation"]).strip(), "action": str(k["action"]).strip()}
        if olds:
            runs_all = [r for o in olds for r in o.get("runs") or []]
            merged.update(confirmed=sum(int(o.get("confirmed", 1)) for o in olds),
                          last_seen=max(str(o.get("last_seen", "")) for o in olds),
                          created=min(str(o.get("created", o.get("last_seen", ""))) for o in olds),
                          **({"runs": runs_all[-3:]} if runs_all else {}),
                          **({"trial": True} if all(o.get("trial") for o in olds) else {}),
                          **({"field": olds[0]["field"]} if olds[0].get("field") else {}))
        else:
            merged.update(confirmed=1, trial=True)
        out.append(merged)
    for n in raw.get("new") or []:
        if isinstance(n, dict) and str(n.get("situation", "")).strip() and str(n.get("action", "")).strip():
            out.append({"situation": str(n["situation"]).strip(), "action": str(n["action"]).strip(),
                        "confirmed": 1, "trial": True})
    why = {int(d["n"]) - 1: str(d.get("why", "")) for d in raw.get("dropped") or []
           if isinstance(d, dict) and isinstance(d.get("n"), int | float) and 1 <= int(d["n"]) <= len(lessons)}
    dropped = [{"situation": x["situation"], "why": why.get(i, "")} for i, x in enumerate(lessons) if i not in used]
    return out[:REVIEW_KEEP], dropped


def promote(llm: LLM, category: str, evidence: list[tuple[str, dict]]) -> tuple[str, str, str] | None:
    """(判断 keep / drop / unsure, 这一类共用的写法：情况, 做法)；问不出来回 None（下次再判断）。
    evidence：(程序, 那个程序里的这条经验)。"""
    lines = "\n".join(f"- {p}：{x['situation']} → {x['action']}{_state(x)}" for p, x in evidence)
    raw = ask_json(llm, [Message("system", (PROMPTS / "lesson_promote.md").read_text(encoding="utf-8")),
                         Message("user", f"<category>{category}</category>\n\n<evidence>\n{lines}\n</evidence>")],
                   temperature=0, think=True)
    if not isinstance(raw, dict) or raw.get("verdict") not in ("keep", "drop", "unsure"):
        return None
    case, how = str(raw.get("situation", "")).strip(), str(raw.get("action", "")).strip()
    if raw["verdict"] != "drop" and (not case or not how):
        return None
    return raw["verdict"], case, how
