"""执行 / 空跑 / 急停。执行交给全局执行器排队，进度通过 WebSocket 推送。"""

from __future__ import annotations

import logging
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.audit.logger import AuditEntry
from cyber_worker.automation.runner import Cancelled
from cyber_worker.automation.vision.fingerprint import PageBook
from cyber_worker.studio.routes.edit import studio

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


class RunRequest(BaseModel):
    dry_run: bool = True
    variables: dict[str, str] = {}


def entry_json(st, entry: AuditEntry) -> dict:
    data = asdict(entry)
    data["at"] = entry.at.isoformat(timespec="seconds")
    data["status"] = entry.status.value
    data["screenshot_url"] = st.file_url(Path(entry.screenshot)) if entry.screenshot else None
    return data


@router.post("/workflows/{workflow_id:path}/run")
def run(workflow_id: str, body: RunRequest, request: Request):
    st = studio(request)
    if st.recording:
        raise HTTPException(409, "正在录制，先停止录制")
    if name := assistant_run(st, workflow_id, dry_run=body.dry_run, variables=body.variables):
        return {"queued": True, "assistant": name}
    start_run(st, workflow_id, dry_run=body.dry_run, variables=body.variables)
    return {"queued": True}


def assistant_run(st, workflow_id: str, *, dry_run: bool, variables: dict[str, str] | None = None) -> str:
    """从网址开始的工作流在助手的浏览器里做：交给助手跑（它会先打开那个网址），返回工作流名；别的工作流返回空。"""
    workflow = st.load(workflow_id)
    if not (workflow.start_url and workflow.backstage):
        return ""
    if dry_run:
        raise HTTPException(409, "这个工作流在助手的浏览器里做，不用空跑：直接点「执行」，不占你的鼠标键盘")
    values = {k: v for k, v in (variables or {}).items() if k in workflow.variables}
    if missing := workflow.missing_variables(values):
        raise HTTPException(409, f"先在右边「运行」里填变量：{'、'.join(missing)}")
    filled = f"（{'，'.join(f'{k}：{v}' for k, v in values.items())}）" if values else ""
    try:
        st.live.dispatch(f"用工作流「{workflow.name}」做一遍{filled}", workflow.name, values)
    except LiveError as e:
        raise HTTPException(409, f"{e}。{e.hint}" if e.hint else str(e)) from e
    return workflow.name


def hotkey_dry_run(st) -> None:
    """全局快捷键：空跑界面上当前打开的工作流。在快捷键线程里调用，出问题只弹提示，不往外抛。"""
    def tell(text: str) -> None:
        st.hub.publish({"type": "toast", "error": True, "text": text})

    try:
        if not st.current_id:
            return tell("先在页面上打开一个工作流，再按快捷键空跑")
        if st.recording or st.stopping:
            return tell("正在录制，先停止录制再空跑")
        if st.app.executor.busy:
            return tell("正在执行，等这一次跑完再空跑")  # 连按两下也只跑一次
        if st.current_dirty and st.hub.clients:
            # 页面上有没保存的修改：让那个页面自己跑，它会先写回、检查变量，和点「空跑」按钮一样（响铃在它开跑时）
            return st.hub.publish({"type": "dry_run_request", "workflow_id": st.current_id,
                                   "page": st.current_page})
        assistant_run(st, st.current_id, dry_run=True)
        workflow = st.load(st.current_id)
        missing = workflow.missing_variables(st.current_vars)
        if missing:
            return tell(f"先在页面右边「运行」里填变量：{'、'.join(missing)}")
        start_run(st, st.current_id, dry_run=True, variables=st.current_vars)
    except HTTPException as e:
        tell(str(e.detail))
    except Exception as e:
        log.exception("快捷键空跑出错")
        tell(f"空跑时出了意外的错误（{e}）：再按一次试试；还不行就把终端里的报错发给开发者看看")


