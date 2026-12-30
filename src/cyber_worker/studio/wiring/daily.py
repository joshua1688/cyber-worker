"""每日小任务的接线：在追什么（聊天里问过更新的）、今天热门什么、哪些条件满足；做成了记一笔。"""

from __future__ import annotations

import datetime
import json
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cyber_worker.automation.io.android import adb
from cyber_worker.automation.media import library
from cyber_worker.engine.daily import ONLY_LOOK, Daily, Facts
from cyber_worker.engine.daily_audience import Audience, from_persona
from cyber_worker.infra import models
from cyber_worker.infra.web import hot_titles

HOT_FILE = "daily_hot.json"
RETRY = 600         # 秒：热门榜没取到，隔这么久再试
FOLLOW_DAYS = 30    # 最近这么多天里问过的才算在追
_UPDATES = re.compile(r"更新|最新|第几集|出到|追[剧更番]")
_TITLE = re.compile(r"《([^《》]{1,20})》")


def _asked(runs: Path, since: datetime.date) -> list[str]:
    """最近跟助手说过的话里问更新、问最新一集的那些，新的在前。小任务自己发的不算。"""
    out: list[str] = []
    for f in sorted(runs.glob("*.jsonl"), reverse=True):
        if f.stem < since.isoformat():
            break
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                text = str(json.loads(line).get("text") or "")
            except ValueError:
                continue
            if _UPDATES.search(text) and ONLY_LOOK not in text:
                out.append(text)
    return out


def _downloaded(videos: Path) -> list[str]:
    """下载过的剧的名字。"""
    return list(dict.fromkeys(library.series_title(s) for s in map(library.series_of, library.videos(videos)) if s is not None))


def following(asked: list[str], downloaded: list[str], hot: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
    """在追的片名，最近的在前。片名会显示在主页上、还要拿去上网查，所以下载库里的不直接用：
    只用他亲口问过更新的，和下载过、同时也在公开热门榜上的。"""
    names: list[str] = []
    for text in asked:
        names += _TITLE.findall(text) or [n for n in downloaded if n in text]
    public = {n for titles in hot.values() for n in titles}
    return tuple(dict.fromkeys([*names, *(n for n in downloaded if n in public)]))


def audience(app) -> Audience:
    return from_persona((app.persona_store.load() or [{}])[0] if app.persona_store is not None else {})


def device_kind(label: str) -> str:
    """连着的是手机还是平板（label = DeviceWatch.label，几台用顿号连着）。两种都有时看用户选的那台，没选过是空的。"""
    kinds = set(re.findall(r"(?:^|、)(手机|平板)", label))
    if len(kinds) == 1:
        return kinds.pop()
    return adb.connected_device()[0] if kinds and adb.chosen() else ""


def daily_facts(app, installed: Callable[[], frozenset[str] | None] = lambda: None) -> Callable[[], Facts]:
    data = Path(app.config.paths.user_data)
    lock = threading.Lock()
    tried: list[float | None] = [None]

    def hot() -> dict[str, tuple[str, ...]]:
        """今天的热门片名：一天取一次，存下来；取不到用上次的。"""
        today = datetime.date.today().isoformat()
        path = data / HOT_FILE
        with lock:
            try:
                kept = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                kept = {}
            if kept.get("day") != today and (tried[0] is None or time.monotonic() - tried[0] > RETRY):
                tried[0] = time.monotonic()
                try:
                    kept = {"day": today, "titles": hot_titles.fetch()}
                    path.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
                except OSError:
                    pass
        return {k: tuple(v) for k, v in (kept.get("titles") or {}).items()}

    def facts() -> Facts:
        since = datetime.date.today() - datetime.timedelta(days=FOLLOW_DAYS)
        titles = hot()
        names = following(_asked(data / "runs", since), _downloaded(data / "videos"), titles)
        ready = all(models.ready(data / "models", k) for k in ("speech", "shots"))
        return Facts(names, titles, frozenset({"video"}) if ready else frozenset(), audience(app),
                     installed())

    return facts


def counted(earn: Callable, daily: Daily) -> Callable:
    """记修为的同时看这件是不是今天的小任务（earn 只在判过真做成时才叫）。"""
    def go(work, text: str, run: str = ""):
        xp = earn(work, text, run)
        daily.earned(text, [str(a.get("tool") or "") for a in work.asks], int((xp or {}).get("points") or 0))
        return xp
    return go
