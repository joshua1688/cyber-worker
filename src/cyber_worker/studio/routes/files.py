"""「下载的文件」卡片上的按钮：打开、在文件夹中显示、打开「下载」文件夹、停下、再试一次、看现在的进度。
一行的 id：浏览器下的是浏览器给的编号，助手下的视频是「v-」+ 视频页下载队列里的编号，抓取清单的表格是「l-」开头。"""
from __future__ import annotations

import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from cyber_worker.automation import live
from cyber_worker.automation.io import mac_live
from cyber_worker.studio.routes.recordings import open_default, reveal
from cyber_worker.studio.routes.videos import queue_for

router = APIRouter(prefix="/api/files")
RETRY_WAIT = 15  # 再试一次：等浏览器开始下最多多久


def _inbox(request: Request):
    inbox = getattr(request.app.state.studio.live, "inbox", None)
    if inbox is None:
        raise HTTPException(404, "这里没有助手浏览器的下载")
    return inbox


def _video(request: Request, key: str):
    item = next((i for i in queue_for(request.app.state.studio).items if i.id == key), None)
    if item is None:
        raise HTTPException(404, "找不到这个下载了（工作室重启过）")
    return item


def row_of(request: Request, key: str) -> dict:
    """这一行现在的样子。"""
    if key.startswith("l-"):  # 抓取清单存的表格
        row = request.app.state.studio.live.list_file(key)
        if row is None:
            raise HTTPException(404, "表格不在了，可能已经挪走或删掉")
        return row
    if key.startswith("v-"):
        return live.video_row(_video(request, key[2:]))
    inbox = _inbox(request)
    inbox.poll()
    item = inbox.get(key)
    if item is None:
        raise HTTPException(404, "找不到这个下载了（工作室重启过）")
    return live.file_row(item)


def _path(request: Request, key: str) -> Path:
    path = Path(row_of(request, key).get("path") or "")
    if not path.name or not path.exists():
        raise HTTPException(404, "文件不在了，可能已经挪走或删掉")
    return path


@router.get("/{key}")
def get_row(request: Request, key: str):
    return row_of(request, key)


@router.post("/{key}/open")
def open_file(request: Request, key: str):
    open_default(_path(request, key))
    return {"ok": True}


@router.post("/{key}/reveal")
def reveal_file(request: Request, key: str):
    reveal(_path(request, key))
    return {"ok": True}


@router.post("/folder")
def open_folder(request: Request):
    folder = _inbox(request).downloads
    folder.mkdir(parents=True, exist_ok=True)
    reveal(folder)
    return {"ok": True}


@router.post("/{key}/stop")
def stop(request: Request, key: str):
    if key.startswith("v-"):
        queue_for(request.app.state.studio).stop(key[2:])
    else:
        mac_live.tell_browser(f"cwbrowser://download-stop?id={key}")
    return {"ok": True}


@router.post("/{key}/retry")
async def retry(request: Request, key: str):
    """再下一次，返回新的那一行（编号变了）。"""
    if key.startswith("v-"):
        old = _video(request, key[2:])
        return live.video_row(queue_for(request.app.state.studio).follow(old.url, by="assistant"))
    inbox = _inbox(request)
    old = inbox.get(key)
    if old is None or not old.url:
        raise HTTPException(404, "找不到这个下载了（工作室重启过）")
    at = time.time()
    mac_live.tell_browser(f"cwbrowser://download?url={mac_live.urllib.parse.quote(old.url, safe='')}")

    def wait():
        until = time.monotonic() + RETRY_WAIT
        while time.monotonic() < until:
            inbox.poll()
            new = [i for i in inbox.since(at - 1) if i.url == old.url and i.id != key]
            if new:
                return live.file_row(new[0])
            time.sleep(0.3)
        return None

    row = await run_in_threadpool(wait)
    if row is None:
        raise HTTPException(504, "等了一会儿还没开始下载，网站可能没响应，过一会儿再试")
    return row
