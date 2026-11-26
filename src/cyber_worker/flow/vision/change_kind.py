"""一块画面变成了什么（change classification）：拿变化前后的同一块截图比，说是哪一种变化。不分程序、不分游戏。

种类（按顺序试，先对上的算）：
- move：整块平移（滚动、角色走动），说往哪挪了多少；
- bar：一条颜色变长 / 变短（血条、进度条、经验条），说多长变多长；
- number：前后认出的数字不一样（分数、金币、血量数字），说从几到几、加减多少；
- text：前后认出的字不一样（「加载中」→「保存成功」）；
- appear / disappear：盖上来一块新内容（弹窗、提示、菜单），或者不见了；
- content：别的变化（图变了），只说变了。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

MOVE_RESPONSE = 0.35  # 相位相关的峰值到这么高才算整块平移
MOVE_MIN = 4.0        # 挪了不到这么多像素不算挪
MOVE_FIT = 12.0       # 挪回去以后平均每像素还差这么多以内，才算「只是挪了」
BAR_ASPECT = 3.0      # 长宽比到这么多才可能是一条
BAR_SAT = 80          # 饱和度到这么高的颜色才算条的颜色（灰、黑、白的底不算）
BAR_CHANGE = 0.04     # 长度变了这么多（占整条区域）才说
APPEAR_DIFF = 12.0    # 前后平均差到这么多才算换了一块内容
APPEAR_EDGE = 1.4     # 边缘、纹理多了这么多倍 = 盖上来新东西；少了这么多倍 = 不见了
_NUM = re.compile(r"[-+]?\d+(?:\.\d+)?")


@dataclass(frozen=True)
class Kind:
    kind: str      # move | bar | number | text | appear | disappear | content
    detail: str    # 一句话：给模型、给页面看
    delta: float = 0.0  # 数字 / 条的变化量（加血是正、掉血是负）；别的种类是 0


def _gray(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img


def _moved(before: np.ndarray, after: np.ndarray) -> Kind | None:
    a, b = _gray(before).astype(np.float32), _gray(after).astype(np.float32)
    if min(a.shape) < 16 or float(np.std(a)) < 3:
        return None
    win = cv2.createHanningWindow(a.shape[::-1], cv2.CV_32F)
    (dx, dy), response = cv2.phaseCorrelate(a.copy(), b.copy(), win)  # 它会改动传进去的图：给副本
    dx, dy = round(dx), round(dy)  # 画面上的挪动是整像素的；按整数挪回去，边上才不会多出插值的半行
    if response < MOVE_RESPONSE or (dx * dx + dy * dy) ** 0.5 < MOVE_MIN:
        return None
    shift = np.float32([[1, 0, dx], [0, 1, dy]])
    back = cv2.warpAffine(a, shift, a.shape[::-1])
    h, w = a.shape
    x0, x1 = max(0, dx), min(w, w + dx)
    y0, y1 = max(0, dy), min(h, h + dy)
    if x1 - x0 < 8 or y1 - y0 < 8 or float(np.mean(np.abs(back[y0:y1, x0:x1] - b[y0:y1, x0:x1]))) > MOVE_FIT:
        return None
    way = ("下" if dy > 0 else "上") if abs(dy) >= abs(dx) else ("右" if dx > 0 else "左")
    return Kind("move", f"往{way}挪了 {max(abs(dx), abs(dy))} 像素")


def _fill(img: np.ndarray, hue: int | None, along_x: bool) -> tuple[float, int | None]:
    """这块里颜色最多的那条（饱和的颜色）占了多长（0–1），和它的色相。"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    strong = hsv[:, :, 1] >= BAR_SAT
    if hue is None:
        hues = hsv[:, :, 0][strong]
        if hues.size < 8:
            return 0.0, None
        hue = int(np.bincount((hues // 10).astype(np.int64)).argmax() * 10 + 5)
    near = strong & (np.abs(hsv[:, :, 0].astype(np.int16) - hue) <= 12)
    cover = near.mean(axis=0 if along_x else 1)  # 沿着条的方向，每一列（行）有多少是这个颜色
    return float((cover >= 0.4).mean()), hue


def _bar(before: np.ndarray, after: np.ndarray) -> Kind | None:
    h, w = before.shape[:2]
    if max(w, h) < BAR_ASPECT * min(w, h):
        return None
    along_x = w >= h
    was, hue = _fill(before, None, along_x)
    now, hue2 = _fill(after, hue, along_x)
    if hue is None:  # 变化前没颜色：看变化后有没有一条
        now, hue2 = _fill(after, None, along_x)
        was, _ = _fill(before, hue2, along_x) if hue2 is not None else (0.0, None)
    if (hue2 is None and hue is None) or abs(now - was) < BAR_CHANGE:
        return None
    word = "变长了" if now > was else "变短了"
    return Kind("bar", f"{word}（{round(was * 100)}% → {round(now * 100)}%）", now - was)


def _texts(img: np.ndarray, read: Callable[[np.ndarray], list]) -> str:
    try:
        return " ".join(str(getattr(b, "text", b)).strip() for b in read(img)).strip()
    except Exception:  # noqa: BLE001 —— 认不了字就不按字说
        return ""


def _number(was: str, now: str) -> Kind | None:
    a, b = _NUM.findall(was), _NUM.findall(now)
    if not a or not b or len(a) != len(b):
        return None
    pairs = [(float(x), float(y), x, y) for x, y in zip(a, b, strict=True) if float(x) != float(y)]
    if len(pairs) != 1:  # 只有一个数变了才说得清（好几个一起变：照字说）
        return None
    x, y, sx, sy = pairs[0]
    d = y - x
    step = f"{'+' if d > 0 else ''}{round(d, 2):g}"
    return Kind("number", f"数字 {sx} → {sy}（{step}）", d)


def classify(before: np.ndarray, after: np.ndarray, read: Callable[[np.ndarray], list] | None = None) -> Kind:
    """同一块地方变化前后的两张截图 → 是哪种变化。read = 认字（没有就不按数字、字说）。"""
    if before.shape != after.shape:
        after = cv2.resize(after, (before.shape[1], before.shape[0]))
    for test in (_bar, _moved):  # 条变短和整条往左挪在这一块里看着一样：长条先按条算
        got = test(before, after)
        if got is not None:
            return got
    if read is not None:
        was, now = _texts(before, read), _texts(after, read)
        if was != now:
            got = _number(was, now)
            if got is not None:
                return got
            if was and now:
                return Kind("text", f"「{was[:30]}」变成了「{now[:30]}」")
    diff = float(np.mean(cv2.absdiff(_gray(before), _gray(after))))
    edges = lambda img: float(np.mean(np.abs(cv2.Laplacian(_gray(img), cv2.CV_32F)))) + 1.0  # noqa: E731
    eb, ea = edges(before), edges(after)
    if diff >= APPEAR_DIFF and ea >= APPEAR_EDGE * eb:
        return Kind("appear", "出现了新内容" + (f"「{now[:30]}」" if read is not None and now and not was else ""))
    if diff >= APPEAR_DIFF and eb >= APPEAR_EDGE * ea:
        return Kind("disappear", "原来的内容不见了")
    return Kind("content", "变了")
