"""模型的词元用量：每天 × 服务商 × 模型累计一行（state.db 的 llm_usage），设置 › 模型服务 里看。

只记服务自己报的数，没报的不估。订阅也记（只有本软件用掉的），还剩多少额度看 allowance.py。云端能查余额的也在这里查。
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

FILE_ENV = "CW_LLM_USAGE_DB"  # 子进程（自动剪辑、游戏）也记进同一份
BALANCE_URLS = {"deepseek": "https://api.deepseek.com/user/balance", "kimi": "https://api.moonshot.cn/v1/users/me/balance"}
BALANCE_TIMEOUT = 8
BALANCE_KEEP = 60.0
DAYS = 30  # 柱状图画几天
SIGNS = {"CNY": "¥", "USD": "$"}
_SCHEMA = """CREATE TABLE IF NOT EXISTS llm_usage (
    day TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
    asks INTEGER NOT NULL DEFAULT 0, input INTEGER NOT NULL DEFAULT 0,  -- input：含命中缓存的
    cached INTEGER NOT NULL DEFAULT 0, output INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, provider, model))"""
_COLUMNS = ("asks", "input", "cached", "output")
_path: Path | None = None
_balances: dict[tuple[str, str], tuple[float, str]] = {}


def write_to(path: Path | None) -> None:
    """记到哪个文件；None = 不记。"""
    global _path
    _path = path


def write_to_parents() -> None:
    """子进程：记到父进程给的那一份。"""
    if file := os.environ.get(FILE_ENV):
        write_to(Path(file))


def file_for_child() -> dict[str, str]:
    return {FILE_ENV: str(_path)} if _path else {}


def record(provider: str, model: str, stats: dict) -> None:
    """一问记一次；每次各开各的连接，几条线程同时记不会撞。llama.cpp 报的读了几个词不含命中缓存的，别家的含：统一成含缓存的。"""
    asked, out = stats.get("prompt"), stats.get("out")
    if _path is None or (asked is None and out is None):
        return
    cached = stats.get("cached") or 0
    read = (asked or 0) + (cached if stats.get("prompt_ms") is not None else 0)
    try:
        with closing(sqlite3.connect(_path, timeout=5)) as db, db:
            db.execute(_SCHEMA)
            db.execute("""INSERT INTO llm_usage VALUES (?, ?, ?, 1, ?, ?, ?) ON CONFLICT DO UPDATE SET asks = asks + 1,
                          input = input + excluded.input, cached = cached + excluded.cached,
                          output = output + excluded.output""",
                       (date.today().isoformat(), provider, model, read, cached, out or 0))
    except sqlite3.Error:
        pass  # 记不上不影响问


def totals(path: Path) -> dict[str, dict]:
    """{服务商: {today, month: {asks, input, cached, output}, days: 近 30 天每天输入加输出，最后一个是今天}}；都没用过的不列。"""
    if not path.is_file():
        return {}
    now = date.today()
    today, month, first = now.isoformat(), now.replace(day=1).isoformat(), now - timedelta(days=DAYS - 1)
    try:
        with closing(sqlite3.connect(path, timeout=5)) as db:
            rows = db.execute("""SELECT provider, day, SUM(asks), SUM(input), SUM(cached), SUM(output) FROM llm_usage
                                 WHERE day >= ? GROUP BY provider, day""", (min(month, first.isoformat()),)).fetchall()
    except sqlite3.Error:  # 还没有这张表：一次都没记过
        return {}
    out: dict[str, dict] = {}
    for provider, day, *counts in rows:
        got = out.setdefault(provider, {"today": dict.fromkeys(_COLUMNS, 0), "month": dict.fromkeys(_COLUMNS, 0),
                                        "days": [0] * DAYS})
        for column, n in zip(_COLUMNS, counts, strict=True):
            got["month"][column] += n if day >= month else 0
            got["today"][column] += n if day == today else 0
        at = (date.fromisoformat(day) - first).days
        if 0 <= at < DAYS:
            got["days"][at] = counts[1] + counts[3]
    return out


def balance(provider: str, key: str | None) -> str:
    """预付费的云端账户还剩多少钱（官方接口，密钥只发给那一家）；没有这种接口、查不到就是空的。"""
    url = BALANCE_URLS.get(provider)
    if not url or not key:
        return ""
    at, kept = _balances.get((provider, key), (0.0, ""))
    if kept and time.monotonic() - at < BALANCE_KEEP:
        return kept
    try:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=BALANCE_TIMEOUT) as r:
            text = read_balance(json.loads(r.read()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""
    _balances[provider, key] = (time.monotonic(), text)
    return text


def read_balance(got: dict) -> str:
    """DeepSeek 按币种各一行；Kimi 只有人民币一个数。"""
    if "balance_infos" in got:
        rows = [(SIGNS.get(b["currency"], b["currency"] + " "), float(b["total_balance"])) for b in got["balance_infos"]]
        return " + ".join(f"{sign}{n:.2f}" for sign, n in rows if n or len(rows) == 1)
    return f"¥{float(got['data']['available_balance']):.2f}"


def short(n: int) -> str:
    """12345 → 1.2 万；3 亿多 → 3.2 亿。"""
    for size, unit in ((100_000_000, " 亿"), (10_000, " 万")):
        if n >= size:
            return f"{n / size:.1f}".removesuffix(".0") + unit
    return str(n)

