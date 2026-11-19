"""横版跑酷评测基准：固定种子在 runner_sim 里跑三种关卡，比较现有底层控制器（往前 6 帧 + 价值网络 + 一步屏蔽）
和通用分层智能体（behavior.ModelAgent：存在性搜索护盾 + 推进 / 拿奖励两个技能）。不劣于基线方可替换（回归门槛）。

    python -m cyber_worker.game.eval.runner_bench [局数] [每局帧数]
"""
import sys

from .. import runner_sim
from ..behavior import ModelAgent
from ..genre.templates.runner import Runner, learned_value
from ..state import from_runner


def hier():
    agent = ModelAgent(Runner(), value=learned_value)
    return lambda s: agent.act(from_runner(s))


def summary(res):
    return {m: {"死亡率": f"{d:.0%}", "金币": round(c, 1), "跑了多远": round(x), "每步毫秒": round(ms, 2)}
            for m, (d, c, x, ms) in res.items()}


if __name__ == "__main__":
    eps = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    ticks = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    modes = runner_sim.TEST + ["random"]
    which = sys.argv[3] if len(sys.argv) > 3 else "both"
    if which in ("both", "baseline"):
        print("baseline", summary(runner_sim.play(runner_sim.fast, modes, eps, ticks)))
    if which in ("both", "hier"):
        print("hier    ", summary(runner_sim.play(hier(), modes, eps, ticks)))
