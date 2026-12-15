"""回合制游戏的统一接口（OpenSpiel 那一类 API）：牌、棋、麻将、答题……都实现这一个，搜索、限时、学规则全部共用。

一个局面（State）回答：
  current_player()  轮到谁（座位号）；结束了 TERMINAL
  legal_actions()   现在能做的动作（能当字典键、能比较相等）
  child(action)     做了这个动作以后的局面（不改原局面）
  is_terminal()     结束没有
  returns()         每家这局的得分，0~1（赢 1 输 0，平局 0.5；分伙的游戏同伙同分）
  determinize(rng)  看不到的信息（别人的牌、还没摸的牌）随机补成一种说得通的样子；信息全公开的游戏原样返回
  rollout_action(rng)  往下模拟时用的快速走法；没有更好的就随机挑一个能做的
可选：
  candidates(limit) 动作太多时先看哪几个（按快速走法的喜好排）
"""

from __future__ import annotations

import random
from collections.abc import Hashable, Sequence
from typing import Any, Protocol

TERMINAL = -1


class State(Protocol):
    @property
    def players(self) -> int: ...

    def current_player(self) -> int: ...

    def legal_actions(self) -> Sequence[Hashable]: ...

    def child(self, action: Any) -> State: ...  # Any：每款游戏的动作类型自己定

    def is_terminal(self) -> bool: ...

    def returns(self) -> Sequence[float]: ...

    def determinize(self, rng: random.Random) -> State: ...

    def rollout_action(self, rng: random.Random) -> Any: ...
