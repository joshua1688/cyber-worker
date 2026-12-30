"""capture_desktop：截用户自己的桌面（全屏 / 一个窗口 / 其中一块），原地截，不搬窗口、不动鼠标、不开直播窗。

area：screen 一整块屏；window 一个窗口（写了 program 就是那个程序的；没写就是助手这件事里
正在操作的那个，没在操作就是用户眼前最前面的）。
写了 look 就在截到的画面上框出那一块（看图的模型框，程序贴边），只存那一块。能不能截在规划器的规矩里（用户说过才行）。
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.shot_cue import Box, ShotCue, click_only
from cyber_worker.automation.agent.tools.look import label_of
from cyber_worker.automation.agent.tools.screenshot import CAPTURED, MIN_SIDE, keep_words, png, read_words, snap
from cyber_worker.automation.agent.tools.shot_delivery import deliver
from cyber_worker.automation.agent.tools.shot_fit import cut, fit_box
from cyber_worker.automation.media import captures

WHOLE: Box = (0.0, 0.0, 1.0, 1.0)  # 整个窗口
DELAY_MAX = 60  # 最多等多少秒再截


def backend():
    """这台电脑怎么截桌面：screen(第几块) / window(程序, 标题) / front()，都回（PNG, 名字, 说明）。"""
    if sys.platform == "darwin":
        from cyber_worker.automation.io.mac import desktop_shot
        return desktop_shot
    if sys.platform == "win32":
        from cyber_worker.automation.io import windows_desktop_shot
        return windows_desktop_shot
    raise LiveError("这台电脑上还不能截桌面")


class DesktopShotTools:
    """LiveRunner 的一部分（mixin）：截用户的桌面。"""
    capture_dir: Path | None
    locate: Callable[[bytes, str], tuple[float, float, float, float] | None] | None
    clipboard_image: Callable[[bytes], None] | None = None  # 把一张 PNG 放进剪贴板（工作室接上）
    _sleep: Callable[[float], None]
    _check: Callable[[], None]
    _begin: Callable[..., Any]
    _touch: Callable[[], None]
    _allow_glance: Callable[[str], None]
    _op: Callable[..., None]

    def _capture_desktop(self, run, d, driver=None) -> str:
        a = d.args
        look, program = str(a.get("look") or "").strip(), str(a.get("program") or "").strip()
        screen = a.get("area") == "screen"
        # 这件事里操作过了：「这个窗口」就是它
        own = driver if driver is not None and not screen and not program and run.steps else None
        what = "全屏" if screen else program or ("正在操作的窗口" if own is not None else "最前面的窗口")
        label = label_of(look) if look else what
        step = self._begin(run, f"截图「{label}」", d.think)
        cue = ShotCue(run, self._op, own) if own is not None else None
        try:
            for _ in range(round(min(DELAY_MAX, float(a.get("delay") or 0)) * 2)):
                self._check()
                self._sleep(0.5)
            if cue is not None and own is not None:
                if not look:
                    cue.frame(WHOLE)
                data, name, note = png(own.capture()), own.app_name(), "。截的是你正在操作的窗口；要用户自己的窗口就写 program"
            elif screen:
                data, name, note = backend().screen(int(a.get("display") or 0))
            elif program:
                data, name, note = backend().window(program, str(a.get("window") or ""))
                self._allow_glance(program)
            else:
                data, name, note = backend().front()
            root, origin, box = Path(self.capture_dir or "user_data/captures"), None, None
            if look:
                data, origin, box = self._cut_out(data, look, label)
            rel = captures.save(root, data, ".png", "capture", where=" · ".join(dict.fromkeys(x for x in (name, label) if x)),
                                origin=origin, box=box)
            if cue is not None:
                cue.shutter((box[0], box[1], box[0] + box[2], box[1] + box[3]) if box else WHOLE)
            else:
                click_only(run, self._op)
            size = captures.meta(root, rel)
            sent = deliver(root, rel, a, label, self.clipboard_image)
        except (LiveError, OSError, captures.CaptureError) as e:
            if cue is not None:
                cue.cancel()
            step.failed, step.think = True, str(e)
            return f"{CAPTURED}{label}」失败：{e}"
        return (f"{CAPTURED}{label}」（{name}）：截图编号 {rel}（{size.get('w')}×{size.get('h')}）{sent}{note}。"
                f"要给用户看就用 show 的图 {{\"capture\": \"{rel}\"}}，不要再截一遍")

    def _cut_out(self, data: bytes, look: str, label: str) -> tuple[bytes, bytes, list[float]]:
        """在整张上框出要的那块：回（那一块, 整张, 框）。"""
        if self.locate is None:
            raise LiveError("这里不能按样子找东西")
        box = self.locate(data, look)
        self._touch()
        if box is None:
            raise LiveError(f"画面上没找到「{label}」")
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise LiveError("截到的画面打不开")
        box = keep_words(img.shape, snap(img, box), read_words(self, img))
        box = fit_box(img, box, 1.0)
        part = cut(img, box)
        if min(part.shape[:2]) < MIN_SIDE:
            raise LiveError("框出来的太小，没截对")
        return png(part), data, [box[0], box[1], box[2] - box[0], box[3] - box[1]]


@tool("capture_desktop")
def _do_capture_desktop(rt, c: Turn) -> None:
    c.done.append(rt._capture_desktop(c.run, c.d, c.driver))
