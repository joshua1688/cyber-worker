"""做过的每件事：助手的任务和工作流的每次运行合成一份，审计页、反馈和助手查「没做成的事」都从这里读。"""
from __future__ import annotations

from pathlib import Path

from cyber_worker.studio.task_log import TaskLog
from cyber_worker.studio.workflow_log import WorkflowLog, is_workflow


class Activity:
    def __init__(self, st) -> None:
        self.tasks, self.workflows = TaskLog(Path(st.user_data)), WorkflowLog(st)

    def days(self) -> list[dict]:
        """有记录的日子，新的在前：几件、几件没做成。"""
        total: dict[str, dict] = {}
        for d in (*self.tasks.days(), *self.workflows.days()):
            had = total.setdefault(d["day"], {"day": d["day"], "runs": 0, "bad": 0})
            had["runs"] += d["runs"]
            had["bad"] += d["bad"]
        return sorted(total.values(), key=lambda d: d["day"], reverse=True)

    def day(self, day: str) -> list[dict]:
        return sorted((*self.tasks.day(day), *self.workflows.day(day)), key=lambda r: r["at"], reverse=True)

    def detail(self, tid: str) -> dict:
        return (self.workflows if is_workflow(tid) else self.tasks).detail(tid)
