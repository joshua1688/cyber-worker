"""看画面动手用到的图像计算：找位置、比两块像不像、格子、拖完弹回、出没出墨。"""

from __future__ import annotations

import numpy as np

from cyber_worker.automation import stroke
from cyber_worker.automation.agent.base import (
    LiveError,
    Rect,
)

SIDES = {"left": (-1, 0, "左边"), "right": (1, 0, "右边"), "up": (0, -1, "上边"), "down": (0, 1, "下边")}  # 拖的方向


TIGHT_DIFF = 40  # 原来的位置上变了这么多（0–255）的像素，算它本身


BOUNCE_SAME = 6.0  # 松手停稳后，要挪的那块原来的地方和拖之前平均差不到这么多：它又回到了原处（没成）


LINE_SLACK = 0.3  # 只能沿一个方向动的东西：沿那条线找时两边多放这么多（它自己大小的比例）


DRAG_FIT = 0.3  # 轮廓比对的把握至少这么多，才用比对出的位置（不然用模型框的）


def tight(img: np.ndarray, after: np.ndarray, box) -> tuple[int, int, int, int]:
    """挪走的那一块原来在哪，收紧到真正变了的像素（它本身连着白边），不带四周的背景：比对缺口时轮廓才分明。
    变了的太少（说不清）就用原来的框。"""
    import cv2
    x0, y0, x1, y1 = (int(v) for v in box)
    gone = cv2.absdiff(img[y0:y1, x0:x1], after[y0:y1, x0:x1]).max(axis=2) > TIGHT_DIFF
    ys, xs = np.nonzero(gone)
    if len(xs) < 30:
        return (x0, y0, x1, y1)
    pad = 2
    return (max(0, x0 + int(xs.min()) - pad), max(0, y0 + int(ys.min()) - pad),
            x0 + int(xs.max()) + 1 + pad, y0 + int(ys.max()) + 1 + pad)


def follow_line(driver, img, area: Rect, waypoints: list[tuple[float, float]],
                close: bool, sizes: list[float] | None = None) -> tuple[list[tuple[float, float]], float]:
    """沿着截图里的线，从第一个路标走过每个路标（close 回到起点）。坐标都是屏幕坐标，sizes 是每个路标（色点）的半径；
    返回 (一路的点, 路上有多少比例贴着线)。截不到图就照路标直连。"""
    from cyber_worker.automation.vision import line_follow

    geo = getattr(driver, "geometry", None)
    if img is None or geo is None:
        return waypoints + waypoints[:1] if close else waypoints, 0.0
    g = geo()
    k = img.shape[1] / g.width
    ax, ay, aw, ah = area
    x0, y0 = max(0, round((ax - g.x) * k)), max(0, round((ay - g.y) * k))
    x1, y1 = min(img.shape[1], round((ax + aw - g.x) * k)), min(img.shape[0], round((ay + ah - g.y) * k))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return waypoints + waypoints[:1] if close else waypoints, 0.0
    crop = img[y0:y1, x0:x1]
    local = [((x - g.x) * k - x0, (y - g.y) * k - y0) for x, y in waypoints]
    path, on = line_follow.follow(crop, local, close, [r * k for r in sizes] if sizes else None)
    return [((px + x0) / k + g.x, (py + y0) / k + g.y) for px, py in path], on


NOT_INKED = "（没画上："


def ink_note(driver, before, after, path: list[tuple[float, float]]) -> str:
    """画完前后一比：出没出墨、有没有弹出别的东西。看不了就不说。"""
    geo = getattr(driver, "geometry", None)
    if before is None or after is None or geo is None:
        return ""
    try:
        g = geo()
    except Exception:  # noqa: BLE001 拿不到窗口位置：只是少一句检查
        return ""
    k = after.shape[1] / g.width
    covered, stray = stroke.ink(before, after, [((x - g.x) * k, (y - g.y) * k) for x, y in path])
    if covered < stroke.INKED:
        return NOT_INKED + "笔走过的地方没有变化。多半是没选上画笔、按在了不能画的地方，或者这里按住拖是在挪东西）"
    if stray > stroke.STRAY:
        return "（画上了，可路线以外也变了一大片：可能弹出了别的东西、选中了别的图形，看一眼画面）"
    return f"（画上了，路线上 {round(covered * 100)}% 有笔迹）"


