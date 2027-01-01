"""模型请求日志（request log）：每问一次记一行，只记数字和哪种提示词，不记说了什么。

一件事停很久，多半是两问之间插进来别的请求、把缓存挤走了；运行记录只有这件事自己的问答，看不出插进来的是谁。
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

LONG_HEAD = 8000  # 系统提示这么多字的（闲聊快路）也记指纹：重读一遍要十来秒，得查得出是内容变了还是缓存丢了
FIXED_KEPT = 10  # 固定那段的原文留最近几份
KEEP_BYTES = 2_000_000  # 超过就只留一份旧的，重新记
_lock = threading.Lock()
_path: Path | None = None


def write_to(path: Path | None) -> None:
    """记到哪个文件；None = 不记。"""
    global _path
    _path = path


def _kind(messages: list[dict]) -> str:
    """系统提示词开头的指纹：同一种请求是同一个，不带原文。"""
    head = str(messages[0].get("content") or "")[:400] if messages else ""
    return hashlib.sha1(head.encode()).hexdigest()[:6]


def _fixed(body: dict) -> str:
    """工具 + 整段系统提示的指纹：两问的不一样，就是内容变了才重读；一样还重读，是模型服务自己把缓存丢了。"""
    first = (body.get("messages") or [{}])[0]
    tools = json.dumps(body.get("tools") or [], ensure_ascii=False)
    text = f"{tools}\n\n{first.get('content')}"
    mark = hashlib.sha1(text.encode()).hexdigest()[:8]
    _keep(mark, text)
    return mark


def _long_head(messages: list[dict]) -> bool:
    return bool(messages) and len(str(messages[0].get("content") or "")) >= LONG_HEAD


def _keep(mark: str, text: str) -> None:
    """留下最近几份不一样的原文（日志旁边的 fixed/）：重读了，拿两份一比就知道是哪几个字变了。只在本机。"""
    if _path is None:
        return
    home = _path.parent / "fixed"
    try:
        with _lock:
            if (home / f"{mark}.txt").is_file():
                (home / f"{mark}.txt").touch()
                return
            home.mkdir(parents=True, exist_ok=True)
            (home / f"{mark}.txt").write_text(text, encoding="utf-8")
            for old in sorted(home.glob("*.txt"), key=lambda f: f.stat().st_mtime, reverse=True)[FIXED_KEPT:]:
                old.unlink()
    except OSError:
        pass


def record(body: dict, stats: dict, spent: float) -> None:
    if _path is None:
        return
    messages = body.get("messages") or []
    keep = ("prompt", "cached", "out", "first", "queued", "error")
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "sec": round(spent, 1), "kind": _kind(messages),
           "messages": len(messages), "tools": len(body.get("tools") or []), "max": body.get("max_tokens"),
           "thread": threading.current_thread().name,
           **({"fixed": _fixed(body)} if body.get("tools") or _long_head(messages) else {}),
           **{k: stats[k] for k in keep if k in stats}}
    try:
        with _lock:
            _path.parent.mkdir(parents=True, exist_ok=True)
            if _path.is_file() and _path.stat().st_size > KEEP_BYTES:
                _path.replace(_path.with_suffix(".old.jsonl"))
            with _path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass  # 记不上不影响问
