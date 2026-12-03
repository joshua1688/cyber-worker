"""按格子号拖（drag_look 的 from_cell / to_cell）：换位拼图、消消乐这类一格一格的画面，
格子由程序数（tiles.find_tiles），从一格的中心拖到另一格的中心，不靠模型估坐标。"""

from __future__ import annotations

import numpy as np

from cyber_worker.flow.agent.base import LiveError, Rect
from cyber_worker.flow.agent.common import DRAG_HOLD, human_drag, new_texts, on_screen
from cyber_worker.flow.vision.tiles import find_tiles, grid_words

PAD = 12  # 截那一整块时四周多截几点：边上那排格子不被切掉
CHANGED = 12.0  # 一格前后的平均像素差超过它算变了


def cell_number(value) -> int | None:
    """格子号：正整数，别的都不算。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 1 else None


def changed_cells(before: np.ndarray, after: np.ndarray, cells: list[tuple]) -> list[int]:
    """拖完哪几格的样子变了（1 开始）。"""
    out = []
    for i, (x0, y0, x1, y1) in enumerate(cells, 1):
        a, b = before[y0:y1, x0:x1], after[y0:y1, x0:x1]
        if a.size and a.shape == b.shape and float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16)))) > CHANGED:
            out.append(i)
    return out


def drag_cells(rt, run, d, driver, screen: Rect) -> str:
    """从第 from_cell 格拖到第 to_cell 格（按行从左到右、从上到下数，1 开始）。"""
    import cv2
    a = d.args
    look = str(a.get("look") or "格子")
    frm, to = cell_number(a.get("from_cell")), cell_number(a.get("to_cell"))
    head = f"按格子拖「{look}」"
    if frm is None or to is None or frm == to:
        return f"{head}失败：from_cell、to_cell 要写两个不同的格子号（按行从左到右、从上到下数，1 开始）"
    if driver is None or rt.locate is None or not hasattr(driver, "mouse_event"):
        return f"{head}失败：这里还拖不了"
    step = rt._begin(run, f"数「{look}」的格子", d.think)
    try:
        geo, img = driver.geometry(), driver.capture()
        k = geo.scale or 1.0
        ok, png = cv2.imencode(".png", img)
        area = rt._look_area(png.tobytes(), look, str(a.get("within") or "")) if ok else None
    except (LiveError, OSError, ValueError, TypeError) as e:
        step.failed, step.think = True, str(e)
        return f"{head}失败：{e}"
    if area is None:
        step.failed, step.think = True, "画面上没找到这一块"
        return f"{head}失败：画面上没找到「{look}」那一块"
    H, W = img.shape[:2]
    x0, y0 = max(0, int(area[0] * W - PAD * k)), max(0, int(area[1] * H - PAD * k))
    x1, y1 = min(W, int(area[2] * W + PAD * k)), min(H, int(area[3] * H + PAD * k))
    part = img[y0:y1, x0:x1]
    cells = find_tiles(part) if part.size else None
    if not cells or len(cells) < 2:
        step.failed, step.think = True, "这一块数不出格子"
        return f"{head}失败：「{look}」这一块数不出一格一格的格子，用 look / to_look 按样子拖"
    shape = grid_words(cells)
    if max(frm, to) > len(cells):
        step.failed, step.think = True, f"只有 {len(cells)} 格"
        return f"{head}失败：这一块是 {shape}，没有第 {max(frm, to)} 格"
    step.name = f"「{look}」是 {shape}"

    def middle(n: int) -> tuple[float, float]:
        c = cells[n - 1]
        return geo.x + (x0 + (c[0] + c[2]) / 2) / k, geo.y + (y0 + (c[1] + c[3]) / 2) / k
    (sx, sy), (ex, ey) = middle(frm), middle(to)
    one = rt._begin(run, f"按住第 {frm} 格", d.think, "click")
    rt._sleep(rt._mark(one, screen, (sx - 4, sy - 4, 8, 8)))
    seg = None
    try:
        driver.mouse_event("down", sx, sy)
        one.hit = True
        rt._touch()
        seg = rt._begin(run, f"拖到第 {to} 格", d.think, "drag")
        seg.drag = on_screen(screen, sx, sy)
        took = rt._mark(seg, screen, (ex - 4, ey - 4, 8, 8))
        human_drag(driver, rt._sleep, sx, sy, ex - sx, ey - sy, seconds=took)
        seen = dict(driver.elements())  # 松手那一下冒出来的提示才算新出现的
        rt._sleep(DRAG_HOLD)
        driver.mouse_event("up", ex, ey)
    except LiveError as e:
        (seg or one).failed, (seg or one).think = True, str(e)
        try:
            driver.mouse_event("up", sx, sy)
        except LiveError:
            pass
        return f"{head}失败：{e}"
    seg.hit = True
    rt._touch()
    rt._settled(driver, seen)
    try:
        after = driver.capture()
        moved = changed_cells(part, after[y0:y1, x0:x1], cells) if after.shape == img.shape else None
    except (LiveError, OSError, ValueError):
        moved = None
    if moved is None:
        what = ""
    elif not moved:
        what = "；拖完格子都没变（没拖动，或者被弹回去了）"
    else:
        what = "；拖完变了的格子：" + "、".join(f"第 {i} 格" for i in moved)
    return (f"{head}：这一块是 {shape}（按行从左到右、从上到下数），从第 {frm} 格拖到了第 {to} 格{what}"
            + new_texts(seen, getattr(rt, "_after", {}), getattr(rt, "_flashes", {})))
