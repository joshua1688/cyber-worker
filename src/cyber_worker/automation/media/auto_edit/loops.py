"""画面在打转（没有执行记录的视频用）：同一个画面隔一会儿又回来，而且来回了好几圈（A → … → A → … → A），
中间没人说话：前面几圈是白转的，只留最后一圈。只回来一次不算（切出去办了件事再回来很常见）。"""
from __future__ import annotations

import numpy as np

from .disfluency import Cut
from .signals import STEP, Visual

KIND = "loop"        # 剪辑记录里的类别：打转
SAME = 6.0           # 缩略图平均灰度差不超过这个算同一个画面
AWAY = 20.0          # 中间离开过：有一帧和它差这么多
LOOP_MIN = 4.0       # 一圈至少这么久（再短是闪一下）
LOOP_WIN = 60.0      # 一圈最长看多久
ROUNDS = 2           # 至少回来几次才算打转
TALK_PAD = 0.5       # 说话前后这么近不下刀


def _talking(sentences: list[dict], a: float, b: float) -> bool:
    return any(s.get("text") and s["start"] - TALK_PAD < b and s["end"] + TALK_PAD > a for s in sentences)


def loops(vis: Visual, sentences: list[dict]) -> list[Cut]:
    look = vis.look.astype(np.float32)
    n = len(look)
    if n < 3 or look.ndim != 3:
        return []
    near, far = max(1, int(LOOP_MIN / STEP)), max(2, int(LOOP_WIN / STEP))
    out: list[Cut] = []
    i = 0
    while i < n - near:
        back, j = [], i
        while True:  # 从 j 往后找下一次回到 i 的样子（中间离开过）
            seg = look[j + 1:min(n, j + far)]
            if not len(seg):
                break
            d = np.abs(seg - look[i]).mean(axis=(1, 2))
            away = np.maximum.accumulate(d) > AWAY
            hit = np.nonzero((d <= SAME) & away & (np.arange(len(d)) + 1 >= near))[0]
            if not len(hit):
                break
            j = j + 1 + int(hit[0])
            back.append(j)
        if len(back) >= ROUNDS:
            a, b = float(vis.ts[i]), float(vis.ts[back[-2]])  # 留最后一圈（back[-2] → back[-1]）
            if not _talking(sentences, a, b):
                out.append(Cut(round(a, 3), round(b, 3), KIND, f"来回转了 {len(back)} 圈"))
                i = back[-1]
                continue
        i += 1
    return out
