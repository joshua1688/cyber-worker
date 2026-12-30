"""订阅的剩余用量（设置 › 模型服务）：问两家的官方程序，不算一次提问；没登录、读不到就给空的。

一家可能同时有几个额度窗口（5 小时、每周、每月），各算各的；哪个剩得最少，哪个先用完。
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from cyber_worker.engine.ports.llm import LLMCancelled, LLMTooLong
from cyber_worker.infra.llm import subscription

KEEP = 60.0  # 查到的留多久：来回开关列表不重复问
WINDOWS = {300: "5 小时", 1440: "每天", 10080: "每周", 43200: "每月"}  # 窗口长度（分钟）→ 名字
CLAUDE_WINDOWS = {"five_hour": 300, "seven_day": 10080}
_kept: dict[str, tuple[float, list[dict]]] = {}
_lock = threading.Lock()


def _resets(at: float | None) -> str:
    """恢复时间：今天的只写几点，别的带日期。"""
    if not at:
        return ""
    t = datetime.fromtimestamp(at)
    day = "" if t.date() == datetime.now().date() else f"{t.month} 月 {t.day} 日 "
    return f"{day}{t:%H:%M}"


def _window(minutes: object, used: object, at: float | None) -> dict | None:
    if not isinstance(used, int | float):
        return None
    size = int(minutes) if isinstance(minutes, int | float) else 0
    near = min(WINDOWS, key=lambda m: abs(m - size))  # 官方给的每月是 30 或 31 天
    name = WINDOWS[near] if abs(near - size) <= near * 0.05 else "额度"
    return {"name": name, "left": max(0, min(100, round(100 - used))), "resets": _resets(at)}


def _claude(cli: str) -> list[dict]:
    asks = [{"type": "control_request", "request_id": str(i), "request": {"subtype": s}}
            for i, s in enumerate(("initialize", "get_usage"))]
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    got = _reply([cli, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                  "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence"], asks,
                 lambda m: (m.get("response") or {}) if (m.get("response") or {}).get("request_id") == "1" else None, env)
    limits = (got.get("response") or {}).get("rate_limits") or {}
    out = []
    for key, minutes in CLAUDE_WINDOWS.items():
        w = limits.get(key)
        if isinstance(w, dict):
            at = datetime.fromisoformat(w["resets_at"]).timestamp() if w.get("resets_at") else None
            out.append(_window(minutes, w.get("utilization"), at))
    return [w for w in out if w]


def _chatgpt(cli: str) -> list[dict]:
    asks: list[dict] = [{"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "client", "version": "1"}}},
            {"method": "initialized"}, {"id": 2, "method": "account/rateLimits/read"}]
    got = _reply([cli, "app-server"], asks, lambda m: (m.get("result") or {}) if m.get("id") == 2 else None)
    limits = got.get("rateLimits") or {}
    found = [limits.get("primary"), limits.get("secondary")]
    out = [_window(w.get("windowDurationMins"), w.get("usedPercent"), w.get("resetsAt")) for w in found if isinstance(w, dict)]
    return [w for w in out if w]


def _reply(cmd: list[str], asks: list[dict], pick: Callable[[dict], dict | None], env: dict | None = None) -> dict:
    """把几行 JSON 发给官方程序，等到 pick 认出的那一条回答就结束。"""
    got: dict = {}

    def on_line(line: str) -> bool:
        try:
            msg = json.loads(line)
        except ValueError:
            return False
        found = pick(msg) if isinstance(msg, dict) else None
        got.update(found or {})
        return found is not None

    subscription.run_process(cmd, "".join(json.dumps(m) + "\n" for m in asks), subscription.STATUS_TIMEOUT, on_line,
                             keep_open=True, env=env)
    return got


def windows(provider: str) -> list[dict]:
    """[{name 哪种额度, left 还剩百分之几, resets 什么时候恢复}]，短的在前。"""
    with _lock:
        at, kept = _kept.get(provider, (0.0, []))
    if kept and time.monotonic() - at < KEEP:
        return kept
    claude = provider == subscription.CLAUDE
    cli = subscription.claude_cli() if claude else subscription.codex_cli()
    if cli is None:
        return []
    try:
        found = _claude(cli) if claude else _chatgpt(cli)
    except (OSError, ValueError, AttributeError, TypeError, LLMTooLong, LLMCancelled):  # 官方程序换了格式也只是不显示
        return []
    with _lock:
        _kept[provider] = (time.monotonic(), found)
    return found


def every() -> dict[str, list[dict]]:
    """两家一起问。"""
    with ThreadPoolExecutor(len(subscription.SUBSCRIPTIONS)) as pool:
        return dict(zip(subscription.SUBSCRIPTIONS, pool.map(windows, subscription.SUBSCRIPTIONS), strict=True))


def forget(provider: str) -> None:
    """登录、退出以后：可能换了账号，重新问。"""
    with _lock:
        _kept.pop(provider, None)


def spoken(found: list[dict]) -> str:
    """给助手看的一句：「5 小时剩余 95%（02:10 恢复）、每周剩余 66%（…）」。"""
    return "、".join(f"{w['name']}剩余 {w['left']}%" + (f"（{w['resets']} 恢复）" if w["resets"] else "") for w in found)
