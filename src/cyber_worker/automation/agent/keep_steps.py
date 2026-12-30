"""做完以后自动存工作流：判断办没办成、哪几步值得存都要问模型，放在交差以后做，不让用户等着看答案。

锚点要对着当时的画面取，所以交差那一刻先取好；其余的等空闲时在后台做。
"""
from __future__ import annotations

from contextlib import suppress
from typing import Any

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.context import TaskState
from cyber_worker.automation.agent.state import Run
from cyber_worker.automation.agent.tools.workflows import uses

DONE = ("done", "unknown")  # 判不了的不算没办成


def after_task(rt: Any, run: Run, st: TaskState, goal: str, answer: str) -> None:
    """登记到这件事收尾之后：办成了、又有值得存的步骤就存成工作流，编号补到这件事上。"""
    rec, variables, name, log = st.rec, dict(st.variables), st.building, tuple(st.done)
    steps = rec.fixed(variables, said=goal)
    if not steps:
        return
    try:
        anchor = rec.anchor(st.driver)
    except (LiveError, ValueError, OSError):
        return

    def keep() -> None:
        if rt._judge and rt._ask_aside(rt._judge, goal, answer) not in DONE:
            return
        picked = rt._ask_aside(rt._tidy, goal, [s.label for s in steps], log) if rt._tidy else range(1, len(steps) + 1)
        kept = [steps[i - 1] for i in picked or []]
        if not kept:
            return
        with suppress(LiveError, ValueError, OSError):  # 没存上不影响这件事
            saved = rt._library.save_built(name, rec.app, rec.geo, rec.reference, anchor, kept,
                                           variables=tuple(v for v in variables if uses(kept, v)), description=st.description)
            rt.link_workflow(run, saved)

    run.at_end.append(lambda: rt._background("live-keep-steps", keep))
