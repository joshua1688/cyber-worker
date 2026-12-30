"""牌角的字（card detection）：白牌面上的红 / 黑字，点数在上、花色在下；大小王是竖排的一串字。

只看颜色和形状，不认具体游戏：任何画成「白底牌 + 角上点数花色」的牌桌都适用。
"""

from __future__ import annotations

import cv2
import numpy as np

Part = list  # [x0, y0, x1, y1, colour]

INK_H = (8, 120)  # 一个字的高（像素）
INK_W = (3, 90)
INK_AREA = 20
WHITE_CLOSE = 25  # 牌面白底合成一大块（字是白底上的洞）
RING_SHARE = 0.6  # 字四周一圈至少这么多是牌面白：牌上的字，不是背景图案


def masks(img: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """白牌面、红字、黑字。"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    white = (hsv[..., 2] > 110) & (hsv[..., 1] < 45)
    red = ((hsv[..., 0] < 10) | (hsv[..., 0] > 165)) & (hsv[..., 1] > 90) & (hsv[..., 2] > 90)
    black = hsv[..., 2] < 70
    return white, red, black


def ink_parts(img: np.ndarray) -> list[Part]:
    white, red, black = masks(img)
    face = cv2.morphologyEx(white.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((WHITE_CLOSE, WHITE_CLOSE), np.uint8))
    parts: list[Part] = []
    for colour, m in (("red", red), ("black", black)):
        ink = np.asarray(m & (face > 0), np.uint8)
        n, _lab, st, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
        for i in range(1, n):
            x, y, w, h, a = (int(v) for v in st[i])
            if INK_H[0] <= h <= INK_H[1] and INK_W[0] <= w <= INK_W[1] and a >= INK_AREA and ringed(white, x, y, w, h):
                parts.append([x, y, x + w, y + h, colour])
    return merge_digits(parts)


def ringed(ground: np.ndarray, x: int, y: int, w: int, h: int, pad: int = 3, share: float = RING_SHARE) -> bool:
    H, W = ground.shape
    x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(W, x + w + pad), min(H, y + h + pad)
    box = ground[y0:y1, x0:x1]
    inner = ground[y:y + h, x:x + w]
    n = box.size - inner.size
    return n > 0 and (int(box.sum()) - int(inner.sum())) / n >= share


def merge_digits(parts: list[Part]) -> list[Part]:
    """「10」是两块：同色、等高、挨着、左边那块细（「1」）的并成一块。"""
    out: list[Part] = []
    for p in sorted(parts, key=lambda p: (p[4], p[0])):
        h = p[3] - p[1]
        near = [q for q in out if q[4] == p[4] and abs(q[1] - p[1]) < 6 and abs(q[3] - p[3]) < 6
                and 0 <= p[0] - q[2] < 0.35 * h and q[2] - q[0] < 0.45 * (q[3] - q[1])]
        if near:
            q = near[-1]
            q[0], q[1], q[2], q[3] = min(q[0], p[0]), min(q[1], p[1]), max(q[2], p[2]), max(q[3], p[3])
        else:
            out.append(list(p))
    return out


def jokers(parts: list[Part]) -> tuple[list[tuple[str, Part]], set[int]]:
    """王：一列竖排 ≥3 个同色的字（JOKER / 大王），总高 ≥3 个字高。红的大王、黑的小王。"""
    out: list[tuple[str, Part]] = []
    used: set[int] = set()
    for p in sorted(parts, key=lambda p: p[1]):
        if id(p) in used:
            continue
        col = [p]
        while True:
            q = col[-1]
            nxt = [r for r in parts if r is not q and r[4] == p[4] and id(r) not in used
                   and 0 <= r[1] - q[3] <= 0.5 * (q[3] - q[1]) and abs((r[0] + r[2]) - (q[0] + q[2])) < (q[2] - q[0])]
            if not nxt:
                break
            col.append(min(nxt, key=lambda r: r[1]))
        if len(col) >= 3 and col[-1][3] - col[0][1] >= 3 * (col[0][3] - col[0][1]):
            used.update(id(r) for r in col)
            out.append(("大王" if p[4] == "red" else "小王", p))
    return out, used


def corners(parts: list[Part]) -> list[tuple[Part, Part]]:
    """配成（点数，花色）：花色在点数正下方、同色、比点数小一些。两块字共用一个花色时（「10」没并上）合成一块。"""
    found: dict[int, tuple[Part, Part]] = {}
    for r in parts:
        rh = r[3] - r[1]
        for s in parts:
            if s is r or s[4] != r[4]:
                continue
            gap, sh = s[1] - r[3], s[3] - s[1]
            centred = abs((r[0] + r[2]) - (s[0] + s[2])) / 2 < 0.45 * max(r[2] - r[0], s[2] - s[0]) + 4
            if -2 <= gap <= 0.5 * rh and centred and 0.35 * rh <= sh <= 1.1 * rh:
                if id(s) in found:
                    q = found[id(s)][0]
                    found[id(s)] = ([min(q[0], r[0]), min(q[1], r[1]), max(q[2], r[2]), max(q[3], r[3]), r[4]], s)
                else:
                    found[id(s)] = (r, s)
                break
    return list(found.values())


def suit_mask(img: np.ndarray, s: Part) -> np.ndarray:
    x0, y0, x1, y1, col = s
    hsv = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    m = hsv[..., 2] < 70 if col == "black" else ((hsv[..., 0] < 10) | (hsv[..., 0] > 165)) & (hsv[..., 1] > 90)
    return m.astype(np.uint8)


def notch(m: np.ndarray) -> float:
    """两侧凹口有多深（占字高）：梅花三瓣之间两侧有深凹口，黑桃 / 方块 / 红心两侧是平滑的。
    只看上面 60%、靠左右两边的凹口（黑桃底下柄两边的凹口在中间、偏下，不算）。"""
    import cv2
    H, W = m.shape
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cnts:
        return 0.0
    c = max(cnts, key=cv2.contourArea)
    try:
        d = cv2.convexityDefects(c, cv2.convexHull(c, returnPoints=False))
    except cv2.error:
        return 0.0
    best = 0.0
    for _s, _e, f, depth in (d[:, 0] if d is not None else []):
        x, y = c[f][0]
        if y < 0.6 * H and min(x, W - 1 - x) < 0.35 * W:
            best = max(best, depth / 256 / H)
    return best


CLUB_NOTCH = 0.12  # 实测：梅花 0.16–0.26，黑桃 0.03–0.07


def suit_by_shape(m: np.ndarray, colour: str) -> tuple[str, float]:
    """按形状认花色，带把握（离分界线多远，0~1）。
    红：♥ 上边两瓣宽、♦ 上边是尖；黑：♣ 两侧有凹口、♠ 两侧平滑。"""
    if colour == "black":
        n = notch(m)
        return ("♣" if n > CLUB_NOTCH else "♠"), min(1.0, abs(n - CLUB_NOTCH) / 0.06)
    top = m[:max(1, m.shape[0] // 5)].sum(1).max() / max(1, m.shape[1])
    return ("♥" if top > 0.6 else "♦"), min(1.0, abs(top - 0.6) / 0.25)


GLYPH = 24  # 存花色样子用的边长


def glyph(m: np.ndarray) -> np.ndarray:
    return cv2.resize(m.astype(np.float32), (GLYPH, GLYPH), interpolation=cv2.INTER_AREA)


SUITS = ("♠", "♥", "♣", "♦")


class SuitBook:
    """这款游戏的花色长什么样：认得有把握的存下来，拿不准的和存的比（每款游戏画法不同，梅花黑桃常混）。

    on_new(花色, 样子, 截下来的那块图)：新存了一个样子时叫一下，调用方拿去写进「画面上的东西」。"""

    SURE = 0.6  # 形状把握到这么多才存
    KEEP = 6  # 每种花色存几个样子

    def __init__(self, looks: dict[str, list[np.ndarray]] | None = None, on_new=None):
        self.looks: dict[str, list[np.ndarray]] = looks or {}
        self.on_new = on_new

    def suit(self, img: np.ndarray, s: Part) -> str:
        m = suit_mask(img, s)
        guess, sure = suit_by_shape(m, s[4])
        g = glyph(m)
        rivals = ("♥", "♦") if s[4] == "red" else ("♣", "♠")
        scores = {k: min(float(np.abs(g - v).mean()) for v in self.looks[k]) for k in rivals if self.looks.get(k)}
        if scores and min(scores.values()) < SAME_LOOK:  # 和存的样子几乎一样：照存的（你改过的也在这里生效）
            return min(scores, key=lambda k: scores[k])
        if sure >= self.SURE:
            got = self.looks.setdefault(guess, [])
            if len(got) < self.KEEP:
                got.append(g)
                if self.on_new is not None:
                    x0, y0, x1, y1 = (int(v) for v in s[:4])
                    self.on_new(guess, g, img[y0:y1, x0:x1].copy())
            return guess
        return min(scores, key=lambda k: scores[k]) if scores else guess

    def to_json(self) -> dict[str, list[list[float]]]:
        return {k: [v.round(3).flatten().tolist() for v in vs] for k, vs in self.looks.items()}

    @classmethod
    def from_json(cls, d: dict) -> SuitBook:
        return cls({k: [np.array(v, np.float32).reshape(GLYPH, GLYPH) for v in vs] for k, vs in (d or {}).items()})


SAME_LOOK = 0.04  # 和存的样子平均差这么少 = 同一个画法（实测不同花色最近 0.068）
