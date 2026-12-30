"""反馈问题（issue feedback）：一件没做成的事 → 抹好隐私的报告、打了码的画面、填好的 GitHub 页面。

软件里不存 GitHub 账号，也不替人提交：打开填好的页面，由用户自己点。
"""
from __future__ import annotations

import ipaddress
import json
import platform
import subprocess
import sys
import tempfile
import urllib.request
from contextlib import suppress
from functools import cache
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cyber_worker.automation import page_paste, run_trace
from cyber_worker.engine import issue_report
from cyber_worker.studio.activity import Activity
from cyber_worker.studio.task_log import FRAMES, TaskLog
from cyber_worker.studio.updates import REPO
from cyber_worker.studio.workflow_log import WorkflowLog, is_workflow

TEMPLATE = "problem.yml"  # .github/ISSUE_TEMPLATE/ 里的反馈表；项编号和 issue_report.FIELDS 一致
ISSUE_PAGE = f"https://github.com/{REPO}/issues/new"
PASTE_YOURSELF = "点到内容最下面，自己粘贴一下"
TEMPLATE_URL = f"https://raw.githubusercontent.com/{REPO}/main/.github/ISSUE_TEMPLATE/{TEMPLATE}"
LOOKUP_TIMEOUT = 3
GROUP_URL = f"https://raw.githubusercontent.com/{REPO}/main/.github/feedback-group.json"  # 交流群写在仓库里：换群不用发新版本
# 仓库里还没写、查不到时用的。TODO 发布前换成真的群号和加群链接：现在是占位，链接只到 QQ 加群的首页，不会进到别人的群
GROUP_DEFAULT = {"app": "QQ", "number": "123456", "url": "https://qm.qq.com/"}
SHOT_WIDTH = 1920  # 录像原来的宽：手机只占五分之一，再缩就看不清了
GRAB_TIMEOUT = 40


def on_this_network(base_url: str) -> bool:
    """模型在本机或者自家局域网：没抹过的字只能给它看，不发给云端。"""
    host = urlsplit(base_url).hostname or ""
    if host == "localhost" or host.endswith(".local"):
        return True
    with suppress(ValueError):
        return ipaddress.ip_address(host).is_private
    return False


def system_name() -> str:
    if sys.platform == "darwin":
        return f"macOS {platform.mac_ver()[0]}"
    return f"{platform.system()} {platform.release()}"


@cache
def build_id() -> str:
    """从源码跑的：哪一次提交（改过没提交的带 -dirty）；装好的程序看版本号就够，是空的。"""
    with suppress(OSError, subprocess.SubprocessError):
        got = subprocess.run(["git", "describe", "--always", "--dirty", "--exclude=*"], cwd=Path(__file__).parent,
                             capture_output=True, text=True, timeout=5, check=False)
        return got.stdout.strip() if got.returncode == 0 else ""
    return ""


def environment(version: str, device: str = "", model: str = "") -> str:
    build = build_id()
    return " · ".join(x for x in (f"赛博打工人 {version}{f'（{build}）' if build else ''}", system_name(), device,
                                  f"模型 {model}" if model else "") if x)


def failure_of(st, tid: str, version: str) -> issue_report.Failure:
    d = Activity(st).detail(tid)
    steps = tuple((s["did"], s["ok"]) for s in d["steps"][:d["stop"] + 1] if s["did"] != run_trace.THOUGHT)
    return issue_report.Failure(d["text"], d["status"], d["reason"] or d["answer"], steps, d["times"], d["crash"],
                                environment(version, d.get("device", ""), d.get("model", "")), d.get("goal", ""),
                                d["at"][:16].replace("T", " "))


def local_llm(st):
    """没打码的字和画面只给这台电脑、局域网里的模型看；用的是外面的服务就是 None。"""
    llm = getattr(st.app, "llm", None)
    return llm if llm is not None and on_this_network(st.app.config.llm.base_url) else None


def report(st, tid: str, version: str) -> dict:
    return issue_report.build(failure_of(st, tid, version), local_llm(st)).as_dict()


def frame(st, tid: str, step: int) -> bytes | None:
    """第 step 步的画面：工作流用那一步存的截图；任务从录像里取（JPEG），录像里没有就用没做成时留的那一帧，都没有是 None。"""
    if is_workflow(tid):
        shot = WorkflowLog(st).picture(tid, step)
        return shot.read_bytes() if shot else None
    log = TaskLog(Path(st.user_data))
    d = log.detail(tid)
    if not 0 <= step < len(d["steps"]) or not d["steps"][step]["pic"]:
        return None
    if d["steps"][step]["t"] is None:
        return (log.runs / FRAMES / d["frame"]).read_bytes()
    with tempfile.TemporaryDirectory() as out:
        cmd = [sys.executable, "-m", "cyber_worker.automation.media.frame_probe", "grab", str(log.recordings / d["video"]), out,
               str(d["steps"][step]["t"]), f"--width={SHOT_WIDTH}"]
        with suppress(subprocess.SubprocessError, OSError):
            subprocess.run(cmd, capture_output=True, timeout=GRAB_TIMEOUT, check=False)
        got = sorted(Path(out).glob("*.jpg"))
        return got[0].read_bytes() if got else None


