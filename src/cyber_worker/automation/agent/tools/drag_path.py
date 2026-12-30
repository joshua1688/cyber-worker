"""沿通道拖（drag_look 的 path）：迷宫、沿路走、不能碰边这类。程序认出画面上能走的地方、找出路
（automation/vision/passage），按住要拖的东西一路不松手拖到终点；模型只说拖什么、拖到哪。"""

from __future__ import annotations

from cyber_worker.automation import stroke
from cyber_worker.automation.agent.base import LiveError, Rect
from cyber_worker.automation.agent.common import new_texts, on_screen
from cyber_worker.automation.vision import passage

PAD = 4          # 截那一块时四周多截几点：外框的墙不被切掉
KEYS = 60        # 直播窗光标沿路线走的关键帧数
SPEED = 300.0    # 沿通道拖多快（点 / 秒）：比描线慢些，拐弯多也跟得上


def press_along(rt, step, driver, screen: Rect, path: list[tuple[float, float]], seconds: float,
                held=None) -> tuple[float, float]:
    """按住、沿 path（屏幕上的点，已经按间距铺好）走完、松开；直播窗的光标照同一条路走。回最后停在哪。
    held：走完、松开之前调一下（笔还按着时截图：有的页面一松手就判、清掉笔迹换新题）。"""
    x0, y0 = path[0]
    sx, sy, sw, sh = screen
    gap = seconds / max(len(path) - 1, 1)
    keys = path[::max(1, len(path) // KEYS)] + path[-1:]
    with rt._lock:
        step.drag = on_screen(screen, x0, y0)
        step.glide = [((x - sx) / sw, (y - sy) / sh, round(i * seconds / max(len(keys) - 1, 1), 3))
                      for i, (x, y) in enumerate(keys)]
        step.hit = True
        rt.version += 1
    driver.mouse_event("down", x0, y0)
    last = path[0]
    try:
        for last in path[1:]:
            driver.mouse_event("drag", *last)
            rt._sleep(gap)
        if held is not None:
            held()
    finally:  # 叫停了也要松开，不能让鼠标一直按着
        driver.mouse_event("up", *last)
    if getattr(rt, "_glider", None) is not None:
        rt._glider.pos = (last[0] - sx, last[1] - sy)
    return last


def drag_path(rt, run, d, driver, screen: Rect) -> str:
    """把 look 沿着能走的地方拖到 to_look（中途不松手、不碰挡路的东西）。"""
    import cv2
    a = d.args
    look, target, within = str(a.get("look") or ""), str(a.get("to_look") or ""), str(a.get("within") or "")
    head = f"沿通道拖「{look}」"
    if driver is None or rt.locate is None or rt.locate_many is None or not hasattr(driver, "mouse_event"):
        return f"{head}失败：这里还拖不了"
    step = rt._begin(run, f"找「{look}」到「{target}」的路", d.think)
    try:
        geo, img = driver.geometry(), driver.capture()
        k = geo.scale or 1.0
        png = cv2.imencode(".png", img)[1].tobytes()
        area = rt.locate(png, within or f"「{look}」要沿着走到「{target}」的那一整块（整个迷宫、整条通道，"
                                        "连外框整块框住）")
        boxes = rt.locate_many(png, [look, target])
    except (LiveError, OSError, ValueError, TypeError) as e:
        step.failed, step.think = True, str(e)
        return f"{head}失败：{e}"
    missing = "、".join(n for n, b in zip((look, target), boxes, strict=True) if b is None)
    if area is None or missing:
        step.failed, step.think = True, f"画面上没找到：{missing or '通道所在的那一块'}"
        return f"{head}失败：画面上没找到 {missing or '通道所在的那一块'}"
    H, W = img.shape[:2]
    x0, y0 = max(0, int(area[0] * W - PAD * k)), max(0, int(area[1] * H - PAD * k))
    x1, y1 = min(W, int(area[2] * W + PAD * k)), min(H, int(area[3] * H + PAD * k))
    local = [(b[0] * W - x0, b[1] * H - y0, b[2] * W - x0, b[3] * H - y0) for b in boxes]
    found = passage.route(img[y0:y1, x0:x1], local[0], local[1]) if x1 > x0 and y1 > y0 else None
    if not found:
        step.failed, step.think = True, "没找到连着的通道"
        return (f"{head}失败：画面上从「{look}」到「{target}」没找到连着、不碰挡路东西的通道"
                "（多半是起点、终点认错了，或通道那一块框得不对：用 within 写清是哪一块）")
    bends = passage.turns(found)
    step.name = f"找到路：拐 {bends} 个弯"
    path = stroke.resample([(geo.x + (x0 + px) / k, geo.y + (y0 + py) / k) for px, py in found])
    seen = dict(driver.elements())
    move = rt._begin(run, f"沿通道拖到「{target}」", d.think, "drag")
    rt._sleep(rt._mark(move, screen, (path[0][0] - 4, path[0][1] - 4, 8, 8)))
    rt._check()
    try:
        press_along(rt, move, driver, screen, path, stroke.seconds_for(path) * stroke.SPEED / SPEED)
    except LiveError as e:
        move.failed, move.think = True, str(e)
        return f"{head}失败：{e}"
    rt._settled(driver, seen)
    return (f"{head}：程序认出能走的地方，找到一条拐 {bends} 个弯的路，按住一路拖到了「{target}」才松手"
            + new_texts(seen, getattr(rt, "_after", {}), getattr(rt, "_flashes", {})))
