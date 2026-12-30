"""画面接没接上（image coherence）：一根滑块带着画面的几部分各动各的（里外两圈各转各的、上下两条各滑各的），
对上了，几部分之间的接缝两侧就连贯，图就完整了。

一根滑块带出来的动只有两种：绕一个中心转，或者沿一个方向平移。转的先按极坐标展开，就和平移一样了：
画面变成「沿着动的方向 × 横着」的一张，接缝是横着某一处不动的那条线。每张量出接缝两侧沿动的方向错开多少，
错开量随滑块位置成一条直线，直线过 0 的那一点就是对上了。不认具体的形状、也不认是哪一种题。"""

from __future__ import annotations

import itertools

import numpy as np

FIT = 0.6  # 至少这么多张的错开量落在一条直线上，才算看出了规律
TOL = 0.025  # 落在直线上：差不过沿动的方向那一圈 / 那一行长度的这么多
TURN = 0.25  # 从头滑到尾，两侧至少错开那一圈 / 那一行长度的这么多：一起动、没错开的（整张转、调亮度）不算
GAP = 0.08  # 接缝两侧最多各隔开横向长度的这么多再比（接缝上常画着一道描边，要跳过它）
SIDE = 200  # 量之前缩到长边这么多像素
MOVING = 8.0  # 各张之间这一点变化（标准差）超过它算在动
CHECK = 3  # 挑中的那张，接缝两侧原样比的相关系数要排在前这么多张里
AGREE = 0.03  # 几道接缝量出的对上位置差不过滑轨的这么多，算同一个说法
LEAD = 0.6  # 票数最多的说法至少占这么多才信


def _gray(c: np.ndarray) -> np.ndarray:
    return c.astype(np.float32).mean(axis=2) if c.ndim == 3 else c.astype(np.float32)


def _changing(frames: list[np.ndarray]) -> np.ndarray:
    return np.stack([_gray(f) for f in frames]).std(axis=0) > MOVING


def _small(frames: list[np.ndarray]) -> list[np.ndarray]:
    """缩到长边 SIDE 再量（量的是错开的比例，和大小无关；大图慢得多）。"""
    import cv2
    k = SIDE / max(frames[0].shape[:2])
    return frames if k >= 1 else [cv2.resize(f, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) for f in frames]


def _views(frames: list[np.ndarray]) -> list[tuple[list[np.ndarray], bool]]:
    """把各张展开成「沿着动的方向（第 0 维）× 横着（第 1 维）」的样子：转的按极坐标展开（一圈首尾相接），
    平移的转到沿第 0 维。两种都试，回 [(展开的各张, 首尾相接没有)]。"""
    import cv2
    out: list[tuple[list[np.ndarray], bool]] = []
    moving = _changing(frames)
    ys, xs = np.nonzero(moving)
    if len(xs) < 50:
        return out
    cx, cy = float(xs.mean()), float(ys.mean())
    h, w = moving.shape
    # 展开到画面边上（只转里圈时，外圈不动，也要展开进来才比得到接缝外侧）
    r = min(cx, cy, w - 1 - cx, h - 1 - cy)
    if r > 20:  # 转：绕着动的那一块的中心展开，行 = 角度，列 = 半径
        n = max(64, int(r))
        out.append(([cv2.warpPolar(f, (n, 360), (cx, cy), r, cv2.WARP_POLAR_LINEAR) for f in frames], True))
    # 平移：相邻两张之间的光流，在动的地方取中位数，就是动的方向；把它转到竖着（沿第 0 维）
    u8 = [np.clip(_gray(f), 0, 255).astype(np.uint8) for f in frames]
    flows = [cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 3, 15, 3, 5, 1.2, 0)[moving]  # type: ignore[call-overload]
             for a, b in itertools.pairwise(u8)]
    v = np.median(np.concatenate(flows), axis=0) if flows else np.zeros(2)
    if float(np.hypot(*v)) > 0.5:
        angle = float(np.degrees(np.arctan2(v[0], v[1])))  # 转多少度，动的方向就竖过来（不动的那部分也留着）
        m = cv2.getRotationMatrix2D((w / 2, h / 2), -angle, 1.0)
        out.append(([cv2.warpAffine(f, m, (w, h), borderMode=cv2.BORDER_REPLICATE) for f in frames], False))
    return out


