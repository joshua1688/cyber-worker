"""按助手录像旁边的执行记录（run trace，<录像>.trace.json）剪：比只看画面准。

记录里每一步的 t 是模型想完、开始动手的时刻：读画面和想在 t 之前，动手（act_s）从 t 开始。

- 等模型（wait）：每一步先读画面、再想（read_s + think_s）；放大看、看图这类工具动手的时间也是在等模型看图。
  这些时段画面上没有真的操作；要压时长时先把这些时段连着快进（condense.quicken within），画面不跳。
- 重试（retry）：一步没成、后面几步里同一个工具又做成了：没成的那一步整段删掉，只留成功的那次；
  紧挨着的两步完全一样、而且前一次做完画面没变（idle）：前一次是白做的，删掉。画面变了的不算重复：
  连着往下滚、连着划到下一个视频，做法一样，看到的内容每次都不同。
- 连着的一串操作（burst）：一步里连着做了好几下（steps 这类一口气多个动作的），留着但快一点播完。
"""
from __future__ import annotations

import json

from .disfluency import Cut

WAIT = "wait"                  # 剪辑记录里的类别：等模型
RETRY = "retry"                # 没成又重来的那几次
BURST = "burst"                # 连着的一串操作，加速播
LOOK_TOOLS = {"zoom", "look", "look_whole", "web_search", "web_fetch", "wait_agent", "video_find"}  # 动手时间也是在等模型
WAIT_MIN = 2.0                 # 等这么久以上才算（再短剪了太碎）
WAIT_JOIN = 0.2                # 两段等待隔得这么近算一段（记录的时刻只精确到 0.1 秒）
RETRY_AHEAD = 4                # 没成的一步往后看几步有没有同一个工具做成
BURST_TOOLS = {"steps"}        # 一口气做好几下的工具
BURST_MIN = 3.0                # 连着的一串至少这么长才加速
BURST_SPEED = 2.0              # 连着的一串播几倍速
NAME_KEYS = {"name", "think", "goal", "reply", "strategy"}  # 只是写给人看的字段，不算参数不同


def _timed(trace: dict) -> list[dict]:
    return sorted((s for s in trace.get("steps") or [] if s.get("t") is not None), key=lambda s: s["t"])


def _num(v) -> float:
    try:
        return max(0.0, float(v or 0))
    except (TypeError, ValueError):
        return 0.0


def waits(trace: dict, duration: float) -> list[tuple[float, float]]:
    """每一步在等模型的时段（录像里的秒）。"""
    out: list[list[float]] = []
    for s in _timed(trace):
        t = float(s["t"])
        start = max(0.0, t - _num(s.get("read_s")) - _num(s.get("think_s")))
        end = min(t + (_num(s.get("act_s")) if s.get("tool") in LOOK_TOOLS else 0.0), duration)
        if out and start <= out[-1][1] + WAIT_JOIN:  # 看完图紧接着想下一步：是同一段等待
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [(round(a, 3), round(b, 3)) for a, b in out if b - a >= WAIT_MIN]


def _print(s: dict) -> str:
    raw = s.get("args")
    args = {k: v for k, v in raw.items() if k not in NAME_KEYS} if isinstance(raw, dict) else raw
    return f"{s.get('tool')}|{json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)}"


def retries(trace: dict, duration: float) -> list[Cut]:
    """没成又重来的那几次：从这一步开始到下一步开始，整段删掉。"""
    steps = _timed(trace)
    out = []
    for i, s in enumerate(steps):
        end = float(steps[i + 1]["t"]) if i + 1 < len(steps) else duration
        if end <= float(s["t"]) or s.get("tool") in ("finish", "fail", "ask_user"):
            continue
        later = steps[i + 1:i + 1 + RETRY_AHEAD]
        failed_then_done = s.get("ok") is False and any(
            x.get("tool") == s.get("tool") and x.get("ok") is not False for x in later)
        same_again = (bool(s.get("idle")) and i + 1 < len(steps) and _print(s) == _print(steps[i + 1])
                      and (s.get("did") or "") == (steps[i + 1].get("did") or ""))
        if failed_then_done or same_again:
            what = str(s.get("did") or s.get("tool") or "")
            out.append(Cut(round(float(s["t"]), 3), round(min(end, duration), 3), RETRY, what))
    return out


def bursts(trace: dict, duration: float) -> list[tuple[float, float]]:
    """一口气连着做了好几下的时段：动手那一截。"""
    out = []
    for s in _timed(trace):
        if s.get("tool") not in BURST_TOOLS:
            continue
        a = float(s["t"])
        b = min(a + _num(s.get("act_s")), duration)
        if b - a >= BURST_MIN:
            out.append((round(a, 3), round(b, 3)))
    return out
