"""自动运行（监控）：「监控」步骤下面的自动运行存在工作流文件里，跟着工作流一起保存；这里只管它跑起来以后的事：
每次读到了什么（编辑器「运行」页）、现在读一次、取消这次、正在盯几个和全部暂停。
盯着、对齐归 engine/monitor，哪些工作流在自动运行归 adapters/monitors；这里只展示和提交。"""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.adapters.monitors import all_specs, parse_key, watchable, workflow_specs
from cyber_worker.automation.schema import Workflow
from cyber_worker.config import save_value
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/monitors")


def _loop(st):
    if st.app.monitor is None:
        raise HTTPException(503, "自动运行没有启动")
    return st.app.monitor


def _specs(st, path: Path, workflow: Workflow):
    return workflow_specs(path.parent.parent.name, path.stem, workflow)


def auto_summary(st, path: Path, workflow: Workflow, today: date) -> dict | None:
    """应用页卡片上要的：开没开、怎么跑、最近一次、今天新了几条、最新一条、在等 / 在读。没开自动运行是 None。"""
    if workflow.auto is None or not watchable(workflow):
        return None
    loop = st.app.monitor
    keys = [m.key for m in _specs(st, path, workflow)]
    runs = sorted((r for k in keys for r in loop.store.runs(k, 50)), key=lambda r: r.at, reverse=True) if loop else []
    last = runs[0] if runs else None
    a = workflow.auto
    return {
        "on": a.on, "when": a.when, "every_minutes": a.every_minutes, "targets": a.targets if a.var else [],
        "status": "paused" if not a.on else "error" if last is not None and not last.ok else "watching",
        "latest": next((p.line() for r in runs if r.ok for p in reversed(r.new)), ""),
        "today_new": sum(len(r.new) for r in runs if r.ok and r.at[:10] == today.isoformat()),
        "last": last and {"at": last.at, "ok": last.ok, "reason": last.reason, "new": len(last.new)},
        "state": next((s for k in keys if loop and (s := loop.states.get(k))), None),
    }


@router.get("/status")
def status(request: Request):
    """顶部的小眼睛、应用页的「全部暂停」：开着自动运行的有几个（一个群算一个）、是不是全部暂停了。"""
    st = studio(request)
    return {"watching": sum(not m.paused for m in all_specs(st.root)),
            "paused": bool(st.app.monitor and st.app.monitor.paused)}


class Paused(BaseModel):
    paused: bool


@router.put("/status")
def set_paused(body: Paused, request: Request):
    """全部暂停 / 继续：写进 config.toml，重启 studio 也记得。"""
    st = studio(request)
    _loop(st).paused = body.paused
    st.app.config.monitor.paused = body.paused
    if st.app.config_path:
        save_value(st.app.config_path, "monitor", "paused", body.paused)
    return status(request)


def _workflow(st, workflow_id: str) -> tuple[Path, Workflow]:
    path = st.workflow_path(workflow_id)
    if not path.exists():
        raise HTTPException(404, "这个工作流已经不在了：回到应用页看看")
    return path, Workflow.load(path)


@router.get("/workflow/{workflow_id:path}")
def workflow_runs(workflow_id: str, request: Request):
    """编辑器「运行」页：这个工作流（每个群）每次读到了什么、哪些是新的、那次的截图；现在在等 / 在读。"""
    st = studio(request)
    path, workflow = _workflow(st, workflow_id)
    loop = st.app.monitor
    specs = _specs(st, path, workflow)
    runs = []
    for m in specs:
        for r in loop.store.runs(m.key, 30) if loop else []:
            shot = next((e["screenshot"] for e in st.app.audit.run(r.run_id) if e["action"] == "read" and e["screenshot"]),
                        None) if r.run_id else None
            runs.append({"at": r.at, "target": parse_key(m.key)[2], "ok": r.ok, "reason": r.reason, "first": r.first,
                         "gap": r.gap, "matched": r.matched, "new": [p.shown() for p in r.new], "run_id": r.run_id,
                         "screenshot": st.file_url(Path(shot)) if shot else None})
    runs.sort(key=lambda r: r["at"], reverse=True)
    states = {parse_key(m.key)[2] or "": s for m in specs if loop and (s := loop.states.get(m.key))}
    return {"runs": runs[:60], "states": states, "paused_all": bool(loop and loop.paused),
            "summary": auto_summary(st, path, workflow, date.today())}


class Target(BaseModel):
    target: str | None = None  # 只读这一个群；不给 = 每个群都读一次


@router.post("/workflow/{workflow_id:path}/read")
def read_now(workflow_id: str, body: Target, request: Request):
    """现在读一次：后台去读，读完通过 monitor_run 事件推给页面。你自己点的：和「执行」一样只等你停手几秒。"""
    st = studio(request)
    path, workflow = _workflow(st, workflow_id)
    loop = _loop(st)
    specs = [m for m in _specs(st, path, workflow) if body.target in (None, parse_key(m.key)[2])]
    if not specs:
        raise HTTPException(400, "这个工作流还没开自动运行：先选中「监控」这一步，在下面的「自动运行」里打开")

    def go() -> None:
        for m in specs:
            loop.read_now(m, st.run_idle_sec)

    threading.Thread(target=go, name="monitor-read-now", daemon=True).start()
    return {"queued": len(specs)}


@router.post("/workflow/{workflow_id:path}/cancel")
def cancel_read(workflow_id: str, request: Request):
    """取消这次：还在等你停手的不读了（后台自动的，10 分钟内不再自动读）。"""
    st = studio(request)
    path, workflow = _workflow(st, workflow_id)
    done = [d for m in _specs(st, path, workflow) if (d := _loop(st).cancel(m.key)) is not None]
    return {"cancelled": bool(done), "snoozed": "snoozed" in done}
