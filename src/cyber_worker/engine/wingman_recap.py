"""代聊一段聊完后的小结（conversation summary）：聊了什么、对方是什么样的人、有没有要用户接着办的事。"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from pathlib import Path

from cyber_worker.engine import wingman_facts
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

PROMPT = Path(__file__).parent / "prompts" / "wingman_recap.md"
PART_MAX = 160


@dataclass(frozen=True)
class Recap:
    talked: str
    about: str = ""
    todo: str = ""
    facts: list[dict] = field(default_factory=list)  # 她说的关于自己的事（wingman_facts.picked）

    def text(self, who: str) -> str:
        """给用户看的几行。"""
        out = [f"和{who}这一段聊完了", f"聊了：{self.talked}"]
        if self.about:
            out.append(f"{who}这个人：{self.about}")
        out.append(f"要你接着办：{self.todo}" if self.todo else "没有要你接着办的事")
        return "\n".join(out)


def recap(llm: LLM, who: str, lines: list[str], known: str = "", facts: list[dict] | None = None,
          today: datetime.date | None = None, picked: int = 0) -> Recap | None:
    """None = 没总结出来。facts：已经记着的事；today：聊的那天；
    picked：前几句以前挑过了，只从后面的里挑（隔了几天的「明天」会算错日子）。"""
    day = today or datetime.date.today()
    ask = "\n".join([f"对方：{who}", *([f"以前知道的：{known}"] if known else []), *(["已经记着的事："] if facts else []),
                     *(f"{i}. {wingman_facts.shown(f, day)}" for i, f in enumerate(facts or [], 1)),
                     f"日历：{wingman_facts.calendar(day)}", "这段聊天：",
                     *(f"- {x}" for x in lines), "只回 JSON。"])
    raw = ask_json(llm, [Message("system", PROMPT.read_text(encoding="utf-8")), Message("user", ask)], temperature=0.2)
    part = {k: " ".join(str((raw or {}).get(k) or "").split())[:PART_MAX] for k in ("talked", "about", "todo")}
    if not part["talked"]:
        return None
    return Recap(**part, facts=wingman_facts.picked((raw or {}).get("facts"), who, lines[picked:], day))
