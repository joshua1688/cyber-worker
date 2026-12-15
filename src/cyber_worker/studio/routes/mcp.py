"""设置 › MCP：接上的服务器、它们的工具和状态，常用清单。加、删、开关、重试走命令（studio/commands/mcp.py）。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from cyber_worker.infra.mcp import catalog

router = APIRouter(prefix="/api/mcp")


def payload(app) -> dict:
    hub = app.mcp
    return {"servers": hub.status() if hub is not None else [],
            "catalog": [catalog.as_dict(e) for e in catalog.CATALOG]}


@router.get("")
def get_mcp(request: Request) -> dict:
    return payload(request.app.state.studio.app)
