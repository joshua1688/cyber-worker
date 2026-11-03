"""规划：问大模型下一步做什么，并检查它的回答能不能执行。

提示词教模型该怎么做（engine/prompts/planner.md），但不能只靠它自觉：
「先找再建」「只能点画面上有的」「变量要填全」「发送要先确认」都在 check 里拦，模型不听话也做不了。
这里只决定「做什么」，不碰鼠标键盘；真正操作的是流程层。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.ports.platform import Operation

PROMPT = Path(__file__).parent / "prompts" / "planner.md"

TOOLS = {"reuse_flow", "create_flow", "click", "type", "press_key", "scroll", "wait", "save_flow",
         "ask_user", "finish", "fail"}
STEP_TOOLS = {"click", "type", "press_key", "scroll", "wait"}  # 新建流程时才用
_VAR = re.compile(r"\{([^{}]+)\}")


def _squeeze(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


def system_prompt() -> str:
    return PROMPT.read_text(encoding="utf-8")


@dataclass(frozen=True)
class Situation:
    """问模型时它能看到的全部。只放必要的内容：画面只给控件和文字，不给整段聊天记录。"""

    task: str
    operations: tuple[Operation, ...] = ()
    building: str | None = None  # 正在新建的流程名
    variables: dict[str, str] = field(default_factory=dict)  # 正在新建的流程的变量 → 这次的内容
    done: tuple[str, ...] = ()  # 已经做过的步骤（含失败的）
    screen: tuple[tuple[str, str], ...] = ()  # 当前画面：（编号, 文字）
    confirmed: bool = False  # 用户已经确认过这次可以发送


@dataclass(frozen=True)
class Decision:
    think: str
    tool: str
    args: dict
    needs_confirm: bool = False  # 流程会发送：执行前要用户确认


class Rejected(ValueError):
    """模型的回答不能执行。message 会原样告诉模型，让它换一个。"""


def describe(s: Situation) -> str:
    lines = [f"任务：{s.task}", "现有流程："]
    for op in s.operations:
        inputs = "、".join(f"{k}（{v}）" if v else k for k, v in op.inputs.items()) or "无"
        tags = "，会发送" if op.sends else ""
        lines.append(f"- {op.name}：{op.description or '没有说明'}（变量：{inputs}{tags}）")
    if not s.operations:
        lines.append("（没有）")
    if s.building:
        have = "、".join(f"{k}={v}" for k, v in s.variables.items()) or "无"
        lines.append(f"正在新建：{s.building}；这次的内容：{have}")
    if s.done:
        lines.append("已做：" + "；".join(s.done))
    if s.screen:
        lines.append("当前画面：" + " ".join(f"[{ref}] {text}" for ref, text in s.screen))
    lines.append("下一步做什么？只回 JSON。")
    return "\n".join(lines)


def check(raw: dict, s: Situation) -> Decision:
    """把模型的回答变成能执行的决定；不合规矩就抛 Rejected。"""
    tool = raw.get("tool")
    args = raw.get("args")
    args = args if isinstance(args, dict) else {}
    if tool not in TOOLS:
        raise Rejected(f"没有这个工具：{tool}")
    needs_confirm = False
    if tool == "reuse_flow":
        if s.building:
            raise Rejected("正在新建流程，先做完或放弃")
        op = next((o for o in s.operations if o.name == args.get("flow")), None)
        if op is None:
            raise Rejected(f"没有叫「{args.get('flow')}」的流程，只能从「现有流程」里选")
        inputs = args.get("inputs") if isinstance(args.get("inputs"), dict) else {}
        missing = [k for k in op.inputs if not str(inputs.get(k, "")).strip()]
        if missing:
            raise Rejected(f"这些变量没填：{'、'.join(missing)}。信息不够就用 ask_user 问")
        extra = [k for k in inputs if k not in op.inputs]
        if extra:
            raise Rejected(f"这个流程没有这些变量：{'、'.join(extra)}")
        said = _squeeze(s.task)
        made_up = [k for k, v in inputs.items() if _squeeze(str(v)) not in said]
        if made_up:  # 内容要来自用户这句话，不能是模型编的
            raise Rejected(f"这些变量的内容不是用户说的：{'、'.join(made_up)}。不确定就用 ask_user 问")
        needs_confirm = op.sends and not s.confirmed
    elif tool == "create_flow":
        if s.building:
            raise Rejected(f"已经在新建「{s.building}」了")
        name = str(args.get("name", "")).strip()
        if not name:
            raise Rejected("新建流程要有名字")
        if any(o.name == name for o in s.operations):
            raise Rejected(f"已经有「{name}」了，先看能不能复用")
    elif tool in STEP_TOOLS:
        if not s.building:
            raise Rejected("要先用 reuse_flow 复用，或用 create_flow 新建，才能操作")
        if tool == "click" and s.screen and args.get("target") not in {r for r, _ in s.screen} | {t for _, t in s.screen}:
            raise Rejected(f"画面上没有「{args.get('target')}」，只能点当前画面里的编号或文字")
        if tool == "type":
            text = str(args.get("text", ""))
            unknown = [v for v in _VAR.findall(text) if v not in s.variables]
            if unknown:
                raise Rejected(f"流程里没有这些变量：{'、'.join(unknown)}")
            leaked = [k for k, v in s.variables.items() if v and v in text]
            if leaked:  # 这次的内容写死进步骤，下次就不能复用了
                raise Rejected(f"这段内容是变量，写成 {{{leaked[0]}}}，不要写死")
    elif tool == "save_flow" and not s.building:
        raise Rejected("没有正在新建的流程")
    return Decision(str(raw.get("think", "")), tool, args, needs_confirm)


def plan(llm: LLM, s: Situation, *, retries: int = 1) -> Decision | None:
    """问下一步。不合规矩就把原因告诉模型再问；还不行返回 None：没有结论就是不动手。"""
    messages = [Message("system", system_prompt()), Message("user", describe(s))]
    for attempt in range(retries + 1):
        raw = ask_json(llm, messages, temperature=0)
        if raw is None:
            return None
        try:
            return check(raw, s)
        except Rejected as e:
            if attempt == retries:
                return None
            messages = [*messages, Message("user", f"这个回答不能执行：{e}。重新决定，只回 JSON。")]
    return None
