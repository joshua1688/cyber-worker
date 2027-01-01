"""桌面应用（studio/cover/desktop.swift）要的一份现状：角色、在做什么、今日小任务、开关、新通知。外壳隔一会儿来取一次。"""

from __future__ import annotations

import shutil
import time

from fastapi import APIRouter, Request

from cyber_worker.studio import factory_reset
from cyber_worker.studio.routes import settings
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/desktop")

SETTINGS = ("theme", "open_browser", "update_check", "desktop_login", "desktop_notify", "desktop_menubar", "version", "update",
            "quiet_now")


def _run(live) -> dict | None:
    """正看着的那件事：在做什么、做了几秒、到百分之几；没在做 = None。"""
    run = live.state() if live is not None else None
    if not run or run.get("status") not in ("running", "waiting"):
        return None
    progress = run.get("progress") or {}
    return {"id": run.get("id"), "title": run.get("objective") or "", "waiting": run["status"] == "waiting",
            "task": bool(run.get("task")), "sec": run.get("sec") or 0, "pct": progress.get("pct")}


def phone(st) -> dict:
    """手机、平板能不能用。state：kit 没装组件 / go 正在下 / bad 没下成 / none 没接 / allow 接了还没点允许 / ok 能用了。"""
    kit, watch = st.mobile, st.device_watch
    row: dict = kit.status() if kit is not None else {"state": "no"}
    if row["state"] != "ok" and not shutil.which("scrcpy"):
        if row["state"] == "go":
            return {"state": "go", "pct": round(100 * row["got"] / max(1, row["total"]))}
        return {"state": "bad", "error": row["error"]} if row["state"] == "bad" else {"state": "kit"}
    if watch is not None and watch.label:
        return {"state": "ok", "label": watch.label}
    return {"state": "allow" if watch is not None and watch.waiting else "none"}


@router.get("")
def now(request: Request, after: int = -1, can_reset: bool = False):
    """after：上次取到的通知编号；第一次（-1）不补以前的，只告诉从哪开始。can_reset：来问的是能恢复出厂设置的外壳。"""
    st = studio(request)
    persona = (st.persona.get() if st.persona is not None else None) or {}
    full = settings.payload(st)
    channel, notifier = st.desktop_channel, st.notifier
    model = getattr(st.app.llm, "model", "") or st.app.config.llm.model
    return {
        "name": persona.get("name") or "", "portrait": persona.get("portrait") or "",
        "run": _run(st.live), "busy": bool(st.live and st.live.busy()),
        "daily": st.daily.items() if st.daily is not None else [],
        "phone": phone(st),
        "settings": {k: full[k] for k in SETTINGS}, "model": bool(model),
        "sending": bool(notifier and notifier.sending()),
        "last": channel.now() if channel else 0, "at": time.time(),
        "notices": channel.since(after) if channel and after >= 0 else [],
        "reset": can_reset and st.factory_reset.poll(),
    }


@router.get("/data")
def data(request: Request):
    """恢复出厂设置的确认窗要的：数据一共多大。"""
    return {"bytes": factory_reset.size(studio(request).user_data)}


@router.get("/reset")
def reset_state(request: Request):
    """「正在重置」那一页隔一会儿来问：asked 还没轮到 / none 后台又起来了，说明没重置成。
    做完的那一声（done）由外壳回：那时后台已经停了（desktop.swift 的 tellPage）。"""
    return {"state": "asked" if studio(request).factory_reset.asked else "none"}
