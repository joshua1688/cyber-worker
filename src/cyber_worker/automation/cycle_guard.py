"""打转守卫（oscillation / cycle detection）：动手的结果来回变，或者同样的动作做了又回到老样子，就是在打转。

每一下动作记两样：做了什么（key：对哪里、做什么）和做完以后那里的样子（look：缩小的灰度图，或一串字）。
- 来回变：同一个 key，样子 A → B → A（选上、取消、又选上）；
- 原地转：同一个 key、同一个样子，第 REPEAT 次出现（做了又回到老样子）。
工具里面的循环（格子题复查、拖了又拖）和工具外面一步步的动作都用它；发现了就停，照实说是哪里在来回变。
"""
from __future__ import annotations

import numpy as np

SAME_LOOK = 12.0  # 两次的样子平均每格差不到这么多（缩小的灰度图），算同一个样子
REPEAT = 3        # 同一个动作、同一个样子出现这么多次：原地转


def _same(a, b) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    return a.shape == b.shape and float(np.mean(np.abs(a.astype(np.float32) - b.astype(np.float32)))) < SAME_LOOK


class CycleGuard:
    """一个任务（或一次工具里面的循环）一个。note 返回打转的说明（空 = 没打转）。"""

    def __init__(self) -> None:
        self.looks: dict[str, list] = {}

    def note(self, key: str, look, label: str = "") -> str:
        """记下这一下：key 认是不是同一个动作，label 是说给人看的名字（不给就用 key）。"""
        if look is None:
            return ""
        name = label or key
        seen = self.looks.setdefault(key, [])
        seen.append(look)
        if len(seen) >= 3 and _same(seen[-1], seen[-3]) and not _same(seen[-1], seen[-2]):
            return f"{name}：做完又变回了上上次的样子（来回在变，像是选上又取消）"
        if sum(_same(look, x) for x in seen) >= REPEAT:
            return f"{name}：做了 {len(seen)} 次，又回到了之前的样子（原地打转）"
        return ""

    def forget(self, key: str) -> None:
        """那里换成了新内容（换了一批图、刷新了）：以前的样子不算了。"""
        self.looks.pop(key, None)
