"""助手录像的类别（后台给录像打标签）：没事干时把还没归类的任务录像一批批交给模型归类，写进录像旁边的 .json（topic）。
新录的、以前录的都走这一条；归不出来的这次跳过，下次启动再试。"""
from __future__ import annotations

import json
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from cyber_worker.engine.ports.llm import LLMCancelled

BATCH = 20          # 一次问几条
SETTLE = 15.0       # 录像信息这么多秒内还写过：可能还在收尾（改名、写结尾），先不动
TICK = 30.0         # 没活干 / 助手在忙时隔多久再看
SHOW_FROM = 2       # 一个类别至少这么多条录像才出标签


def _read(meta: Path) -> dict | None:
    try:
        got = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def _metas(root: Path) -> list[tuple[Path, dict]]:
    """所有录完了的任务录像（不是游戏局）的信息，新的在前。"""
    out = []
    for meta in sorted(root.glob("*/*.json"), reverse=True):
        if meta.name.startswith(".") or not meta.with_suffix(".mp4").exists():
            continue
        data = _read(meta)
        if data is not None and data.get("round") is None and not data.get("partial"):
            out.append((meta, data))
    return out


def known(root: Path) -> list[str]:
    """已有的类别，用得多的在前。"""
    counts = Counter(d["topic"] for _, d in _metas(root) if d.get("topic"))
    return [name for name, _ in counts.most_common()]


def label_once(root: Path, categorize: Callable[[list[str], list[str]], list[str]],
               skip: set[Path], now: Callable[[], float] = time.time) -> int | None:
    """归一批：返回归好了几条；没有要归的 → None。"""
    todo = [(m, d) for m, d in _metas(root)
            if not d.get("topic") and m not in skip and now() - m.stat().st_mtime >= SETTLE][:BATCH]
    if not todo:
        return None
    got = categorize([d.get("title") or d.get("game") or m.stem.rsplit("-", 1)[0] for m, d in todo], known(root))
    done = 0
    for (meta, _), topic in zip(todo, got, strict=True):
        data = _read(meta)  # 问模型这段时间里可能被改过名、删掉：重新读一次再写
        if not topic or data is None:
            skip.add(meta)
            continue
        tmp = meta.with_name(f".{meta.name}")
        tmp.write_text(json.dumps({**data, "topic": topic}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(meta)
        done += 1
    return done


def run(root: Path, categorize, idle: Callable[[], bool], stop: threading.Event,
        tick: float = TICK, on_done: Callable[[], None] | None = None) -> None:
    """一直在后台：助手不忙时归一批，归好了通知页面刷新。"""
    skip: set[Path] = set()
    while not stop.is_set():
        got = None
        if idle() and root.is_dir():
            try:
                got = label_once(root, categorize, skip)
            except LLMCancelled:
                pass  # 给你的事让路：过一会儿再归
            except Exception:  # noqa: BLE001 —— 归不上不影响录像，下一轮再试
                traceback.print_exc()
        if got and on_done is not None:
            on_done()
        if got is None or not got:
            stop.wait(tick)


def tags(items: list[dict]) -> list[dict]:
    """视频页「助手的录像」那排标签：游戏按游戏名，任务按类别（至少 SHOW_FROM 条才出），条数多的在前。
    给每条录像填上 tag（属于哪个标签，没有是空）。"""
    counts = Counter((it["game"] if it["round"] is not None else it.get("topic") or "") for it in items)
    counts.pop("", None)
    shown = {name for name, n in counts.items() if n >= SHOW_FROM or any(
        it["round"] is not None and it["game"] == name for it in items)}
    for it in items:
        name = it["game"] if it["round"] is not None else it.get("topic") or ""
        it["tag"] = name if name in shown else ""
    return [{"name": name, "n": n} for name, n in sorted(counts.items(), key=lambda x: (-x[1], x[0])) if name in shown]
