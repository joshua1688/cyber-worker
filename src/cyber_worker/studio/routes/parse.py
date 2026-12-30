"""设置 › 解析服务：公开视频解析地址的列表（user_data/parse_services.json）和逐个检测连没连上。

列表的增删改整张替换（PUT）；检测一个地址（POST /check）只连解析地址本身，回毫秒数。
「上次解出」的清晰度由下载子进程记进同一个文件。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from cyber_worker.automation.media import parse_service
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/parse")
MAX_SERVICES = 50


def _file(request: Request):
    return studio(request).user_data / parse_service.FILE


@router.get("")
def get_services(request: Request):
    return {"services": parse_service.load(_file(request))}


class ServicesPut(BaseModel):
    urls: list[str] = Field(default_factory=list, max_length=MAX_SERVICES)


@router.put("")
def put_services(body: ServicesPut, request: Request):
    try:
        rows = parse_service.save(_file(request), body.urls)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"services": rows}


class CheckBody(BaseModel):
    url: str = Field(max_length=parse_service.URL_MAX)


@router.post("/check")
def check(body: CheckBody):
    return parse_service.check(body.url)
