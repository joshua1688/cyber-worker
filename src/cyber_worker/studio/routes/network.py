"""抓包记录（「网络」页、导出 HAR）：列表按条件筛、一条的详情和正文、分类的数、导出。只读；清空走命令。"""

from __future__ import annotations

import json
import time
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from cyber_worker.automation.netcap import har, redact
from cyber_worker.automation.netcap.query import from_dict

router = APIRouter(prefix="/api/network")
HAR_MAX = 2000  # 一次最多导出这么多条


def _svc(request: Request):
    svc = request.app.state.studio.app.netcap
    if svc is None:
        raise HTTPException(404, "抓包没开：设置里打开后重启工作室")
    return svc


def _query(request: Request):
    params = dict(request.query_params)
    for k in ("status_from", "status_to", "ms_from", "ms_to", "limit", "since", "until"):
        if k in params:
            try:
                params[k] = float(params[k])  # type: ignore[assignment]
            except ValueError:
                params.pop(k)
    for k in ("case", "regex", "errors"):
        if k in params:
            params[k] = params[k] in ("1", "true")  # type: ignore[assignment]
    return from_dict(params)


@router.get("")
def list_rows(request: Request) -> dict:
    svc = _svc(request)
    rows = [asdict(r) | {"url": redact.url(r.url)} for r in svc.rows(_query(request))]
    return {"running": svc.running, "port": svc.port, "error": svc.error, "dropped": svc.dropped, "rows": rows}


@router.get("/summary")
def summary(request: Request, since: float = 0) -> dict:
    svc = _svc(request)
    return svc.store.summary(since) | {"sessions": svc.store.sessions()}


@router.get("/har")
def export_har(request: Request) -> Response:
    svc = _svc(request)
    q = _query(request)
    q.limit = min(q.limit if "limit" in request.query_params else HAR_MAX, HAR_MAX)
    details = [d for r in svc.rows(q) if (d := svc.store.detail(r.id)) is not None]
    for d in details:
        d["size"] = d.get("size", 0)
    doc = har.to_har(details, svc.store.body, svc.store.request_body)
    name = time.strftime("network-%Y%m%d-%H%M%S.har")
    return Response(json.dumps(doc, ensure_ascii=False), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/{exchange_id}")
def detail(request: Request, exchange_id: str) -> dict:
    svc = _svc(request)
    got = svc.store.detail(exchange_id)
    if got is None:
        raise HTTPException(404, "没有这条记录（可能过期删掉了）")
    got["url"] = redact.url(got["url"])
    got["req_headers"] = redact.headers(got["req_headers"])
    got["resp_headers"] = redact.headers(got["resp_headers"])
    got["items_list"] = svc.store.items(exchange_id=exchange_id, limit=500)
    got["ws"] = [{"t": m.t, "from_client": m.from_client, "opcode": m.opcode, "size": m.size,
                  "text": m.data.decode("utf-8", "replace") if m.opcode == 1 else ""}
                 for m in svc.store.ws_messages(exchange_id, 500)]
    for k in ("body_file", "req_file"):
        got.pop(k, None)
    return got


@router.get("/{exchange_id}/body")
def body(request: Request, exchange_id: str, part: str = "response") -> Response:
    svc = _svc(request)
    got = svc.store.detail(exchange_id)
    data = (svc.store.request_body if part == "request" else svc.store.body)(exchange_id)
    if got is None or data is None:
        raise HTTPException(404, "这条没存正文")
    mime = got["mime"] if part != "request" else "application/octet-stream"
    return Response(data, media_type=mime or "application/octet-stream",
                    headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})
