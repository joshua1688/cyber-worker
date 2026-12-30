"""核对（verification）：动手以后，结果和预想的一样吗。所有工具用同一个核对，不各自判断。

级联（cascade），由快到慢，有把握就停，拿不准才往下一层：
1. 画面检测（几毫秒）：像素、模板比对（同一张图缩小一圈、加了勾也找得到）；
2. 以图搜图（十几毫秒）：内容像不像（engine/ports/embed.ImageEmbedder）；
3. 大模型（几秒）：把动手前后的两张小图给它看，问一句。
每个结论都带上是谁、凭什么判断的（Verdict.by / why），出了错查得到是哪一层判错了。
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass

import numpy as np

SHRINKS = (1.0, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7)  # 选中的格子常缩小一圈：动手前的图按这几档缩小去找
SAME_PICTURE = 0.75  # 缩小后的原图在动手后那一块里比对到这么像：还是那张图
PLAIN = 8.0  # 灰度标准差小于这个：几乎是纯色，比对不出
SHRUNK_NEW = 0.3  # 没有以图搜图时：缩小比对低于这个就是换了内容
UNSURE = (0.6, 0.95)  # 以图搜图的分数在这中间：拿不准，问模型
SWAP_SIM = 0.88  # 模型也答不上来时：以图搜图低于这个算换了内容（闯关页实测打勾 0.89–0.98，换新图 0.04–0.86）


@dataclass(frozen=True)
class Verdict:
    """核对的结论。outcome：same（还是那样东西，只是选上 / 变了样子）、replaced（换成了别的内容）、unsure。"""
    outcome: str
    by: str      # 谁判断的：template / features / model / threshold
    why: str = ""


def shrunk_match(before: np.ndarray, after: np.ndarray) -> float | None:
    """把动手前的图按几档缩小，去动手后的那一块里找（模板比对）：最像的分数（-1～1）；原来几乎是纯色就是 None。
    只拿原图中间那一块去找：边上常被勾、边框、圆角挡住。"""
    import cv2
    g0 = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY) if before.ndim == 3 else before
    g1 = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY) if after.ndim == 3 else after
    if float(g0.std()) < PLAIN:
        return None
    best = -1.0
    for f in SHRINKS:
        small = cv2.resize(g0, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        h, w = small.shape[:2]
        core = small[h // 6:h - h // 6, w // 6:w - w // 6]
        if core.shape[0] < 8 or core.shape[1] < 8 or core.shape[0] > g1.shape[0] or core.shape[1] > g1.shape[1]:
            continue
        best = max(best, float(cv2.matchTemplate(g1, core, cv2.TM_CCOEFF_NORMED).max()))
        if best >= SAME_PICTURE:
            break
    return best


class Verifier:
    """一个任务一个。embedder：以图搜图（没有就跳过这一层）；ask：问模型（两张 png 字节 → 还是那样东西 True /
    换了 False / 看不出 None；没有就跳过这一层）。"""

    def __init__(self, embedder: Callable[[], object | None] = lambda: None,
                 ask: Callable[[bytes, bytes], bool | None] | None = None) -> None:
        self.embedder, self.ask = embedder, ask

    def replaced(self, before: np.ndarray, after: np.ndarray) -> Verdict:
        """动手前后的同一块：还是那样东西（选上了、打了勾、缩小一圈、变了色），还是整块换成了别的内容。"""
        match = shrunk_match(before, after)
        if match is not None and match >= SAME_PICTURE:
            return Verdict("same", "template", f"动手前的图在动手后找得到（{match:.2f}）")
        sim = None
        if (embedder := self.embedder()) is not None:
            with suppress(Exception):  # 以图搜图用不了：往下走
                v = embedder.arrays([before, after])
                sim = float(v[0] @ v[1])
        if sim is not None and sim < UNSURE[0]:
            return Verdict("replaced", "features", f"内容不像（{sim:.2f}）")
        if sim is not None and sim > UNSURE[1]:
            return Verdict("same", "features", f"内容几乎一样（{sim:.2f}）")
        if sim is None and match is not None and match < SHRUNK_NEW:
            return Verdict("replaced", "template", f"动手前的图在动手后找不到（{match:.2f}）")
        if self.ask is not None:  # 程序拿不准：问模型
            import cv2
            with suppress(Exception):
                said = self.ask(cv2.imencode(".png", before)[1].tobytes(), cv2.imencode(".png", after)[1].tobytes())
                if said is not None:
                    return Verdict("same" if said else "replaced", "model", "程序拿不准，模型看了两张图")
        if sim is not None:
            return Verdict("replaced" if sim < SWAP_SIM else "same", "threshold", f"按门槛（{sim:.2f}）")
        return Verdict("unsure", "threshold", "看不出来")
