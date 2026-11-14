"""唯一的价值函数（value function）：所有模板共用同一个公式、同一组权重。"""
from dataclasses import dataclass

from .base import Measures


@dataclass
class Weights:
    margin: float = 3.0      # 离输远近：越近扣得越狠（凸函数）
    mobility: float = 2.0    # 余地
    progress: float = 1.0    # 离目标
    reward: float = 1.5      # 得分（log 压缩，不同游戏的分数尺度不一样）


DEFAULT = Weights()
DEAD = -1e6
REWARD_CLIP = 5.0    # 归一化以后单步得分最多算几倍


def value(m: Measures, w: Weights = DEFAULT, scale: float = 1.0) -> float:
    """scale：这个游戏平常一步得多少分（奖励归一化 reward normalization）。得分按它换算成统一尺度，
    不同游戏分数大小不一样也能共用一组权重，又不把「消 3 块」和「消 9 块」压成差不多。"""
    if m.dead:
        return DEAD
    danger = (1.0 - max(0.0, min(1.0, m.margin))) ** 3          # 离输越近，扣分涨得越快
    r = max(-REWARD_CLIP, min(REWARD_CLIP, m.reward / max(scale, 1e-6)))
    return -w.margin * danger * 10 + w.mobility * m.mobility + w.progress * m.progress + w.reward * r