def _crop(img, window):
    """只留助手正在用的那个窗口：window 是它在画面里的左、上、宽、高（0–1）；没记（以前的记录）就是整张。"""
    if not window:
        return img
    h, w = img.shape[:2]
    x, y, cw, ch = window
    return img[round(y * h):round((y + ch) * h), round(x * w):round((x + cw) * w)]


def masked(st, jpg: bytes, window=None) -> tuple[bytes, bool]:
    """打了码的画面（PNG，浏览器只能复制这一种）、是不是整张抹的。认字用不了、抹不干净就报错，不给只打了一半的。"""
    import cv2
    import numpy as np

    from cyber_worker.studio import feedback_shot
    img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
    ocr = st.app.runner.ocr
    if img is None or ocr is None:
        raise ValueError("截图打不了码，这次先不带截图")
    out, whole = feedback_shot.mask(_crop(img, window), ocr.read, local_llm(st))
    ok, png = cv2.imencode(".png", out)
    if not ok:
        raise ValueError("截图打不了码，这次先不带截图")
    return png.tobytes(), whole


def template(open_url=urllib.request.urlopen) -> str:
    """仓库里已经放了反馈表就用它（分类标签由表加）；没有、查不到就把内容写进正文。"""
    try:
        with open_url(TEMPLATE_URL, timeout=LOOKUP_TIMEOUT) as r:
            return TEMPLATE if r.status == 200 else ""
    except (OSError, ValueError):
        return ""


def group(open_url=urllib.request.urlopen) -> dict | None:
    """交流群：{app: QQ / 微信, number: 群号, url: 加群链接}；仓库里没写、查不到就用 GROUP_DEFAULT；
    写得不对是 None（页面上不出按钮）。"""
    from cyber_worker.studio.qr_svg import qr_svg
    got = GROUP_DEFAULT
    with suppress(OSError, ValueError), open_url(GROUP_URL, timeout=LOOKUP_TIMEOUT) as r:
        got = json.loads(r.read())
    try:
        app, url, number = str(got["app"]), str(got["url"]), str(got.get("number") or "")
    except (KeyError, TypeError, AttributeError):
        return None
    if app not in ("QQ", "微信") or not url.startswith("https://"):
        return None
    return {"app": app, "number": number if number.isdigit() else "", "svg": qr_svg(url),
            "join": url if app == "QQ" else ""}  # QQ 的加群链接在电脑上能拉起 QQ；微信群只能扫码


def github_link(title: str, fields: dict[str, str], picture: bool = False, waiting: bool = False) -> tuple[str, bool]:
    """填好的新建页面地址；仓库里有没有反馈表（截图该贴在哪要看它）。waiting：程序会替用户贴截图，先写上占位的一行。"""
    form = template()
    return issue_report.link(REPO, title, fields, form, picture, waiting), bool(form)


PASTED = {page_paste.DONE: "截图贴好了，看一眼再点提交",
          page_paste.NO_PAGE: "等了两分钟没等到填内容的页面，截图没贴。回来重新点一次「去 GitHub 提交」",
          page_paste.CHANGED: "你又复制了别的，截图没贴。回来重新点一次「去 GitHub 提交」",
          page_paste.BUSY: f"有别的事正在用键盘鼠标，截图没贴。{PASTE_YOURSELF}",
          page_paste.REMOVED: "你删掉了放截图的那一行，这次就不带截图了",
          page_paste.FAILED: f"截图没贴上。{PASTE_YOURSELF}，把「正在上传截图」那行删掉"}


def filled_lines(url: str) -> list[str]:
    """填进正文框的内容（小标题每份都有，不算）：贴的时候认是不是这一份。"""
    body = parse_qs(urlsplit(url).query).get("body", [""])[0]
    return [x for line in body.splitlines() if (x := line.strip()) and not x.startswith("#") and x != issue_report.WAITING]


def paste_picture(app, mark: int, form: bool, lines: list[str]) -> str:
    """把剪贴板里打好码的截图贴进刚打开的页面，不提交。返回给用户看的话。"""
    target = page_paste.Target(ISSUE_PAGE, issue_report.WAITING, "" if form else issue_report.PICTURE, tuple(lines))
    return PASTED[page_paste.paste_picture(app.page_form, app.executor, target, mark)]
