"""设置 › 智能体：能接的有哪几个、装好没有、各自的设置；聊天里任务卡上的改动退回了没有；
它干活的过程（直播窗里的「终端」）。改东西走命令（commands/agents.py）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/agents")
STATE_WORDS = {"no": "未安装", "installing": "正在安装", "signing": "正在登录", "login": "未登录", "ok": "可用"}


def payload(app) -> dict:
    return {"agents": app.agents.status() if app.agents is not None else []}


@router.get("")
def get_agents(request: Request) -> dict:
    return payload(request.app.state.studio.app)


@router.get("/changes/{key}")
def get_change(key: str, request: Request) -> dict:
    hub = request.app.state.studio.app.agents
    if hub is None or not key.isalnum():
        return {"undone": None, "files": []}
    return {"undone": hub.store.undone(key), "files": hub.store.undone_files(key) or []}


@router.get("/terminal/{log_id}")
def get_terminal(log_id: str, request: Request, since: int = 0) -> dict:
    hub = request.app.state.studio.app.agents
    got = hub.terminal(log_id, since) if hub is not None else None
    if got is None:
        raise HTTPException(404, "这件活的过程没留下来（工作室重启过，或者太久了）")
    return got
