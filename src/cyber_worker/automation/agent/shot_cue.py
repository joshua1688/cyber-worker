"""截图时给直播和录像的提示：先框住要截的那块（frame），截下的那一刻快门响一声、闪一下（shutter）。

和点击、打字走同一条路（Run.ops），直播页、录像、开播各自照着画、照着响。只在播出的画面上，不会印到截出来的图里。"""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from cyber_worker.automation.agent.common import on_screen

PULLED = 1.15  # 光标移过去、拉出框要这么久（broadcast/shot_frame 的 REACH + GROW，多留一点）（秒）
LANDED = 1.0  # 按下快门以后小图飞到角上要这么久（broadcast/shot_frame 的 FLY_AT + FLY，多留一点）（秒）
FRAME_MIN = 1.9  # 从光标动身算起至少这么久才按快门：框拉好以后还要亮一会儿，截得再快，看的人也要来得及看清截的是哪块（秒）

Box = tuple[float, float, float, float]  # 左、上、右、下，占窗口的几分之几


def click_only(run: Any, emit: Callable[..., None]) -> None:
    """截的不在直播画面上（用户自己的窗口、整个屏幕）：没有地方画框，只响一声快门。"""
    emit(run, "shutter", {})


class ShotCue:
    """一次截图的提示。emit 是 LiveRunner._op；截图不等它，快门排在框够久的那一刻。"""

    def __init__(self, run: Any, emit: Callable[..., None], driver: Any):
        self.run, self.emit, self.driver = run, emit, driver
        self.since: float | None = None
        self.box: Box | None = None  # 现在框着哪块
        self._screens = 0.0
        self._shot_at: float | None = None

    def _place(self, box: Box) -> list[float] | None:
        """窗口里的一块 → 直播画面上的位置（0–1）；没有直播画面、不在画面里是 None。"""
        screen = getattr(self.run, "screen", None)
        if not screen or not screen[2] or not screen[3]:
            return None
        geo = self.driver.geometry()
        x0, y0 = on_screen(screen, geo.x + box[0] * geo.width, geo.y + box[1] * geo.height)
        x1, y1 = on_screen(screen, geo.x + box[2] * geo.width, geo.y + box[3] * geo.height)
        got = [round(min(1.0, max(0.0, v)), 5) for v in (x0, y0, x1, y1)]
        return got if got[2] > got[0] and got[3] > got[1] else None

    def frame(self, box: Box, screens: float = 0.0) -> None:
        """框住这一块。screens：截长图时已经截了几屏。"""
        at = self._place(box)
        if at is None or (self.since is not None and screens and round(screens, 1) == self._screens):
            return
        self._screens, self.box = round(screens, 1), box
        if self.since is None:
            self.since = time.monotonic()
        self.emit(self.run, "frame", {"box": at, "screens": self._screens})

    def pulling(self) -> float:
        """光标还要多少秒才把框拉好：滚着截的等它拉完再滚，不然光标半路被滚动叫走。没有直播画面是 0。"""
        return 0.0 if self.since is None else max(0.0, self.since + PULLED - time.monotonic())

    def shutter(self, box: Box, pic: str = "") -> None:
        """截下来了。pic：滚着拼起来的长图的截图编号，飞到角上的小图画它（框里只有最后一屏）。"""
        at = self._place(box)
        if at is None:
            self.cancel()
            return
        if self.since is None:
            self.frame(box)
        assert self.since is not None
        self._shot_at = max(time.monotonic(), self.since + FRAME_MIN)
        self.emit(self.run, "shutter", {"box": at, **({"pic": pic} if pic else {})}, at=self._shot_at)
        self.since = None

    def pressing(self) -> float:
        """还要多少秒才按下快门：图要跟在快门后面出来的（登录二维码）等它。没有直播画面是 0。"""
        return 0.0 if self._shot_at is None else max(0.0, self._shot_at - time.monotonic())

    def landing(self) -> float:
        """小图还要多少秒才落到角上：滚着截的等它落好再滚回去，不然一按快门画面就跑了。没按过快门是 0。"""
        return 0.0 if self._shot_at is None else max(0.0, self._shot_at + LANDED - time.monotonic())

    def cancel(self) -> None:
        """没截成：框收起来，不响。"""
        if self.since is not None:
            self.emit(self.run, "frame", {})
            self.since = None
