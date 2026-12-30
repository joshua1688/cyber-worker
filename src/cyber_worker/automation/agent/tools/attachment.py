"""交出去之前核对附件（pre-submit verification）：选进页面、相册里挑中的，是不是要交的那几个文件。

挑文件靠看画面，两张长得像、视频和图片混在一起时会挑错；页面不会报错，只有拿画面和原文件比才知道。
不分是哪个应用、交的是什么：这件事里放进去过文件（to_tablet、choose_file），按发布 / 发送 / 提交之前就比一次。
比不出来（还在上传、画面上看不到附件）不拦。
"""
from __future__ import annotations

import subprocess
from contextlib import suppress
from pathlib import Path

import cv2

from cyber_worker.automation.agent.common import sharp, shot
from cyber_worker.automation.agent.tools import publish
from cyber_worker.automation.agent.tools.clip import grab

VIDEOS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
FRAMES = [0.0, 3.0]    # 视频拿这几秒的画面去比（秒）：封面多半是开头
FILES_MAX = 4          # 一次最多比这么多个文件
SIDE = 768             # 给模型看的图最长边
WRONG_MAX = 2          # 说过这么多次还不对：不再拦，让用户自己看着定
WRONG = ("先没交：页面上选中的附件不是要交的那个。画面上的是{shown}，要交的是{want}。退回去把它去掉、重新选；"
         "选的时候对照每一格是视频还是图片、时长多少，选完看一眼预览再往下走")


def kind_of(path: str) -> str:
    end = Path(path).suffix.lower()
    return "视频" if end in VIDEOS else "图片" if end in IMAGES else ""


def _small(img) -> bytes:
    k = SIDE / max(img.shape[:2])
    return cv2.imencode(".jpg", cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img)[1].tobytes()


def looks_of(path: str) -> list[bytes]:
    """这个文件长什么样：图片就是它自己，视频取开头两帧；看不了的是空的。"""
    kind = kind_of(path)
    with suppress(RuntimeError, OSError, subprocess.TimeoutExpired, cv2.error):
        if kind == "视频":
            return grab(Path(path), FRAMES)
        if kind == "图片" and (img := cv2.imread(path)) is not None:
            return [_small(img)]
    return []


def submits(d, seen) -> bool:
    """这一步是不是要交出去：问用户发不发，或者直接按发布。"""
    if publish.wanted(d.args.get("options") or []):
        return True
    names = dict(seen)
    steps = [(d.tool, d.args)] if d.tool != "steps" else [
        (str(x.get("tool") or ""), x.get("args") or {}) for x in d.args.get("list") or [] if isinstance(x, dict)]
    return any(publish.presses(tool, args, names) for tool, args in steps)


def before_submit(rt, run, d, seen, driver) -> str:
    """要交出去了：附件不对就返回说明（这一步先不做），对的、看不出来的是空的。"""
    files = [f for f in run.attached if kind_of(f)][:FILES_MAX]
    if not files or driver is None or rt.same_files is None or run.wrong_files >= WRONG_MAX or not submits(d, seen):
        return ""
    screen = fine if (fine := sharp(driver)) is not None else shot(driver)
    looks = [(kind_of(f), looks_of(f)) for f in files]
    if screen is None or not all(pics for _, pics in looks):
        return ""
    ok, shown = rt.same_files([(kind, pics[0]) for kind, pics in looks], _small(screen))
    if ok is not False:
        return ""
    run.wrong_files += 1
    want = "、".join(f"{kind}「{Path(f).stem[:24]}」" for f, (kind, _) in zip(files, looks, strict=True))
    return WRONG.format(shown=shown or "别的内容", want=want)