def start_run(st, workflow_id: str, *, dry_run: bool, variables: dict[str, str]) -> None:
    """交给执行器排队；进度、结果都通过 run_state / run_entry 事件推给界面。
    空跑、执行，按钮、快捷键都走这里：一律响一声，人在目标窗口里也知道开始了。"""
    body = RunRequest(dry_run=dry_run, variables=variables)
    workflow = st.load(workflow_id)
    pages = PageBook.load(workflow.pages_path) if workflow.pages_path else None
    platform = st.workflow_path(workflow_id).parent.parent.name  # <平台>/workflows/<工作流>.yaml

    def job(gate):
        # 执行器在调用 job 之前会先等用户松开鼠标和键盘；能走到这里就是真正开始了
        st.hub.publish({"type": "run_state", "workflow_id": workflow_id, "state": "running",
                        "dry_run": body.dry_run})
        return st.app.runner.run(
            workflow, pages=pages, variables=body.variables, dry_run=body.dry_run, gate=gate, platform=platform,
            observer=lambda e: st.hub.publish({"type": "run_entry", "workflow_id": workflow_id,
                                               "entry": entry_json(st, e)}),
        )

    # 先发「排队」再提交：避免任务立刻开始时「开始」比「排队」先到
    st.hub.publish({"type": "run_state", "workflow_id": workflow_id, "state": "queued",
                    "dry_run": body.dry_run, "idle_sec": st.run_idle_sec})
    if st.app.config.studio.run_chime:
        st.app.chime("start")
    fut = st.app.executor.submit(
        job, resume_after_idle_sec=st.run_idle_sec,
        # 等你停手期间推剩余秒数：界面显示倒计时，你一动就回到满值
        on_wait=lambda remaining: st.hub.publish({"type": "run_wait", "workflow_id": workflow_id,
                                                  "remaining": round(remaining, 2), "total": st.run_idle_sec}),
    )

    def done(f):
        if f.cancelled():
            result = {"status": "cancelled", "reason": "急停（排队中被取消）"}
        elif isinstance(f.exception(), Cancelled):
            result = {"status": "cancelled", "reason": "急停"}
        elif f.exception() is not None:
            result = {"status": "failed", "reason": str(f.exception())}
        else:
            r = f.result()
            result = {"status": r.status.value, "reason": r.reason, "run_id": r.run_id,
                      "steps_done": r.steps_done}
        st.hub.publish({"type": "run_state", "workflow_id": workflow_id, "state": "done", **result})

    fut.add_done_callback(done)


@router.post("/panic")
def panic(request: Request):
    st = studio(request)
    st.live.cancel()  # 急停对直播里的任务也有效
    return {"cancelled_queued": st.app.executor.panic()}


@router.get("/status")
def status(request: Request):
    st = studio(request)
    return {
        "busy": st.app.executor.busy,
        "recording": st.recording.workflow_id if st.recording else None,
        "stopping": st.stopping,  # 正在停止录制、保存步骤
        # 实际生效的键（配置的被占用时会自动换成备选），以及换了的说明
        "panic_hotkey": st.app.hotkeys.effective("panic"),
        "record_hotkey": st.app.hotkeys.effective("record"),
        "dry_run_hotkey": st.app.hotkeys.effective("dry_run"),
        "hotkey_notes": list(st.app.hotkeys.notes.values()),
    }


class Current(BaseModel):
    workflow_id: str | None
    variables: dict[str, str] = {}  # 界面上给这个工作流填的变量
    dirty: bool = False  # 页面上有没保存的修改
    page: str | None = None  # 报告的是哪个页面（标签页）


@router.post("/current")
def set_current(body: Current, request: Request):
    """界面切换工作流、改变量、有了 / 没了未保存的修改时告诉服务端：按录制 / 空跑快捷键时用的就是它。"""
    st = studio(request)
    st.current_id = body.workflow_id
    st.current_vars = body.variables
    st.current_dirty = body.dirty
    st.current_page = body.page
    return {"ok": True}