def _edges(img: np.ndarray) -> np.ndarray:
    import cv2
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 60, 160)


def bounced(before: np.ndarray, after: np.ndarray, box, goal=None) -> bool:
    """拖完松手、画面停稳以后，要挪的那块原来的地方又和拖之前一样了，要放过去的地方（goal）也还是老样子：
    它弹回了原处（页面判了没对准、没拖住）。框都是截图像素。它留在了新位置、页面换了新题，原处会不一样；
    拖的是一份拷贝（复制文件、从素材栏拖元件），原处不变但目标那里多了东西，也不算。"""
    import cv2
    if after is None or after.shape != before.shape:
        return False
    H, W = before.shape[:2]

    def same(b) -> bool | None:
        x0, y0 = max(0, int(b[0])), max(0, int(b[1]))
        x1, y1 = min(W, int(b[2])), min(H, int(b[3]))
        if x1 - x0 < 8 or y1 - y0 < 8:
            return None
        return float(cv2.absdiff(before[y0:y1, x0:x1], after[y0:y1, x0:x1]).mean()) < BOUNCE_SAME
    return bool(same(box)) and (goal is None or same(goal) is not False)


REDRAWN = 0.35  # 要挪的那块和目标之间那一片有这么多像素变了：整块画面换了（多半没过、换了新题），不是弹回


def redrawn(before: np.ndarray, after: np.ndarray, box, goal) -> bool:
    """松手后要挪的那块和目标连起来的那一片（各往外放一块的大小）大半都变了：页面重画了这一块（换了新题），
    原处碰巧和拖之前一样也不算弹回。框都是截图像素。"""
    import cv2
    if after is None or after.shape != before.shape or goal is None:
        return False
    H, W = before.shape[:2]
    w, h = box[2] - box[0], box[3] - box[1]
    x0, y0 = max(0, int(min(box[0], goal[0]) - w)), max(0, int(min(box[1], goal[1]) - h))
    x1, y1 = min(W, int(max(box[2], goal[2]) + w)), min(H, int(max(box[3], goal[3]) + h))
    if x1 - x0 < 16 or y1 - y0 < 16:
        return False
    moved = cv2.absdiff(before[y0:y1, x0:x1], after[y0:y1, x0:x1]).max(axis=2) >= 30
    return float(moved.mean()) >= REDRAWN


def crop_box(img: np.ndarray, box) -> np.ndarray | None:
    x0, y0, x1, y1 = (round(v) for v in box)
    part = img[max(0, y0):y1, max(0, x0):x1]
    return part.copy() if part.size and min(part.shape[:2]) >= 8 else None


def fit_into(img: np.ndarray, patch: np.ndarray, mover, goal,
              free: tuple[bool, bool] = (True, True)) -> tuple[float, float] | None:
    """拿要挪的那块的样子（轮廓）找它该去的准确位置（形状一样的目标，比如拼图对缺口）。只在它到得了的地方找：
    拖的时候只往一个方向动的，就在那条线上找；两个方向都动的，在模型框的目标附近（各向外扩一个它自己的大小）找。
    goal = None：模型框的目标不能信（框在要挪的那块自己身上），只沿它能走的那条线找。
    把握不够（DRAG_FIT）就不用，照模型框的。返回准确中心（截图像素）。"""
    h, w = patch.shape[:2]
    if free[0] != free[1]:  # 只沿一个方向动：在它那条线上找（跳过它自己）
        if free[0]:
            pad = h * LINE_SLACK
            hit = _best_fit(img, patch, (0, mover[1] - pad, img.shape[1], mover[3] + pad), skip=(mover[0] - w, mover[2] + w))
        else:
            pad = w * LINE_SLACK
            hit = _best_fit(img, patch, (mover[0] - pad, 0, mover[2] + pad, img.shape[0]))
    elif goal is not None:
        hit = _best_fit(img, patch, (goal[0] - w, goal[1] - h, goal[2] + w, goal[3] + h))
    else:
        return None
    if hit is None or hit[2] < DRAG_FIT:
        return None
    if goal is not None and free[0] == free[1] and not alike(patch, goal) \
            and not (goal[0] <= hit[0] <= goal[2] and goal[1] <= hit[1] <= goal[3]):
        return None  # 大小对不上的不是缺口（裁剪框套住照片里的猫）：比出的位置不在目标上就是碰巧像
    if goal is not None and free[0] == free[1] and itself(hit, mover) and not itself(_middle(goal), mover):
        return None  # 比中的是它自己现在的位置，目标在别处
    return hit[0], hit[1]


