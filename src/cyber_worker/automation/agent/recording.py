"""模型新建工作流时边做边录：存下来就是应用页上的工作流。"""

from __future__ import annotations

import numpy as np

from cyber_worker.automation.agent.base import (
    Driver,
    LiveError,
    Recorded,
    Rect,
)
from cyber_worker.automation.io.base import CalibrationError, WindowGeometry
from cyber_worker.automation.vision.auto_anchor import pick_stable_region
from cyber_worker.automation.vision.template import find_all

LOOKALIKE = 0.9  # 按钮和窗口里别处像到这个分数，就分不清是哪一个


class Recording:
    """模型新建工作流时走过的每一步。"""

    def __init__(self) -> None:
        self.steps: list[Recorded] = []
        self.geo: WindowGeometry | None = None
        self.reference = None
        self.app = ""
        self.mixed = False  # 这次操作了不止一个程序：工作流只记一个窗口，存下来回放会点错地方
        # 这次有工作流录不下来的动作（当场看画面才定得下来的点 / 拖、做题，描线）：
        # 存下的工作流缺了这几步，回放不了，就不存
        self.unreplayable = False

    def before(self, driver: Driver) -> np.ndarray | None:
        """动作之前的画面。第一次顺便记下窗口：工作流的参考图和尺寸。"""
        try:
            shot = driver.capture()
            if self.geo is None:  # geometry 自己也要截一张，只在第一次要
                self.geo, self.reference, self.app = driver.geometry(), shot, driver.app_name()
            elif driver.app_name() != self.app:
                self.mixed = True
        except (LiveError, CalibrationError):
            return None
        return shot

    def click(self, label: str, shot: np.ndarray, rect: Rect | None, *, by_image: bool = True) -> None:
        if rect is None or self.geo is None:
            return
        scale = shot.shape[1] / self.geo.width
        x, y, w, h = rect[0] - self.geo.x, rect[1] - self.geo.y, rect[2], rect[3]
        if not by_image:
            self.steps.append(Recorded(label, shot, (x, y, w, h)))
            return
        crop = shot[round(y * scale):round((y + h) * scale), round(x * scale):round((x + w) * scale)].copy()
        if crop.size:
            twins = len(find_all(shot, crop, LOOKALIKE)[0]) > 1
            self.steps.append(Recorded(label, shot, (x, y, w, h), crop, lookalike=twins))

    def gesture(self, label: str, shot: np.ndarray, kind: str, rect: Rect | None, to: Rect | None = None, **more) -> None:
        """双击、右键、悬停、拖动、滚动：按位置存（窗口内坐标）。"""
        if self.geo is None:
            return
        def center(r):
            return ((r[0] + r[2] / 2 - self.geo.x, r[1] + r[3] / 2 - self.geo.y))
        at = center(rect) if rect else (self.geo.width / 2, self.geo.height / 2)
        size = (self.geo.width, self.geo.height)
        gesture = {"kind": kind, "at": at, "to": center(to) if to else None, "size": size, **more}
        self.steps.append(Recorded(label, shot, gesture=gesture))

    def waits(self, label: str, seconds: float) -> None:
        if self.reference is not None:
            self.steps.append(Recorded(label, self.reference, gesture={"kind": "wait", "seconds": seconds}))

    def anchor(self, driver: Driver) -> Rect:
        """页面锚点：这几步画面里一直没变的一块。标题栏不一定行：字典的标题会跟着查的词变。"""
        if self.geo is None or not self.steps:
            raise LiveError("还没有做过任何步骤，没东西可存")
        frames = [self.reference, *(s.shot for s in self.steps), driver.capture()]
        region = pick_stable_region(frames, frames[0].shape[1] / self.geo.width)
        return tuple(region) if region else (0.0, 0.0, self.geo.width, min(28.0, self.geo.height))

    def fixed(self, variables: dict, said: str = "") -> list[Recorded]:
        """只存固定的路：点到这次内容（比如搜索结果里的「外滩」）、打进这次的内容（用户原话里的字、
        没写成 {变量} 的）就停，后面每次都不一样，回放时交给模型。"""
        values = [v for v in variables.values() if v]
        words = _squeeze(said)
        kept = []
        for step in self.steps:
            if step.lookalike or (not step.text and any(v in step.label for v in values)):
                break
            typed = _squeeze(step.text or "")
            if typed and "{" not in typed and (any(_squeeze(v) == typed for v in values)
                                               or (len(typed) >= CONTENT_CHARS and typed in words)):
                break
            kept.append(step)
        return kept


CONTENT_CHARS = 4  # 打进去的字有这么长、又在用户原话里：是这次的内容（正文、要发的话），不是固定的路


def _squeeze(text: str) -> str:
    return "".join(text.split())
