"""模板接口：每个玩法大类只实现动作空间、前向模型、局面度量。"""
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Measures:
    """把任何游戏的局面量成同样四个数（都归一到 0~1，越大越好），加上这一步得了多少分、死没死。
    margin   离输还有多远（survival margin）：1 = 很安全，0 = 马上就输
    mobility 余地（mobility / empowerment）：还能去的地方、还剩的选择占全部的多少
    progress 离目标多近：1 = 已到，0 = 很远或没有目标
    reward   这一步的得分变化（原始分，value 里统一压缩）
    dead     这一步之后是否已经输了
    """
    margin: float
    mobility: float
    progress: float = 0.0
    reward: float = 0.0
    dead: bool = False


class Template(Protocol):
    name: str

    def actions(self, state: Any) -> Iterable[Any]:
        """这个局面下能做的动作。"""

    def step(self, state: Any, action: Any) -> tuple[Any, float, bool]:
        """前向模型：做了这个动作以后的局面、这一步得分、是否输了。不改原局面。"""

    def measure(self, state: Any, reward: float = 0.0, dead: bool = False) -> Measures:
        """把局面量成 Measures。"""

    def chance(self, state: Any) -> Iterable[Any]:
        """往前多看一步时，下一个决策点的局面（已知的下一块、轮到自己时）。没有就返回空。"""
