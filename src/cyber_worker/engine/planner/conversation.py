"""一件事里问模型的消息：只往后追加（append-only），不每步整条重拼。

本地模型服务（llama.cpp）跑混合结构的模型时，只能从上一次请求结尾附近的检查点接着算：新请求是「旧请求原样 + 往后追加」
才用得上缓存，中间改了一个字就整段重读（实测 3 万多 token 要 35–55 秒）。所以：
- 系统提示只放一件事里不变的（通用说明、技能目录、个性、记忆）；按程序加载的技能放进消息里，后来加的追加在后面。
- 第一步给完整的情况（describe）；之后每步只追加变了的：刚做的事、新看过的、插话、后台任务、当前画面。
- 模型每次的决定照工具调用的标准写法记进历史（assistant 的 tool_call + 回它的 tool 消息）。
- 太长了从头再来一遍完整的，免得超出上下文、越读越慢；「已做」本身也放不下时，较早的写成小结（见 compact.py）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace

from cyber_worker.engine.planner.compact import Summary, compacted, summary_block
from cyber_worker.engine.planner.prompt import (
    as_data,
    card_lines,
    describe,
    news_lines,
    now_text,
    program_lines,
    reference_lines,
    screen_block,
    secret_lines,
    system_prompt,
)
from cyber_worker.engine.planner.situation import Situation
from cyber_worker.engine.planner.tools import SKILL_TOOLS
from cyber_worker.engine.ports.llm import Message

BUDGET = 60000  # 系统提示以外的消息超过这么多字就从头再来（模型上下文 9.8 万 token，工具和系统提示约占 2.5 万）

# 写回工具参数里的顶层字段
DECISION_KEYS = ("think", "note", "reply", "goal", "task_title", "parts", "part_done", "strategy", "deviates")


def static_system(s: Situation) -> str:
    """一件事里不变的系统提示：不带按程序加载的技能和这一类的工具（它们放进消息里）。"""
    return system_prompt(replace(s, skills=(), allowed_tools=()))


def skills_lines(skills, tools) -> list[str]:
    lines = []
    if skills:
        lines.append("## 技能（从大类到具体程序，下层补充上层；是参考，界面以当前画面为准）\n" + "\n\n".join(skills))
    if tools:
        lines.append("## 这一类还能用的工具（程序替你算、替你连着做，比你一步步来快得多，用得上就用）\n"
                     + "\n".join(f"- `{k}`：{SKILL_TOOLS[k]}" for k in tools if k in SKILL_TOOLS))
    return lines


def first_message(s: Situation, summary: Summary | None = None) -> str:
    """头一问（或从头再来）：技能 + 完整情况；有小结时较早的「已做」换成小结。"""
    if summary is None or not summary.text:
        return "\n\n".join([*skills_lines(s.skills, s.allowed_tools), describe(s)])
    recent = replace(s, done=s.done[summary.upto:])
    return "\n\n".join([*skills_lines(s.skills, s.allowed_tools), summary_block(summary), describe(recent)])


def _added(old: tuple, new: tuple) -> tuple:
    return tuple(x for x in new if x not in old)


def update(prev: Situation, s: Situation) -> str:
    """跟上一问比变了的：只写新的，画面每次给全。"""
    lines = skills_lines(_added(prev.skills, s.skills), _added(prev.allowed_tools, s.allowed_tools))
    if reference_lines(s) != reference_lines(prev):
        lines += ["（下面这几张清单更新了，以这次的为准）", *reference_lines(s)]
    if s.programs != prev.programs and s.programs:
        lines += ["（开着的程序变了，以这次的为准）", *program_lines(s)]
    lines.append(now_text(s))
    lines += card_lines(s)
    if steers := _added(prev.steers, s.steers):
        lines.append("用户刚补充（听这个）：" + "；".join(steers))
    lines += news_lines(s)
    if secrets := _added(prev.secrets, s.secrets):
        lines += secret_lines(secrets)
    if s.building and (s.building, s.variables) != (prev.building, prev.variables):
        have = "、".join(f"{k}={v}" for k, v in s.variables.items()) or "无"
        lines.append(f"正在新建：{s.building}；这次的内容：{have}")
    if viewed := _added(prev.viewed, s.viewed):
        lines.append("刚看过的内容（已经翻走了，不用回去再看，直接用）：")
        lines.append(as_data("；".join(viewed)))
    if done := s.done[len(prev.done):]:
        lines.append("刚做的：" + "；".join(done))
    if thoughts := _added(prev.thoughts, s.thoughts):
        lines.append("你前几步的判断（推出来的结论接着用，画面证明错了才改）：" + "；".join(thoughts))
    lines += screen_block(s)
    return "\n".join(lines)


@dataclass
class Conversation:
    """一件事的消息历史。prompt(s) 给这一问要发的全部消息；模型答了用 answered 记下，被退回用 refused 记下。"""

    budget: int = BUDGET
    write: Callable[[str, str, tuple[str, ...]], str | None] | None = None  # 请模型写小结（没给就按程序截短）
    messages: list[Message] = field(default_factory=list)
    last: Situation | None = None  # 上一次写进消息时的情况
    calls: int = 0  # 工具调用编号
    summary: Summary = field(default_factory=Summary)  # 较早几步的小结（只在这件事里有效）

    def _fresh(self, s: Situation) -> bool:
        """要不要从头来：头一问、系统提示变了（个性、记忆改了）、做过的事对不上（换了一件事）、太长了。"""
        if self.last is None or not self.messages or self.messages[0].content != static_system(s):
            return True
        if not self._same_task(s):
            return True
        return sum(len(m.content) for m in self.messages[1:]) > self.budget

    def _same_task(self, s: Situation) -> bool:
        """还是同一件事：小结接着用。"""
        if self.last is None:
            return False
        done = self.last.done
        return s.task == self.last.task and s.done[:len(done)] == done

    def prompt(self, s: Situation) -> list[Message]:
        if self._fresh(s):
            if not self._same_task(s):
                self.summary = Summary()
            self.summary = compacted(self.summary, s.task, s.done, self.budget, self.write)
            self.messages = [Message("system", static_system(s)), Message("user", first_message(s, self.summary))]
        elif self.messages[-1].role in ("assistant", "tool") or s != self.last:
            # 上一条是模型的回答（或程序回它的结果）：这一步的情况接在后面。没问成又再问、情况也没变：原样再发
            last, prev = self.messages[-1], self.last
            assert prev is not None  # _fresh 已经排除
            text = update(prev, s)
            self.messages.append(Message("tool", text, call_id=last.call_id) if last.tool_call is not None
                                 else Message("user", text))
        self.last = s
        return list(self.messages)

    def add(self, message: Message) -> None:
        """这一问里补的一句（催它别想太久、格式读不懂）：也留在历史里，后面接着用缓存。"""
        self.messages.append(message)

    def _call(self, raw: dict) -> Message:
        self.calls += 1
        args = {k: raw[k] for k in DECISION_KEYS if raw.get(k) not in (None, "", [], ())}
        args.update(raw.get("args") or {})
        return Message("assistant", "", tool_call=(str(raw.get("tool") or ""), args), call_id=f"call_{self.calls}")

    def answered(self, raw: dict) -> None:
        """模型这一步的决定（过了检查）：记成一次工具调用，结果在下一问的 tool 消息里。"""
        self.messages.append(self._call(raw))

    def refused(self, raw: dict, why: str) -> None:
        """模型的回答没过检查：记下这次调用和退回的原因，它接着重新决定。"""
        call = self._call(raw)
        self.messages += [call, Message("tool", f"这个回答不能执行：{why}。重新决定。", call_id=call.call_id)]