def _middle(box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def itself(point, mover, share: float = 0.1) -> bool:
    """这一点就在要挪的那块自己的正中（差不到它大小的一成）。"""
    x, y = _middle(mover)
    return abs(point[0] - x) <= share * (mover[2] - mover[0]) and abs(point[1] - y) <= share * (mover[3] - mover[1])


ALIKE = 0.7  # 两样东西宽、高的比例都不低于这么多，才可能是一块对一个缺口


def alike(patch: np.ndarray, box) -> bool:
    """要挪的那块和目标大小差不多。"""
    h, w = patch.shape[:2]
    gw, gh = max(1.0, box[2] - box[0]), max(1.0, box[3] - box[1])
    return min(w / gw, gw / w) >= ALIKE and min(h / gh, gh / h) >= ALIKE


def beyond(box: Rect, spot: Rect, slack: float = 4.0) -> bool:
    """box（变了的一块）超出了 spot（按下的那一点）：不只是按下那一下按钮变了样子，是有东西挪到了别处。"""
    return (box[0] < spot[0] - slack or box[1] < spot[1] - slack
            or box[0] + box[2] > spot[0] + spot[2] + slack or box[1] + box[3] > spot[1] + spot[3] + slack)


def covers(goal, mover, share: float = 0.5) -> bool:
    """模型框的目标和要挪的那块几乎是同一处（重叠占小的那个一半以上）：它把要挪的那块自己当成了目标。"""
    ix = min(goal[2], mover[2]) - max(goal[0], mover[0])
    iy = min(goal[3], mover[3]) - max(goal[1], mover[1])
    if ix <= 0 or iy <= 0:
        return False
    small = min((goal[2] - goal[0]) * (goal[3] - goal[1]), (mover[2] - mover[0]) * (mover[3] - mover[1]))
    return small > 0 and ix * iy >= share * small


def _best_fit(img: np.ndarray, patch: np.ndarray, box, skip: tuple[float, float] | None = None):
    """在 box（截图像素）里按轮廓找和 patch 最像的位置：(中心 x, 中心 y, 吻合度)。skip = 跳过的横向一段（它自己）。"""
    import cv2
    h, w = patch.shape[:2]
    x0, y0 = max(0, int(box[0])), max(0, int(box[1]))
    x1, y1 = min(img.shape[1], int(box[2])), min(img.shape[0], int(box[3]))
    area = img[y0:y1, x0:x1]
    if area.shape[0] < h or area.shape[1] < w:
        return None
    res = cv2.matchTemplate(_edges(area), _edges(patch), cv2.TM_CCOEFF_NORMED)
    if skip is not None:  # 结果的第 i 列 = 模板左边在 x0 + i：左边落在 skip 里的都不要
        lo, hi = max(0, int(skip[0]) - x0), min(res.shape[1], int(skip[1]) - x0)
        if lo < hi:
            res[:, lo:hi] = -1
    _, score, _, loc = cv2.minMaxLoc(res)
    return (x0 + loc[0] + w / 2, y0 + loc[1] + h / 2, float(score))


def find_near(img: np.ndarray, patch: np.ndarray, near) -> tuple[float, float] | None:
    """拖着的那块现在在哪：在估计的位置附近找它（它自己的样子没变）。"""
    import cv2
    h, w = patch.shape[:2]
    x0, y0 = max(0, int(near[0] - w)), max(0, int(near[1] - h))
    x1, y1 = min(img.shape[1], int(near[2] + w)), min(img.shape[0], int(near[3] + h))
    area = img[y0:y1, x0:x1]
    if area.shape[0] < h or area.shape[1] < w:
        return None
    res = cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    return (x0 + loc[0] + w / 2, y0 + loc[1] + h / 2) if score >= 0.5 else None


def followed(before: np.ndarray, after: np.ndarray, box, k: float):
    """认出的那块（box，截图像素）挪了以后在哪：在挪后的画面里找它原来的样子，回（挪了的 (x, y) 点, box）；
    没找到、没挪（不到 3 像素）回 None。试挪时变化检测认不出整块平移才用它。"""
    patch = crop_box(before, box)
    if patch is None:
        return None
    now = find_near(after, patch, box)
    if now is None:
        return None
    tx, ty = now[0] - (box[0] + box[2]) / 2, now[1] - (box[1] + box[3]) / 2
    return ((tx / k, ty / k), box) if tx * tx + ty * ty >= 9 else None


LOOK_SIDE = 12  # 记一块的样子：缩成这么大的灰度小图


LOOK_SAME = 24.0  # 两次的样子平均每格差不到这么多，算同一个样子（压缩噪点、光标闪过不算换了）


def _cell_rect(cell, geo, x0: int, y0: int, k: float) -> Rect:
    """截下的那一块里的一格（像素）→ 屏幕上的点 (x, y, 宽, 高)。"""
    return (geo.x + (x0 + cell[0]) / k, geo.y + (y0 + cell[1]) / k, (cell[2] - cell[0]) / k, (cell[3] - cell[1]) / k)


def cell_has(cell, geo, x0: int, y0: int, k: float, px: float, py: float) -> bool:
    """屏幕上的这一点在不在这一格里。"""
    x, y, w, h = _cell_rect(cell, geo, x0, y0, k)
    return x <= px <= x + w and y <= py <= y + h


def cell_spot(cell, geo, x0: int, y0: int, k: float) -> tuple[float, float, float]:
    """点这一格：中心和半径（屏幕上的点）。"""
    x, y, w, h = _cell_rect(cell, geo, x0, y0, k)
    return (x + w / 2, y + h / 2, min(w, h) / 2)


def grown(cell, grow: float) -> tuple[int, int, int, int]:
    return tuple(int(v * grow) for v in cell)


def spot_of(img, geo, spot) -> np.ndarray | None:
    """截图上这一处（屏幕上的点 x, y, 半径）那一块（截图像素）。"""
    k = geo.scale or 1.0
    x, y, r = spot[0], spot[1], spot[2]
    x0, y0 = max(0, int((x - r - geo.x) * k)), max(0, int((y - r - geo.y) * k))
    part = img[y0:int((y + r - geo.y) * k), x0:int((x + r - geo.x) * k)]
    return part if part.size else None


def look_of(img, geo, spot) -> np.ndarray | None:
    """截图上这一处现在什么样：缩成一张很小的灰度图。"""
    import cv2
    part = spot_of(img, geo, spot)
    if part is None:
        return None
    gray = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY) if part.ndim == 3 else part
    return cv2.resize(gray, (LOOK_SIDE, LOOK_SIDE), interpolation=cv2.INTER_AREA).astype(np.float32)


