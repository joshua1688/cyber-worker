"""学习曲线（learning curve）：同一个游戏连玩 N 局，看是不是越玩越好；和底线比，过了门槛才换新的。

用业界常见的看法：前几局和后几局的平均、中位数、最好一局、趋势（Theil–Sen 斜率：两两之间斜率的中位数，
不怕一两局特别长或特别短）。玩的是什么、量的是活了几秒还是得分都行，只要越大越好。

    python -m cyber_worker.game.eval.learning_curve 日志...            # 看几次实机记录的曲线
    python -m cyber_worker.game.eval.learning_curve 日志... --vs 底线名  # 和 baselines.json 里的底线比
"""

from __future__ import annotations

import json
import re
import statistics
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

BASELINES = Path(__file__).with_name("baselines.json")
EDGE = 3  # 「前几局」「后几局」各看这么多局（局数少时按三分之一）
ROUND_LINE = re.compile(r"第 (\d+) 局结束：活了 ([\d.]+) 秒")


@dataclass
class Curve:
    rounds: list[float]
    first: float  # 前几局平均
    last: float  # 后几局平均
    median: float
    best: float
    trend: float  # 每多玩一局平均多多少（Theil–Sen 斜率）

    def line(self) -> str:
        return (f"{len(self.rounds)} 局：前 {self.first:.1f} → 后 {self.last:.1f}，中位 {self.median:.1f}，"
                f"最好 {self.best:.1f}，每局 {self.trend:+.2f}")


def curve(rounds: Sequence[float]) -> Curve:
    xs = [float(r) for r in rounds]
    if not xs:
        return Curve([], 0.0, 0.0, 0.0, 0.0, 0.0)
    k = max(1, min(EDGE, len(xs) // 3))
    slopes = [(xs[j] - xs[i]) / (j - i) for i, j in combinations(range(len(xs)), 2)]
    return Curve(xs, statistics.fmean(xs[:k]), statistics.fmean(xs[-k:]), statistics.median(xs), max(xs),
                 statistics.median(slopes) if slopes else 0.0)


def passes(new: Curve, base: Curve) -> tuple[bool, str]:
    """回归门槛：后几局平均和中位数都不比底线差。返回 (过没过, 说明)。"""
    bad = [name for name, a, b in (("后几局", new.last, base.last), ("中位数", new.median, base.median)) if a < b]
    if bad:
        return False, "不如底线：" + "、".join(f"{n}" for n in bad)
    return True, "不比底线差"


def rounds_in(text: str) -> list[float]:
    """从控制器的日志里读出每局活了几秒（「第 N 局结束：活了 X 秒」）。"""
    return [float(m.group(2)) for m in ROUND_LINE.finditer(text)]


def run(play_round: Callable[[int], float], n: int) -> Curve:
    """在模拟器里连玩 n 局（同一个智能体，让它带着学到的东西玩下一局），返回曲线。"""
    return curve([play_round(i) for i in range(n)])


def baselines() -> dict:
    return json.loads(BASELINES.read_text()) if BASELINES.exists() else {}


def main(argv: list[str]) -> int:
    vs = argv[argv.index("--vs") + 1] if "--vs" in argv else None
    logs = [a for i, a in enumerate(argv) if a != "--vs" and (i == 0 or argv[i - 1] != "--vs")]
    xs = [x for p in logs for x in rounds_in(Path(p).read_text())]
    got = curve(xs)
    print(got.line())
    if vs:
        base = baselines().get(vs)
        if base is None:
            print(f"baselines.json 里没有「{vs}」")
            return 2
        ok, why = passes(got, curve(base["rounds"]))
        print(f"底线「{vs}」：{curve(base['rounds']).line()}\n{why}")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

