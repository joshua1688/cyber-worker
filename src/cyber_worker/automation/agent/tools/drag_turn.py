"""转到某个角度（drag_look 的 around / angle）：表盘指针、旋钮、刻度盘这类绕一个中心转的东西。
模型只说转哪根、绕哪个中心、转到几度（从正上方顺时针数）；程序找到中心和针尖，按住针靠尖的地方沿圆弧拖到那个角度，
拖完再按画面量一次针指在几度。角度由程序算位置，不靠模型估「数字 1 和 2 之间偏 2」在画面上哪里。"""

from __future__ import annotations

import math

from cyber_worker.automation.agent.base import LiveError, Rect
from cyber_worker.automation.agent.common import DRAG_HOLD, new_texts
from cyber_worker.automation.agent.tools.drag_path import press_along

GRAB = 0.85  # 按在针上离中心多远（针长的几成）：靠近针尖，两根针叠着时也按得到要的那根（长针的尖在短针外面）
ARC_STEP = 6.0  # 沿圆弧每走这么多度发一次拖动
STEP_WAIT = 0.012
OFF = 4.0  # 量出来和要的差超过这么多度，按差的再转一次


def angle_number(value) -> float | None:
    """角度：0–360 的数（360 当 0）；别的都不算。"""
    try:
        a = float(value)
    except (TypeError, ValueError):
        return None
    return a % 360 if math.isfinite(a) and -360 <= a <= 720 else None


def bearing(cx: float, cy: float, x: float, y: float) -> float:
    """从中心看 (x, y) 在几度：正上方 0，顺时针。"""
    return math.degrees(math.atan2(x - cx, -(y - cy))) % 360


def tip_of(box: tuple[float, float, float, float], cx: float, cy: float) -> tuple[float, float]:
    """针的框里离中心最远的角就是针尖（针细，框的对角就是从中心到尖）。"""
    x0, y0, x1, y1 = box
    return max(((x0, y0), (x1, y0), (x0, y1), (x1, y1)), key=lambda p: math.hypot(p[0] - cx, p[1] - cy))


def _gap(a: float, b: float) -> float:
    """从 a 顺时针转到 b 是几度（-180 到 180，负的是逆时针）。"""
    return (b - a + 180) % 360 - 180


def drag_turn(rt, run, d, driver, screen: Rect) -> str:
    import cv2
    a = d.args
    look, around = str(a.get("look") or ""), str(a.get("around") or "")
    want = angle_number(a.get("angle"))
    head = f"把「{look}」转到 {want:g}°" if want is not None else f"转「{look}」"
    if want is None:
        return f"{head}失败：angle 要写 0–360 的角度（从正上方顺时针数）"
    if driver is None or rt.locate_many is None or not hasattr(driver, "mouse_event"):
        return f"{head}失败：这里还转不了"
    step = rt._begin(run, f"找「{look}」和「{around}」", d.think)

    def measure() -> tuple[float, float, float, float] | None:
        """(中心 x, 中心 y, 针尖离中心多远, 针现在几度)，屏幕坐标。"""
        geo, img = driver.geometry(), driver.capture()
        k = geo.scale or 1.0
        ok, png = cv2.imencode(".png", img)
        if not ok:
            return None
        boxes = rt.locate_many(png.tobytes(), [f"{look}（整根，从转动中心到尖，框紧）", f"{around}（转动的中心点）"])
        if boxes[0] is None or boxes[1] is None:
            return None
        H, W = img.shape[:2]
        to_screen = lambda b: (geo.x + b[0] * W / k, geo.y + b[1] * H / k, geo.x + b[2] * W / k, geo.y + b[3] * H / k)  # noqa: E731
        hand, mid = to_screen(boxes[0]), to_screen(boxes[1])
        cx, cy = (mid[0] + mid[2]) / 2, (mid[1] + mid[3]) / 2
        tx, ty = tip_of(hand, cx, cy)
        return cx, cy, math.hypot(tx - cx, ty - cy), bearing(cx, cy, tx, ty)

    try:
        got = measure()
    except (LiveError, OSError, ValueError, TypeError) as e:
        step.failed, step.think = True, str(e)
        return f"{head}失败：{e}"
    if got is None or got[2] < 6:
        step.failed, step.think = True, "画面上没找到针或中心"
        return f"{head}失败：画面上没找到「{look}」或「{around}」，换个说法（颜色、长短、在哪）再试"
    cx, cy, length, now = got
    seen: dict = {}
    for turn in range(2):
        r = length * GRAB
        start = now

        def point(deg: float, cx=cx, cy=cy, r=r) -> tuple[float, float]:
            return cx + r * math.sin(math.radians(deg)), cy - r * math.cos(math.radians(deg))
        sweep = _gap(start, want)
        n = max(1, math.ceil(abs(sweep) / ARC_STEP))
        arc = [point(start + sweep * i / n) for i in range(n + 1)]  # 沿圆弧的每一点：真鼠标和直播窗的光标走同一条
        drag = rt._begin(run, f"按住「{look}」转到 {want:g}°" if not turn else f"再转一点到 {want:g}°", d.think, "drag")
        rt._sleep(rt._mark(drag, screen, (arc[0][0] - 4, arc[0][1] - 4, 8, 8)))
        try:
            press_along(rt, drag, driver, screen, arc, n * STEP_WAIT + DRAG_HOLD,
                        held=lambda: (seen.update(dict(driver.elements())), rt._sleep(DRAG_HOLD)))
        except LiveError as e:
            drag.failed, drag.think = True, str(e)
            return f"{head}失败：{e}"
        rt._touch()
        try:
            after = measure()
        except (LiveError, OSError, ValueError, TypeError):
            after = None
        if after is None:
            return (f"{head}：按住针沿圆弧转过去了，没量出现在指在几度"
                    + new_texts(seen, getattr(rt, "_after", {}), getattr(rt, "_flashes", {})))
        cx, cy, length, now = after
        if abs(_gap(now, want)) <= OFF:
            break
    off = _gap(want, now)
    tail = new_texts(seen, getattr(rt, "_after", {}), getattr(rt, "_flashes", {}))
    return (f"{head}：现在量着指在 {round(now)}°（要的是 {want:g}°，"
            + ("对上了" if abs(off) <= OFF else f"还差 {abs(round(off))}°") + "）" + tail)