def same_look(a, b) -> bool:
    return a is None or b is None or float(np.mean(np.abs(a - b))) < LOOK_SAME


MARK_SIDE = 48     # 认选中标记：缩成这么大的灰度图（缩到 12 格时一个小勾只差 7–23，和没变分不开）
MARK_DIFF = 40     # 一格差这么多（0–255）算这里画上了东西 / 擦掉了东西
MARK_SHARE = 0.01  # 这么多格变了就算这一块变了（勾、选中框、高亮都比这大）


def mark_of(img, geo, spot) -> np.ndarray | None:
    """截图上这一处的样子，细到认得出点上去以后多出的小勾、选中框。"""
    import cv2
    part = spot_of(img, geo, spot)
    if part is None:
        return None
    gray = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY) if part.ndim == 3 else part
    return cv2.resize(gray, (MARK_SIDE, MARK_SIDE), interpolation=cv2.INTER_AREA).astype(np.float32)


def same_mark(a, b) -> bool:
    """两次的样子一样（没多出、没少掉标记）；看不到算一样。"""
    if a is None or b is None or a.shape != b.shape:
        return True
    return float(np.mean(np.abs(a - b) > MARK_DIFF)) < MARK_SHARE


def own_box(driver, ref: str, geo) -> tuple[float, float, float, float] | None:
    """编号那一项在窗口里的位置（0–1 的 左、上、右、下）；它太大（整块区域）或不在窗口里就 None，让模型在截图上圈。"""
    try:
        rect = driver.rect(ref)
    except (LiveError, AttributeError, KeyError):
        return None
    if rect is None or not geo.width or not geo.height:
        return None
    x, y, w, h = rect
    left, top = (x - geo.x) / geo.width, (y - geo.y) / geo.height
    right, bottom = left + w / geo.width, top + h / geo.height
    if left < 0 or top < 0 or right > 1 or bottom > 1 or (right - left) * (bottom - top) > ZOOM_DIRECT:
        return None
    return left, top, right, bottom


