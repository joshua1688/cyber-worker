"""游戏智能体的子进程入口：python -m cyber_worker.game.play 程序名 局数

工作室（automation/live.py 的 play_game）启动它、读它的输出、「停下」时结束整个进程组。
输出一行一条：以 EVENT 开头的是给工作室的 JSON（{"round": n, "score": s} / {"say": 大白话} / {"tell": 文字} / {"end": {...}}），
其余是智能体边玩边说的调试日志，只进日志文件和出错说明；页面上只显示 say（plain.plain 翻过的）。
"""

from __future__ import annotations

import json
import re
import sys
import time

from cyber_worker.game import entity_model
from cyber_worker.game.plain import tagged

EVENT = "@cw "
SPOT_FRESH = 1.0  # 高光的位置记下后这么多秒内说的那句才带上
ROUND = re.compile(r"^第 (\d+) 局(?:结束)?：(?:走了 \d+ 步，)?得分 (-?\d+)")
TELL = "停下不玩了，告诉用户："
KEEP_LOGS = 20  # 留最近几次的完整输出
LOG_STEM = None  # 这一次的日志（不带后缀）：开局那张画面存成同名 .png


def emit(**kw) -> None:
    sys.stdout.write(EVENT + json.dumps(kw, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class _Tee:
    """输出照常给工作室，同时整份记进 user_data/game/tmp/play-时间-程序.log：玩得不对时照着查。"""

    def __init__(self, *outs):
        self.outs = outs

    def write(self, text):
        for o in self.outs:
            o.write(text)
        return len(text)

    def flush(self):
        for o in self.outs:
            o.flush()


def _log_to_file(app: str) -> None:
    import time

    from .paths import TMP

    for kind in ("log", "png"):
        for old in sorted(TMP.glob(f"play-*.{kind}"))[:-KEEP_LOGS]:
            old.unlink(missing_ok=True)
    global LOG_STEM
    LOG_STEM = TMP / f"play-{time.strftime('%Y%m%d-%H%M%S')}-{app}"
    f = open(LOG_STEM.with_suffix(".log"), "w", encoding="utf-8", buffering=1)
    sys.stdout = _Tee(sys.stdout, f)
    sys.stderr = _Tee(sys.stderr, f)


def main(argv: list[str]) -> int:
    if not argv:
        print("用法：python -m cyber_worker.game.play 程序名 [局数]", file=sys.stderr)
        return 2
    app, rounds = argv[0], int(argv[1]) if len(argv) > 1 else 3
    _log_to_file(app)
    from .agent import GameAgent

    try:
        agent = GameAgent(app)
    except SystemExit as e:  # 找不到窗口
        emit(tell=f"没找到「{app}」的窗口：{e}")
        return 1
    try:  # 开局看到的那张：玩得不对时先看它拿到的画面对不对
        import cv2

        cv2.imwrite(str(LOG_STEM.with_suffix(".png")), agent.win.grab()[:, :, ::-1])
    except Exception as e:
        print(f"存开局画面失败：{e}", flush=True)
    agent.debug_stem = LOG_STEM
    say = agent.say

    def said(text: str) -> None:
        say(text)
        if got := tagged(text):  # 大白话；得分 / 输了这些场合带上 moment 和精简版，页面按人格加口气
            if got.get("moment") and (spot := entity_model.SPOT) and time.monotonic() - spot["t"] < SPOT_FRESH:
                got = {**got, "at": list(spot["at"])}  # 高光在窗口里的位置：直播画面在那里闪一下
            emit(**got)
        if m := ROUND.match(text):
            emit(round=int(m.group(1)), score=int(m.group(2)))
        elif text.startswith(TELL):
            emit(tell=text[len(TELL):])

    agent.say = said
    agent.hook = emit  # 每局开始（start）、在等模型（doing）：页面上那一步跟着变
    out = agent.run(rounds)
    emit(end={"results": out if isinstance(out, list) else None, "told": getattr(agent, "told_user", None)})
    return 0


def _stopped(signum, _frame) -> None:
    """被叫停（工作室发 SIGTERM）：先把还按着的键松开再走。"""
    from . import env

    env.release_all()
    sys.exit(128 + signum)


if __name__ == "__main__":
    import atexit
    import signal

    from . import env as _env

    atexit.register(_env.release_all)  # 出错退出也松开
    signal.signal(signal.SIGTERM, _stopped)
    sys.exit(main(sys.argv[1:]))
