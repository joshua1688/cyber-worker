"""跑酷 / 横版平台（runner / platformer）：小恐龙、跑酷、Flappy 这一类。

动作 = 不动 / 跳 / 蹲（在空中时跳和蹲都没用，只剩不动）；前向模型 = side.step（重力、跳跃弧线、画面滚动）。
度量（和别的模板同一套意思）：
  margin   离撞上还有多远：最近一个会撞上的东西还有几帧到我面前（看得见的范围归一）
  mobility 余地：接下来各种动作里，有几种撑得过下一小段（还剩多少条活路）
  progress 离最近的金币多近
  reward   这一步拿到的金币
"""
from ... import runner_sim
from ..base import Measures

LOOK = 6          # 判断「这个动作撑不撑得过」往后看几帧


class Runner:
    name = "runner"
    idle = "none"
    depth = 3     # 跳一次要在空中好几帧：多看几层

    def actions(self, s):
        return ["none"] if s.air >= 0 else ["none", "jump", "crouch"]

    def step(self, s, a):
        x = s.copy()
        before = x.score
        runner_sim.step(x, a)
        return x, float(x.score - before), bool(x.dead)

    def chance(self, s):
        return [s]

    def measure(self, s, reward=0.0, dead=False) -> Measures:
        if dead:
            return Measures(0, 0, 0, reward, True)
        danger = [t.x for t in s.things if t.kind != "coin" and t.x >= 0]
        near = min(danger, default=runner_sim.VIEW)
        margin = min(1.0, near / (runner_sim.VIEW / 2))
        alive = 0
        for a in self.actions(s):                    # 余地：哪几种动作往后 LOOK 帧（之后一直不动）还活着
            x = s.copy()
            runner_sim.step(x, a)
            for _ in range(LOOK):
                if x.dead:
                    break
                runner_sim.step(x, "none" if x.air >= 0 else ("jump" if any(0 <= t.x <= x.speed * 2 and t.kind != "coin" for t in x.things) else "none"))
            alive += not x.dead
        mobility = alive / len(self.actions(s))
        coins = [t.x for t in s.things if t.kind == "coin" and t.x >= 0]
        progress = 1.0 / (1 + min(coins)) if coins else 0.0
        return Measures(margin=margin, mobility=mobility, progress=progress, reward=reward)


def learned_value(s) -> float:
    """这一类学过的价值网络（runner_sim），换成和得分同一单位（训练时一枚金币记 EAT 分）。"""
    return runner_sim.value(s) / runner_sim.EAT
