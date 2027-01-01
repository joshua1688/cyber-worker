"""工作流的运行记录按任务的样子读出来：跑一次就是一件事，字段和 task_log.TaskLog 一样，审计页只用一套列表和详情。"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime
from itertools import pairwise
from pathlib import Path

from cyber_worker.automation.audit.reporter import outcome
from cyber_worker.automation.audit.reviewer import suspicion
from cyber_worker.engine.issue_report import FAILED, STOPPED
from cyber_worker.studio.task_log import DONE, cause

UNSURE = 0.3  # 做成了、但可疑度到这个数：标出来请用户看一眼画面
_ID = re.compile(r"(\d{4}-\d{2}-\d{2})-f(\w+)")
_CODE = re.compile(r"^(?:[A-Za-z_][\w.]*:\s+)?(?:[sd]\d+\s+)?")  # 原因开头的异常名、步骤编号，不给用户看
_ACTIONS = {"start": "开始前检查", "calibrate": "找窗口", "click": "点一下", "type": "输入文字", "key": "按键", "scroll": "滚动",
            "wait": "等待", "drag": "拖动", "hover": "把鼠标停一会儿", "wait_page": "等画面出现",
            "read": "看有没有新内容", "if": "看画面做判断", "end": "结束"}
_FOUND = re.compile(r"按文字找到(「.*?」)")


def workflow_task_id(at: str, run_id: str) -> str:
    return f"{at[:10]}-f{run_id}"


def is_workflow(tid: str) -> bool:
    return _ID.fullmatch(tid) is not None


def workflow_run_id(tid: str) -> str:
    m = _ID.fullmatch(tid)
    return m[2] if m else ""


def _did(e: dict) -> str:
    """以前的记录没记这一步做什么：按动作说个大概，按文字找的带上那段字。"""
    if e.get("label"):
        return e["label"]
    found = _FOUND.search(e["detail"] or "")
    return f"点{found[1]}" if found and e["action"] == "click" else _ACTIONS.get(e["action"], "做一步")


def _is_bad(e: dict) -> bool:
    return outcome(e) in ("failed", "aborted")


class WorkflowLog:
    def __init__(self, st) -> None:
        self.st = st

    def days(self) -> list[dict]:
        app = self.st.app
        return app.audit.day_summary(limit=app.config.audit.keep_days + 1)

    def day(self, day: str) -> list[dict]:
        """这一天的每次运行，新的在前。跨过半夜的算在开始那天。"""
        runs: dict[str, list[dict]] = {}
        for e in reversed(self.st.app.audit.entries(day=date.fromisoformat(day), limit=None)):
            runs.setdefault(e["run_id"], []).append(e)
        apps = self.st.audit_apps() if runs else None
        rows = [self._row(self._entries(run_id), apps) for run_id in runs]
        rows = sorted((r for r in rows if r["at"][:10] == day), key=lambda r: r["at"], reverse=True)
        same = Counter(r["cause"] for r in rows if r["cause"])
        return [{**r, "times": same.get(r["cause"], 1)} for r in rows]

    def task_id(self, run_id: str) -> str:
        return workflow_task_id(self._entries(run_id)[0]["at"], run_id)

    def _entries(self, run_id: str) -> list[dict]:
        return [dict(e) for e in self.st.app.audit.run(run_id)]

    @staticmethod
    def _row(es: list[dict], apps) -> dict:
        titles, ids, owners = apps
        first, bad = es[0], next((e for e in es if _is_bad(e)), None)
        halted = bad or next((e for e in es if outcome(e) == "cancelled"), None)
        platform = first["platform"] or owners.get(first["workflow"])
        status = FAILED if bad else STOPPED if halted else DONE
        reason = _CODE.sub("", halted["detail"] or "", count=1) if halted else ""
        of_app = f"「{titles.get(platform, platform)}」里的" if platform else ""
        dry = bool(first["dry_run"])
        same = f"{platform}|{first['workflow']}|{dry}|{bad['step_id']}|{cause(reason)}" if bad else ""
        return {"id": workflow_task_id(first["at"], first["run_id"]), "at": first["at"], "status": status,
                "title": first["workflow"] + ("（空跑）" if dry else ""),
                "text": f"{'空跑' if dry else '运行'}{of_app}工作流「{first['workflow']}」",
                "sec": _between(first["at"], es[-1]["at"]), "reason": reason, "hint": "", "cause": same,
                "workflow": {"id": ids.get((platform, first["workflow"])), "step": halted["step_id"] if halted else "",
                         "detail": halted["detail"] if halted else ""}}

    def detail(self, tid: str) -> dict:
        """一次运行：列表上那几样，加上每一步、停在哪一步、有没有当时的画面、程序拿不拿得准。"""
        m = _ID.fullmatch(tid)
        es = self._entries(m[2]) if m else []
        if not es:
            raise KeyError(tid)
        took = [0, *(_between(a["at"], b["at"]) for a, b in pairwise(es))]
        shown = self._shown(es)
        steps = [{"did": _did(e), "ok": outcome(e) in ("ok", "skipped"), "sec": took[i], "t": None, "window": None,
                  "pic": self._picture(e) is not None, "step": e["step_id"], "detail": e["detail"] or "",
                  "status": e["status"], "unsure": suspicion(e) >= UNSURE and not _is_bad(e)} for i, e in shown]
        stop = next((n for n, (_, e) in enumerate(shown) if _is_bad(e)), len(steps) - 1)
        row = self._row(es, self.st.audit_apps())
        times = next((r["times"] for r in self.day(row["at"][:10]) if r["id"] == row["id"]), 1)
        return {**row, "times": times, "answer": "", "steps": steps, "stop": stop, "video": "", "frame": "", "crash": ""}

    @staticmethod
    def _shown(es: list[dict]) -> Iterable[tuple[int, dict]]:
        """等待不碰窗口、没有画面，不列；停在等待里的那一次才列。"""
        return [(i, e) for i, e in enumerate(es) if e["action"] != "wait" or outcome(e) != "ok"] or list(enumerate(es))

    def _picture(self, e: dict) -> Path | None:
        if not e["screenshot"]:
            return None
        path = Path(e["screenshot"]).resolve()
        return path if path.is_file() and path.is_relative_to(Path(self.st.user_data).resolve()) else None

    def picture(self, tid: str, step: int) -> Path | None:
        """第 step 步的画面；没有是 None。"""
        m = _ID.fullmatch(tid)
        es = self._entries(m[2]) if m else []
        if not es:
            raise KeyError(tid)
        shown = list(self._shown(es))
        return self._picture(shown[step][1]) if 0 <= step < len(shown) else None


def _between(start: str, end: str) -> int:
    return max(0, round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()))
