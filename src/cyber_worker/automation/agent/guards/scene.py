"""换场检测（scene change → 旧观察作废）：放大看过的每一块记下位置和样子；动手之后再看那几块，
有一块明显变了（换了新题、翻到新的内容），之前看到的、想的就是上一场的。
在记录末尾插一条分界线，让模型只按分界线之后看到的做；已经发出去的历史不动（改了中间，本地服务器要从头重读）。
字读得到的换题由 screen.Reread 按字认；这里按画面认，字读不到的（画在图上的题目）也认得出。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

THUMB = 96  # 记样子用的小图边长
INK = 25  # 一个点和底色差这么多算画了东西；两张图同一个点差这么多算变了
CHANGED = 0.05  # 画了东西的点里变了这么多算换场：比「整块变了多少」准，题目多是白底细线，整块看一次只变一两成
KEEP = 6  # 最多记几块
# 实测 IQ 测试录像（题目那一块）：换题 0.06–1.0，没换题、刚点下选项都是 0

SCENE_NOTE = ("—— 分界线：你之前放大看过的「{what}」那块已经变了（多半换了新题 / 新内容）。"
              "这条以上看到的、你自己想的都是之前的，只当参考，不要套到现在的画面上；要用就重新看 ——")


@dataclass
class Looked:
    label: str
    box: tuple[int, int, int, int]  # 在窗口截图里的像素位置 x0, y0, x1, y1
    shape: tuple[int, int]  # 记的时候整张截图多大：窗口大小变了就不比
    thumb: np.ndarray


def thumb(img: np.ndarray) -> np.ndarray:
    import cv2
    gray = cv2.cvtColor(img[..., :3], cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return cv2.resize(gray, (THUMB, THUMB), interpolation=cv2.INTER_AREA)


def remember(looked: list[Looked], label: str, img: np.ndarray, box: tuple[int, int, int, int]) -> None:
    """放大看了 img 里 box 那一块：记下来，之后好比它变没变。"""
    x0, y0, x1, y1 = box
    part = img[y0:y1, x0:x1]
    if not part.size:
        return
    looked.append(Looked(label, box, img.shape[:2], thumb(part)))
    del looked[:-KEEP]


def changed_share(before: np.ndarray, after: np.ndarray) -> float:
    """画了东西的点（前后两张里和底色不一样的）有多少变了。底色取前一张的中位数。"""
    a, b = before.astype(np.int16), after.astype(np.int16)
    bg = float(np.median(a))
    ink = (np.abs(a - bg) > INK) | (np.abs(b - bg) > INK)
    return float((np.abs(a - b) > INK).sum() / max(1, int(ink.sum())))


def moved_on(looked: list[Looked], img: np.ndarray) -> list[str]:
    """现在的截图里，放大看过的哪几块明显变了：返回它们的名字（没变是空）。"""
    out = []
    for x in looked:
        if img.shape[:2] != x.shape:
            continue
        x0, y0, x1, y1 = x.box
        now = thumb(img[y0:y1, x0:x1])
        if changed_share(x.thumb, now) >= CHANGED:
            out.append(x.label)
    return out
