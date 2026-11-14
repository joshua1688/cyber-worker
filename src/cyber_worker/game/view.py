"""游戏画面在哪（视口，viewport）：模型给大致的框和镜头类型，程序在框里按镜头类型收紧、核对。

镜头（camera）          框里应该看到的                     怎么收紧
  fixed  固定           背景大部分不动                      框里最大的一块均匀背景（棋盘）
  scroll_h 横着滚       整片横着一起动                      框里一直在动的那一片
  scroll_v 竖着滚       整片竖着一起动                      同上
  iso    斜视角         整片斜着一起动，或者不动            同上；不动就用模型的框
  3d     第一 / 三人称  从中间往四周散开、转动              用模型的框
以后加新的镜头类型，只在这里加一行核对标准。
"""
import cv2
import numpy as np

CAMERAS = ("fixed", "scroll_h", "scroll_v", "iso", "3d")
FG = 60
MOVING = 0.4         # 一帧位移小于这么多像素的特征点算不动（分数、月亮、远景）


def to_px(area, shape):
    """0–1000 的相对坐标 → 截图里的像素 (x0, y0, x1, y1)；看不懂返回 None。"""
    try:
        x0, y0, x1, y1 = (float(v) for v in area)
    except (TypeError, ValueError):
        return None
    if max(x0, y0, x1, y1) <= 1.0:                     # 有的模型给 0–1
        x0, y0, x1, y1 = x0 * 1000, y0 * 1000, x1 * 1000, y1 * 1000
    H, W = shape[:2]
    box = (int(max(0, x0) * W / 1000), int(max(0, y0) * H / 1000), int(min(1000, x1) * W / 1000), int(min(1000, y1) * H / 1000))
    if box[2] - box[0] < 0.1 * W or box[3] - box[1] < 0.05 * H:
        return None
    return box


def camera_of(info):
    v = (info or {}).get("view") or {}
    c = str(v.get("camera") or "").lower()
    if c in CAMERAS:
        return c
    kind = f"{info.get('type') or ''} {info.get('genre') or ''}"
    return "scroll_h" if any(w in kind for w in ("横版", "跑酷")) else "scroll_v" if "竖版" in kind else "fixed"


def refine_fixed(rgb, box, play_area):
    """固定镜头：在模型的框里（稍微放大一点）找最大的均匀背景块。找到的太小就不收紧。"""
    x0, y0, x1, y1 = grow(box, rgb.shape, 0.06)
    (bx0, by0, bx1, by1), bg = play_area(rgb[y0:y1, x0:x1])
    found = (x0 + bx0, y0 + by0, x0 + bx1, y0 + by1)
    if area(found) < 0.3 * area(box):
        return box, bg, "框里没找到一整块棋盘，就用模型的框"
    return found, bg, "在模型的框里找到了棋盘"


def moving_mask(frames, share=0.3):
    """一段画面里「一直在动」的像素（只在画面真在动的那些帧里算；share = 至少几成的帧在变）。"""
    moved = np.zeros(frames[0].shape[:2], np.int32)
    active = 0
    for a, b in zip(frames, frames[1:]):
        d = np.abs(a.astype(np.int16) - b.astype(np.int16)).sum(2) > FG
        if d.sum() > 30:
            moved += d
            active += 1
    return (moved >= share * max(1, active)).astype(np.uint8), active


def refine_moving(frames, box):
    """卷轴类：在模型的框里找一直在动的那一片，往上留出跳起来的高度。"""
    x0, y0, x1, y1 = box
    crop = [f[y0:y1, x0:x1] for f in frames]
    busy, active = moving_mask(crop, share=0.08)          # 卷轴里一直在滚的常常是稀疏的东西（地上的小石子）：门槛低一些
    if active < 5:
        return box, f"画面没怎么动（{len(frames)} 帧里动了 {active} 帧），就用模型的框"
    busy = cv2.dilate(busy, np.ones((25, 25), np.uint8))
    k, _, st, _ = cv2.connectedComponentsWithStats(busy)
    if k <= 1:
        return box, "框里没有一直在动的地方，就用模型的框"
    j = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    bx, by, bw, bh = (int(v) for v in st[j, :4])
    if bw < 0.3 * (x1 - x0):
        return box, "框里在动的地方太窄，就用模型的框"
    # 上沿照模型的框：一直在滚的常常只是地面那一条，跳起来、飞的东西在它上面很高的地方（提示里已经让模型把这些框进去）
    return (x0 + max(0, bx - 10), y0, x0 + min(x1 - x0, bx + bw + 10), min(y1, y0 + by + bh + 30)), "在框里找到了一直在动的那一片"


def flow(frames, box):
    """框里画面整体怎么动：每帧特征点位移的中位数 (dx, dy)，再看位移是不是都朝一个方向（卷轴）还是往四周散开（3D）。"""
    x0, y0, x1, y1 = box
    vs, spread = [], []
    for a, b in zip(frames, frames[1:]):
        ga = cv2.cvtColor(a[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
        gb = cv2.cvtColor(b[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
        p = cv2.goodFeaturesToTrack(ga, maxCorners=200, qualityLevel=0.01, minDistance=7)
        if p is None or len(p) < 12:
            continue
        q, ok, _ = cv2.calcOpticalFlowPyrLK(ga, gb, p, None, winSize=(21, 21), maxLevel=4)
        ok = ok.ravel() == 1
        if ok.sum() < 12:
            continue
        d = (q[ok] - p[ok]).reshape(-1, 2)
        pts = p[ok].reshape(-1, 2)
        moving = np.hypot(d[:, 0], d[:, 1]) >= MOVING
        if moving.sum() < max(4, 0.1 * len(d)):          # 几乎都不动：这一帧画面没滚
            vs.append(np.zeros(2))
            continue
        d, pts = d[moving], pts[moving]                  # 不动的点是分数、远景：只看动的那些朝哪儿一起动
        vs.append(np.median(d, axis=0))
        c = pts.mean(axis=0)                            # 往四周散开：位移和「离中心的方向」同向
        out = ((pts - c) * d).sum(1)
        spread.append(float(np.median(out)))
    if not vs:
        return None
    v = np.median(np.array(vs), axis=0)
    return float(v[0]), float(v[1]), float(np.median(spread))


def check(camera, fl):
    """框里画面怎么动和镜头类型对不对得上：对得上返回 None，否则说哪里不对。"""
    if fl is None:
        return None if camera in ("fixed", "iso", "3d") else "框里画面没怎么动，不像卷轴"
    dx, dy, sp = fl
    still = abs(dx) < 0.3 and abs(dy) < 0.3
    if camera == "fixed" and not still:
        return f"说是固定镜头，可是整片画面在动（每帧 {dx:+.1f}, {dy:+.1f} 像素）"
    if camera == "scroll_h" and not (abs(dx) >= 0.5 and abs(dx) > 2 * abs(dy)):
        return f"说是横着滚，可是画面每帧动 {dx:+.1f}, {dy:+.1f} 像素"
    if camera == "scroll_v" and not (abs(dy) >= 0.5 and abs(dy) > 2 * abs(dx)):
        return f"说是竖着滚，可是画面每帧动 {dx:+.1f}, {dy:+.1f} 像素"
    return None


def grow(box, shape, k):
    x0, y0, x1, y1 = box
    dx, dy = int((x1 - x0) * k), int((y1 - y0) * k)
    H, W = shape[:2]
    return max(0, x0 - dx), max(0, y0 - dy), min(W, x1 + dx), min(H, y1 + dy)


def area(b):
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1])