def _offset(a: np.ndarray, b: np.ndarray, ring: bool) -> float:
    """沿第 0 维的两条像素错开了多少（占那一条长度的比例，-0.5～0.5）：互相关最大处。"""
    a, b = a.reshape(len(a), -1).astype(np.float32), b.reshape(len(b), -1).astype(np.float32)
    a, b = a - a.mean(axis=0), b - b.mean(axis=0)
    n = len(a)
    size = n if ring else 2 * n  # 不首尾相接的补零，不让一头绕到另一头
    xc = np.fft.irfft(np.fft.rfft(a, size, axis=0) * np.conj(np.fft.rfft(b, size, axis=0)), n=size, axis=0).sum(axis=1)
    if not ring:  # 错开越多重叠越少：按重叠的长度折算
        lags = np.arange(size)
        overlap = np.where(lags < n, n - lags, lags - n)
        xc = np.where(overlap > n // 3, xc / np.maximum(overlap, 1), -np.inf)
    i = int(xc.argmax())
    return float(i if i <= size // 2 else i - size) / n


def _wrap(x, ring: bool):
    return (np.asarray(x) + 0.5) % 1.0 - 0.5 if ring else np.asarray(x)


def _line(d: np.ndarray, pos: np.ndarray, ring: bool) -> tuple[float, float, int] | None:
    """最多张落在上面的直线 d = d0 + s·pos（首尾相接的按一圈算），回 (d0, s, 落在上面的张数)。"""
    best = None
    for i, j in itertools.combinations(range(len(d)), 2):
        if pos[j] == pos[i]:
            continue
        s = float(_wrap(d[j] - d[i], ring)) / (pos[j] - pos[i])
        d0 = d[i] - s * pos[i]
        hit = int((np.abs(_wrap(d - (d0 + s * pos), ring)) <= TOL).sum())
        if best is None or hit > best[2]:
            best = (float(d0), s, hit)
    return best


def fit_zero(frames: list[np.ndarray], at: list[float] | None = None) -> float | None:
    """两侧正好对上的那一点（和 at 同一种单位；不给 at 就按第几张算）。看不出这样的规律回 None（交给模型）。"""
    if len(frames) < 4 or any(f.shape != frames[0].shape for f in frames):
        return None
    raw = np.arange(len(frames), dtype=float) if at is None else np.asarray(at, dtype=float)
    span = float(raw.max() - raw.min())
    if span <= 0:
        return None
    pos = (raw - raw.min()) / span  # 0～1
    frames = _small(frames)
    votes: list[tuple[int, float]] = []  # 每一道可能的接缝：(落在直线上的张数, 过 0 的位置 0～1)
    for views, ring in _views(frames):
        n = views[0].shape[1]
        for g in range(2, max(3, round(GAP * n)) + 1):
            for k in range(g + n // 6, n - g - n // 12, 2):  # 太靠一边的不当接缝（极坐标的圆心附近太挤、最外一圈常是边框）
                d = np.array([_offset(v[:, k - g], v[:, k + g], ring) for v in views])
                fit = _line(d, pos, ring)
                if fit is None or abs(fit[1]) < TURN or fit[2] < FIT * len(frames):
                    continue
                d0, s, hit = fit
                inl = np.abs(_wrap(d - (d0 + s * pos), ring)) <= TOL
                # 直线过 0 的那一点（首尾相接的，取落在滑轨上、离错开最少那张最近的一处）
                near = pos[int(np.argmin(np.abs(_wrap(d0 + s * pos, ring))))]
                zero = near - float(_wrap(d0 + s * near, ring)) / s
                if not -0.02 <= zero <= 1.02 or not (pos[inl] < zero).any() or not (pos[inl] > zero).any():
                    continue  # 过 0 的那一点两边都要有量准的张：外推出来的不算
                # 核对：离那一点最近的那张，接缝两侧不错开时就该是最接得上的几张之一
                pick = int(np.argmin(np.abs(pos - zero)))
                joined = np.array([_corr(v[:, k - g], v[:, k + g]) for v in views])
                if joined[pick] < np.sort(joined)[-CHECK]:
                    continue
                votes.append((hit, min(max(zero, 0.0), 1.0)))
    if not votes:
        return None
    # 真正的接缝附近几条（隔开不同距离、挪一两个像素）都会量出同一点；碰巧排成直线的各说各的。按票数挑
    best, weight = 0.0, 0
    for _, z in votes:
        w = sum(h for h, z2 in votes if abs(z2 - z) <= AGREE)
        if w > weight:
            best, weight = float(np.median([z2 for _, z2 in votes if abs(z2 - z) <= AGREE])), w
    if weight < LEAD * sum(h for h, _ in votes):
        return None  # 几种说法差不多：拿不准
    return float(raw.min() + best * span)


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a.reshape(len(a), -1).astype(np.float32), b.reshape(len(b), -1).astype(np.float32)
    a, b = a - a.mean(axis=0), b - b.mean(axis=0)
    den = np.sqrt((a * a).sum(axis=0) * (b * b).sum(axis=0))
    return float(np.mean(np.where(den > 1e-6, (a * b).sum(axis=0) / np.maximum(den, 1e-6), 0.0)))


def most_joined(frames: list[np.ndarray], at: list[float] | None = None) -> int | None:
    """接得最上的那张（下标，0 开始）：离 fit_zero 那一点最近的；看不出来回 None。"""
    raw = np.arange(len(frames), dtype=float) if at is None else np.asarray(at, dtype=float)
    zero = fit_zero(frames, at)
    return None if zero is None else int(np.argmin(np.abs(raw - zero)))
