"""同样的东西画面上有好几个（题目条里一个苹果、画面里还有一个）：挑最可能是要操作的那个。

做法是检测 + 先验 + 标号排序 + 失败回退：
1. 候选：看图模型框出所有像它的（locate_all），和直接问到的那一个合在一起，重叠的并成一个（NMS）。
2. 先验：夹在一句话里的小图（题目、说明里的示意图）、就是目标本身的，去掉（都去掉了就不去）。
3. 还剩好几个：在截图上标号（Set-of-Mark），让看图模型给每个打把握，按把握排；一个就直接用。
4. 调用方按顺序试：按住拖不动就换下一个（act → verify → backtrack）。
"""
from __future__ import annotations

import numpy as np

CANDIDATE_MAX = 6    # 最多排几个候选
TRIES = 3            # 拖不动换下一个：最多试几个
SAME_BOX = 0.5       # 交并比到这么多算同一个
GOAL_OVERLAP = 0.6   # 和目标重合这么多：就是目标自己，不是要拖的
COLORS = ((40, 200, 90), (230, 120, 40), (60, 120, 240), (200, 60, 200), (30, 190, 220), (220, 200, 40))


def iou(a, b) -> float:
    """两个框（左, 上, 右, 下）的交并比。"""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def merge(boxes: list) -> list:
    """重叠的并成一个，留先来的（非极大值抑制，先来的当分高的）。"""
    out: list = []
    for b in boxes:
        if b is not None and all(iou(b, o) < SAME_BOX for o in out):
            out.append(b)
    return out[:CANDIDATE_MAX]


def marked(img: np.ndarray, boxes: list) -> bytes:
    """截图上给每个候选画框、标号（1 开始），交给看图模型挑。"""
    import cv2
    out = img[:, :, :3].copy()
    thick = max(2, round(min(out.shape[:2]) / 400))
    for i, (x0, y0, x1, y1) in enumerate(boxes):
        color = COLORS[i % len(COLORS)]
        p0, p1 = (round(x0), round(y0)), (round(x1), round(y1))
        cv2.rectangle(out, p0, p1, color, thick)
        label = str(i + 1)
        scale = max(0.6, min(out.shape[:2]) / 900)
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
        tx, ty = p0[0], max(th + 6, p0[1])
        cv2.rectangle(out, (tx, ty - th - 6), (tx + tw + 8, ty), color, -1)
        cv2.putText(out, label, (tx + 4, ty - 4), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), 2, cv2.LINE_AA)
    return cv2.imencode(".png", out)[1].tobytes()


THIRDS = (("上", "中", "下"), ("左", "中", "右"))


def places(img: np.ndarray, boxes: list) -> str:
    """每个候选在哪，由程序量：在数得出的格子里写第几行第几列，不然写在这张图的哪一块（上中下 × 左中右）。
    看图模型对着标号的截图认「第二行中间」常认错，对文字不会。"""
    from cyber_worker.automation.vision.tiles import find_tiles, whole_grid
    H, W = img.shape[:2]
    cells = find_tiles(img) if len(boxes) > 1 else None
    if cells and not whole_grid(img, cells):  # 不是这一块的宫格（只套住一部分、一格里还有缝）：不按行列说
        cells = None
    rows = sorted({c[1] for c in cells}) if cells else []
    cols = sorted({c[0] for c in cells}) if cells else []
    out = []
    for i, (x0, y0, x1, y1) in enumerate(boxes, 1):
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        cell = next((c for c in cells or [] if c[0] <= cx < c[2] and c[1] <= cy < c[3]), None)
        if cell is not None:
            out.append(f"{i} 号在第 {rows.index(cell[1]) + 1} 行第 {cols.index(cell[0]) + 1} 列")
        else:
            v, h = THIRDS[0][min(2, int(3 * cy / H))], THIRDS[1][min(2, int(3 * cx / W))]
            out.append(f"{i} 号在{'正中' if v == h == '中' else (v if h == '中' else h if v == '中' else h + v)}")
    shape = f"（这块是 {len(rows)} 行 {len(cols)} 列的格子）" if cells else ""
    return (f"\n各号码的位置{shape}，程序量的：" + "；".join(out)
            + "。要找的说了位置（第几行、第几列、左边、中间……）就按这里对，不要自己从图上数")


def ranked(rt, driver, img: np.ndarray, geo, page_png: bytes, what: str, want: str,
           first=None, goal=None) -> tuple[list, int]:
    """要操作的「what」的候选，按可能性从高到低（截图像素的框），和一共找到几个。
    first：直接问到的那一个（排在前面当默认）；goal：要拖去的地方（和它重合的不算）。"""
    H, W = img.shape[:2]
    found: list = []
    if getattr(rt, "locate_all", None) is not None:
        try:
            found = [(b[0] * W, b[1] * H, b[2] * W, b[3] * H) for b in rt.locate_all(page_png, what)]
        except (OSError, ValueError, TypeError):
            found = []
    boxes = merge([first, *found])
    total = len(boxes)
    if goal is not None:
        boxes = [b for b in boxes if iou(b, goal) < GOAL_OVERLAP] or boxes
    boxes = _not_in_sentence(driver, geo, boxes)
    if len(boxes) <= 1 or getattr(rt, "rank_marks", None) is None:
        return boxes, total
    try:
        scores = rt.rank_marks(marked(img, boxes), what, want + places(img, boxes), len(boxes))
        rt._touch()
    except (OSError, ValueError, TypeError):
        scores = {}
    if scores:  # 没打分的排最后；同分保持原来的先后（直接问到的那个在前）
        order = sorted(range(len(boxes)), key=lambda i: -scores.get(i + 1, -1.0))
        boxes = [boxes[i] for i in order]
    return boxes, total


def _not_in_sentence(driver, geo, boxes: list) -> list:
    """夹在一句话里的小图（「把 🍎 拖进圈里」那个 🍎）是题目的一部分，不是能拖的东西：去掉。全去掉了就都留着。"""
    check = getattr(driver, "in_sentence", None)
    if check is None:
        return boxes
    k = geo.scale or 1.0
    keep = []
    for b in boxes:
        try:
            inside = check((geo.x + b[0] / k, geo.y + b[1] / k, (b[2] - b[0]) / k, (b[3] - b[1]) / k))
        except Exception:  # noqa: BLE001 - 读不到就当不是
            inside = False
        if not inside:
            keep.append(b)
    return keep or boxes


def order(rt, driver, geo, big: np.ndarray, boxes: list, what: str, want: str, to_screen) -> list:
    """按看到的点、只点一个时：好几个候选（放大图上 0–1 的框）按可能性排好。
    to_screen：放大图上的框 → 屏幕上的 (x, y, 宽, 高)，用来认出题目句子里的示意小图。"""
    if len(boxes) <= 1:
        return boxes
    check = getattr(driver, "in_sentence", None)
    if check is not None:
        def outside(b) -> bool:
            try:
                return not check(to_screen(b))
            except Exception:  # noqa: BLE001 - 读不到就当不是
                return True
        boxes = [b for b in boxes if outside(b)] or boxes
    if len(boxes) <= 1 or getattr(rt, "rank_marks", None) is None:
        return boxes
    H, W = big.shape[:2]
    px = [(b[0] * W, b[1] * H, b[2] * W, b[3] * H) for b in boxes]
    try:
        scores = rt.rank_marks(marked(big, px), what, want + places(big, px), len(boxes))
        rt._touch()
    except (OSError, ValueError, TypeError):
        return boxes
    return [boxes[i] for i in sorted(range(len(boxes)), key=lambda i: -scores.get(i + 1, -1.0))] if scores else boxes
