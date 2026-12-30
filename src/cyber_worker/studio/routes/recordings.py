"""录像页接口：列表、视频 / 缩略图、删除、在文件夹中显示、导出分享片段。文件在 user_data/recordings/<日期>/。"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from cyber_worker.automation import run_trace
from cyber_worker.automation.media import captures, watch_stats
from cyber_worker.studio import recording_topics
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/recordings")
SIDECARS = (".json", ".jpg", *run_trace.SIDECARS, watch_stats.SUFFIX)  # 元数据、封面、过程记录、观看数据


def root_of(request: Request) -> Path:
    return studio(request).user_data / "recordings"


def resolve(request: Request, rid: str) -> Path:
    root = root_of(request).resolve()
    path = (root / rid).resolve()
    if path.suffix != ".mp4" or root not in path.parents or not path.exists():
        raise HTTPException(404, "录像不存在，可能已经过期被清理了")
    return path


def _item(root: Path, video: Path) -> dict:
    meta_path = video.with_suffix(".json")
    try:
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    except ValueError:
        meta = {}
    rid = video.relative_to(root).as_posix()
    return {"id": rid, "day": video.parent.name, "game": meta.get("game") or video.stem.split("-")[0],
            "round": meta.get("round"), "title": meta.get("title") or "", "topic": meta.get("topic") or "",
            "score": meta.get("score"), "seconds": meta.get("seconds"),
            "started": meta.get("started"), "reason": meta.get("reason"), "marks": meta.get("marks", []),
            "partial": bool(meta.get("partial")), "height": meta.get("height"), "width": meta.get("width"),
            "thumb": video.with_suffix(".jpg").exists(), "bytes": video.stat().st_size,
            "trace": video.with_suffix(run_trace.TRACE).exists(),
            "watch": watch_stats.summary(watch_stats.file_of(video, recording=True), meta.get("seconds")),
            "path": str(video)}  # 本机文件位置：「自动剪辑」把它交给助手，标题可能本身像一句命令


LIVE_GRACE = 60  # 标着 partial 的录像这么多秒内写过：还在录


def _listed(video: Path) -> bool:
    meta = video.with_suffix(".json")
    if not meta.exists():
        return False
    try:
        partial = json.loads(meta.read_text()).get("partial")
    except ValueError:
        return False
    return not partial or time.time() - video.stat().st_mtime > LIVE_GRACE


@router.get("")
def list_recordings(request: Request):
    root = root_of(request)
    items = []
    if root.is_dir():
        for day in sorted((d for d in root.iterdir() if d.is_dir()), reverse=True):
            # 只列有元数据的；还标着 partial 的：刚写过（正在录）不列，好一阵没写了（中途断掉）列出来，标「没录完」
            items += [_item(root, v) for v in day.glob("*.mp4") if _listed(v)]
    items.sort(key=lambda x: (x["day"], x["started"] or ""), reverse=True)
    rec = studio(request).app.config.recording
    # 游戏局按游戏名；任务录像的 game 是截短的任务名，只当标题用，分组看后台归好的类别（recording_topics）
    games = sorted({x["game"] for x in items if x["round"] is not None})
    return {"items": items, "games": games, "tags": recording_topics.tags(items), "enabled": rec.enabled,
            "max_bytes": int(rec.max_gb * (1 << 30))}  # 超过就从最旧的删（broadcast.retention）


@router.get("/video/{rid:path}")
def video(request: Request, rid: str):
    return FileResponse(resolve(request, rid), media_type="video/mp4")


@router.get("/thumb/{rid:path}")
def thumb(request: Request, rid: str):
    jpg = resolve(request, rid).with_suffix(".jpg")
    if not jpg.exists():
        raise HTTPException(404, "没有缩略图")
    return FileResponse(jpg, media_type="image/jpeg")


@router.get("/trace/{rid:path}")
def trace(request: Request, rid: str):
    """这段录像的过程记录：你的原话、每一步怎么想的、做了什么、用了多久。"""
    got = run_trace.load(resolve(request, rid))
    if got is None:
        raise HTTPException(404, "这段录像没有过程记录（是加上这个功能以前录的）")
    return got


@router.get("/prompts/{rid:path}")
def prompts(request: Request, rid: str, step: int):
    """调试模式记下的：第 step 步发给模型的完整内容和模型原话。"""
    got = run_trace.prompts_of(resolve(request, rid), step)
    if got is None:
        raise HTTPException(404, "这一步没记完整内容：要先在 设置 › 通用 › 开发者 打开「调试模式」，之后录的才有")
    return {"exchanges": got}


@router.delete("/{rid:path}")
def delete(request: Request, rid: str):
    video_path = resolve(request, rid)
    for f in [video_path] + [video_path.with_suffix(s) for s in SIDECARS]:
        f.unlink(missing_ok=True)
    if not any(video_path.parent.iterdir()):
        video_path.parent.rmdir()
    return {"ok": True}


def reveal(path: Path) -> None:
    """在系统文件管理器里显示（macOS 访达、Windows 资源管理器）；目录就直接打开。"""
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)] if path.is_dir() else ["open", "-R", str(path)])
    elif sys.platform == "win32":
        subprocess.Popen(["explorer", str(path)] if path.is_dir() else ["explorer", f"/select,{path}"])
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])


def open_default(path: Path) -> None:
    """用系统给这类文件设的默认程序打开（macOS 一般是「预览」，Windows 一般是「照片」）。"""
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif sys.platform == "win32":
        import os
        os.startfile(str(path))
    else:
        subprocess.Popen(["xdg-open", str(path)])


def downloads_dir() -> Path:
    """用户的「下载」文件夹（同 automation/media/captures.downloads_dir）。"""
    return captures.downloads_dir()


class RevealBody(BaseModel):
    id: str | None = None             # 空 = 打开录像文件夹


@router.post("/reveal")
def reveal_route(request: Request, body: RevealBody):
    if body.id:
        reveal(resolve(request, body.id))
    else:
        root = root_of(request)
        root.mkdir(parents=True, exist_ok=True)
        reveal(root)
    return {"ok": True}


class RevealFileBody(BaseModel):
    path: str


@router.post("/reveal-file")
def reveal_file(request: Request, body: RevealFileBody):
    """导出的文件（只认导出文件夹里的）。"""
    path = Path(body.path).resolve()
    if path.parent != exports_of(request).resolve() or path.suffix != ".mp4" or not path.exists():
        raise HTTPException(404, "导出的文件不在了")
    reveal(path)
    return {"ok": True}


class ExportBody(BaseModel):
    id: str
    clip: Literal["all", "last", "highlight"] = "all"
    height: Literal[1080, 720] = 1080


def exports_of(request: Request) -> Path:
    """分享导出的片段放这里（项目自己的文件夹：不用系统「下载」文件夹的访问权限）。"""
    d = studio(request).user_data / "exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


@router.post("/export")
def export_route(request: Request, body: ExportBody):
    src = resolve(request, body.id)
    tag = {"all": "", "last": "-最后30秒", "highlight": "-精彩时刻"}[body.clip]
    out = exports_of(request)
    dst = out / f"{src.stem}{tag}.mp4"
    n = 2
    while dst.exists():
        dst = out / f"{src.stem}{tag}-{n}.mp4"
        n += 1
    # 在子进程里编码：studio 进程里有 OpenCV，不和 PyAV 同进程加载
    cmd = [sys.executable, "-m", "cyber_worker.automation.broadcast.export", str(src), str(dst), body.clip, str(body.height)]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if done.returncode != 0 or not dst.exists():
        raise HTTPException(500, "导出没成功，再试一次；还不行就换个清晰度")
    return {"path": str(dst), "name": dst.name}