ZOOM_DIRECT = 0.25  # 给了编号、那一项不超过窗口这么大：位置就用它自己的，不用先问模型在截图上圈


def toward(target: str, mover: str, side) -> str:
    """只在要拖的那块的某一边重新找目标时的说法。"""
    return f"{target}（只看「{mover}」{side[2]}的那些）"


def behind(mover, goal, side) -> bool:
    """目标不在要拖的那块的 side 那一边（框都是截图像素）：往那边拖到不了它。"""
    mx, my = (mover[0] + mover[2]) / 2, (mover[1] + mover[3]) / 2
    gx, gy = (goal[0] + goal[2]) / 2, (goal[1] + goal[3]) / 2
    return (gx - mx) * side[0] + (gy - my) * side[1] <= 0


def blocked_side(dx: float, dy: float, wx: float, wy: float, free) -> tuple | None:
    """朝目标 (dx, dy) 推不动、反过来推 (wx, wy) 它才跟着动：它只能往 (wx, wy) 那边走。"""
    if free[0] and abs(wx) > 2 and wx * dx < 0:
        return SIDES["right" if wx > 0 else "left"]
    if free[1] and abs(wy) > 2 and wy * dy < 0:
        return SIDES["down" if wy > 0 else "up"]
    return None


def page_only(img: np.ndarray, geo, frame) -> np.ndarray:
    """给模型找东西的截图：网页以外（标签栏、地址栏这些浏览器自己的按钮）涂成灰的。网页上的题，要点要拖的
    都在网页里；不涂的话，题目说「＋」，模型会圈到新建标签页的「＋」上。frame 是网页那块（屏幕上的点）。"""
    if not (isinstance(frame, tuple) and len(frame) == 4 and all(isinstance(v, (int, float)) for v in frame)):
        return img
    k = geo.scale or 1.0
    H, W = img.shape[:2]
    x0, y0 = max(0, int((frame[0] - geo.x) * k)), max(0, int((frame[1] - geo.y) * k))
    x1, y1 = min(W, int((frame[0] + frame[2] - geo.x) * k)), min(H, int((frame[1] + frame[3] - geo.y) * k))
    if x1 - x0 < W * PAGE_MIN or y1 - y0 < H * PAGE_MIN:  # 量出来的网页小得不像话：多半量错了，不涂
        return img
    out = np.full_like(img, 128)
    out[y0:y1, x0:x1] = img[y0:y1, x0:x1]
    return out


PAGE_MIN = 0.3  # 网页那块至少占截图这么宽、这么高，才按它涂


MARK_WAIT = 0.4  # 秒：点完没看出变化，再等这么久看一次（选中的勾常有一点动画）


def marked(driver, sleep, before_img, geo, spot):
    """点完这一处看得出变化没有（多了勾、选中框、高亮，或整块换了）：回（现在的截图，变没变）。
    标记常晚一点才画出来，没看出变化就再等一下看一次。截不到回（点之前的截图，False）。"""
    before = mark_of(before_img, geo, spot)
    now = before_img
    for wait in (0.0, MARK_WAIT):
        sleep(wait)
        try:
            now = driver.capture()
        except (LiveError, OSError, AttributeError):
            return before_img, False
        if not same_mark(before, mark_of(now, geo, spot)):
            return now, True
    return now, False
