"""转到某个角度（drag_look 的 around / angle）：按住针靠尖的地方沿圆弧转过去，拖完量一下。"""

import math
from types import SimpleNamespace as NS

import numpy as np

from cyber_worker.automation.agent.tools.drag_turn import bearing, drag_turn, tip_of
from cyber_worker.automation.live import LiveRunner, Run

CX, CY, LONG, SHORT = 300.0, 200.0, 80.0, 50.0


class _Dial:
    """假的表盘：长针、短针；按在哪根针上（离中心比短针长 → 长针）就跟着鼠标转。"""

    def __init__(self, long_at: float, short_at: float):
        self.at = {"long": long_at, "short": short_at}
        self.held = None
        self.moves = 0

    def box(self, which: str):
        r = LONG if which == "long" else SHORT
        a = math.radians(self.at[which])
        tx, ty = CX + r * math.sin(a), CY - r * math.cos(a)
        return (min(CX, tx) - 2) / 600, (min(CY, ty) - 2) / 400, (max(CX, tx) + 2) / 600, (max(CY, ty) + 2) / 400

    def locate_many(self, png, names):
        hand = "long" if "长针" in names[0] else "short"
        return [self.box(hand), ((CX - 5) / 600, (CY - 5) / 400, (CX + 5) / 600, (CY + 5) / 400)]

    def mouse(self, kind, x, y, button="left"):
        if kind == "down":
            self.held = "long" if math.hypot(x - CX, y - CY) > (SHORT + 6) else "short"
        elif kind == "drag" and self.held:
            self.at[self.held] = bearing(CX, CY, x, y)
            self.moves += 1
        elif kind == "up":
            self.held = None

    def driver(self):
        return NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                  capture=lambda: np.zeros((400, 600, 3), np.uint8), elements=lambda: [("e1", "确认")],
                  mouse_event=self.mouse, rect=lambda ref: None)


def _turn(dial: _Dial, look: str, angle: float) -> str:
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate_many = dial.locate_many
    return drag_turn(r, Run("r", "拨"), NS(tool="drag_look", think="", args={"look": look, "around": "表盘中心",
                                                                              "angle": angle}),
                     dial.driver(), (0.0, 0.0, 1920.0, 1080.0))


def _off(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


def test_turns_each_hand_to_its_angle_along_the_arc_even_when_they_overlap():
    dial = _Dial(long_at=180, short_at=180)  # 两根针叠在一起（12:30 那种）
    said = _turn(dial, "长针（分针）", 270)
    assert _off(dial.at["long"], 270) < 3 and _off(dial.at["short"], 180) < 1 and dial.moves > 5, said
    said = _turn(dial, "短针（时针）", 52.5)  # 1:45 的时针在 1 和 2 之间偏 2
    assert _off(dial.at["short"], 52.5) < 3 and _off(dial.at["long"], 270) < 1, said
    assert "对上了" in said


def test_the_tip_is_the_box_corner_farthest_from_the_centre():
    assert tip_of((300, 120, 304, 200), 302, 200) in ((300, 120), (304, 120))
    assert round(bearing(0, 0, 10, 0)) == 90 and round(bearing(0, 0, 0, 10)) == 180
