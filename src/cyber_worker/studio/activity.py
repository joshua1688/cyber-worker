"""做过的每件事：助手的任务和工作流的每次运行合成一份，审计页、反馈和助手查「没做成的事」都从这里读。

助手做事时跑的工作流是那件事里的一步，不另算一件；你自己点的、定时跑的才单独一条。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from cyber_worker.studio.task_log import TaskLog
from cyber_worker.studio.workflow_log import WorkflowLog, is_workflow, workflow_run_id


class Activity:
    def __init__(self, st) -> None:
        self.st = st
        self.tasks, self.workflows = TaskLog(Path(st.user_data)), WorkflowLog(st)

    def days(self) -> list[dict]:
        """有记录的日子，新的在前：几件、几件没做成。"""
        total: dict[str, dict] = {}
        for d in (*self.tasks.days(), *self.workflows.days()):
            had = total.setdefault(d["day"], {"day": d["day"], "runs": 0, "bad": 0})
            had["runs"] += d["runs"]
            had["bad"] += d["bad"]
        owned = self.st.app.audit.task_runs()
        known = self.tasks.ids() if owned else set()
        for r in owned:
            if r["task"] in known and r["day"] in total:
                total[r["day"]]["runs"] -= 1
                total[r["day"]]["bad"] -= r["bad"]
        return sorted((d for d in total.values() if d["runs"] > 0), key=lambda d: d["day"], reverse=True)

    def day(self, day: str) -> list[dict]:
        runs = self.workflows.day(day)
        if runs:
            # 跨过半夜做完的事记在第二天。那件事没留下记录（程序中途退了）：工作流照旧单独列，不会两边都没有
            known = self.tasks.ids(day, (date.fromisoformat(day) + timedelta(days=1)).isoformat())
            inside = {r["run_id"] for r in self.st.app.audit.task_runs() if r["task"] in known}
            runs = [r for r in runs if workflow_run_id(r["id"]) not in inside]
        return sorted((*self.tasks.day(day), *runs), key=lambda r: r["at"], reverse=True)

    def detail(self, tid: str) -> dict:
        """一件事。inner：它跑过的工作流，after 是排在第几步后面（-1 = 最前面），listed 是那一步已经写着用了这个工作流。"""
        if is_workflow(tid):
            return self.workflows.detail(tid)
        d = self.tasks.detail(tid)
        run, start, _, ats = self.tasks.span(tid)
        d["inner"] = [self._inner(r["run_id"], d["steps"], start, ats)
                      for r in self.st.app.audit.task_runs() if run and r["task"] == run]
        return d

    def _inner(self, run_id: str, steps: list[dict], start: datetime, ats: list[float | None]) -> dict:
        got = self.workflows.detail(self.workflows.task_id(run_id))
        sec = (datetime.fromisoformat(got["at"]) - start).total_seconds()
        before = [i for i, at in enumerate(ats) if at is not None and at <= sec]
        name = f"工作流「{got['title'].removesuffix('（空跑）')}」"
        # 模型挑的：那一步写着工作流的名字。点名跑的不经过模型，任务里没有这一步，按时间排
        named = [i for i, s in enumerate(steps) if name in s["did"]]
        near = before[-1] if before else -1
        after = min(named, key=lambda i: abs(i - near)) if named else near
        return {"after": after, "listed": bool(named), "id": got["id"], "title": got["title"], "status": got["status"],
                "sec": got["sec"], "workflow": got["workflow"], "steps": got["steps"]}

    def link_old_runs(self) -> int:
        """以前的运行没记是哪件事跑的：时间落在一件事里面、那件事的聊天记录里也写着用了这个工作流，才算它的。只对一次。"""
        linked = 0
        for r in self.st.app.audit.unlinked_runs():
            during = self.tasks.running_at(datetime.fromisoformat(r["at"]))
            used = self._used(r["workflow"]) if during else set()
            owners = [t for t in during if t in used]
            self.st.app.audit.link(r["run_id"], owners[0] if len(owners) == 1 else "")
            linked += len(owners) == 1
        return linked

    def _used(self, workflow: str) -> set[str]:
        """聊天记录里写着用了这个工作流的事。"""
        name, out = f"工作流「{workflow}」", set()
        chats = self.st.app.transcript
        for e in () if chats is None else chats.containing(json.dumps(name, ensure_ascii=False)[1:-1]):
            run = json.loads(e.data).get("run") or {}
            if any(name in str(s.get("name") or "") for s in run.get("steps") or []):
                out.add(str(run.get("id")))
        return out
