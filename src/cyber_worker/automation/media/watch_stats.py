"""观看数据（watch analytics）：每个视频看过几次、看完几次、一共看了多久、看到哪，和由此算出的喜爱程度。

存在视频旁边，跟着视频一起改名、挪位置、删：
  下载的、剪好的   视频文件夹里的 watch.json
  助手的录像       录像旁边的 <名字>.watch.json
一次播放 = 一个 session：播放器隔一会儿报一次这个 session 到目前为止的累计数，同一个 session 重复报只算差额。
"""
from __future__ import annotations

import datetime as dt
import threading
from pathlib import Path

from cyber_worker.automation.media import library
from cyber_worker.engine.units import span_text

FILE = "watch.json"
SUFFIX = ".watch.json"  # 录像的：一天的录像放在同一个文件夹里，按名字分开
MIN_PLAY = 10.0    # 看满这么多秒才算看过一次
SHORT_PART = 0.8   # 比 MIN_PLAY 还短的视频：放过这么大一部分就算
DONE_AT = 0.95     # 看到这里算看完（和播放器 video-player.js 一样）
SESSIONS_MAX = 200  # 每次播放的明细最多留几条；总数另外累计，不受影响
TOTALS = ("plays", "finishes", "skips", "seconds", "media_seconds")
_lock = threading.Lock()  # 电脑和手机可能同时报


def file_of(video: Path, recording: bool = False) -> Path:
    return video.with_suffix(SUFFIX) if recording else video.parent / FILE


def load(file: Path) -> dict:
    return library.load_json(file.parent, file.name) or {}


def _counts(session: dict | None) -> dict[str, float]:
    """这个 session 给总数加多少。"""
    if session is None:
        return dict.fromkeys(TOTALS, 0)
    media, length = session["media_seconds"], session["length"]
    played = media >= (min(MIN_PLAY, SHORT_PART * length) if length > 0 else MIN_PLAY)
    return {"plays": int(played), "finishes": int(played and session["done"]), "skips": int(not played),
            "seconds": session["seconds"], "media_seconds": media}


def record(file: Path, session: str, *, seconds: float, media_seconds: float, position: float, length: float,
           at_ms: int, device: str, now: dt.datetime | None = None) -> dict:
    """记下一个 session 到目前为止的样子。seconds = 实际花的时间，media_seconds = 放过去的内容（倍速时两个不一样）。"""
    stamp = (now or dt.datetime.now()).isoformat(timespec="seconds")
    with _lock:
        data = load(file)
        sessions = data.get("sessions") or []
        old = next((s for s in sessions if s["id"] == session), None)
        if old is not None and media_seconds < old["media_seconds"]:
            return data  # 先发的后到
        new = {"id": session, "at": old["at"] if old else stamp, "seconds": round(seconds, 1),
               "media_seconds": round(media_seconds, 1), "length": round(length, 1), "position": round(position, 1),
               "done": bool(old and old["done"]) or (length > 0 and position >= length * DONE_AT), "device": device}
        before, after = _counts(old), _counts(new)
        for k in TOTALS:
            data[k] = round(data.get(k, 0) + after[k] - before[k], 1)
        data["first"], data["last"] = data.get("first") or new["at"], stamp
        data["sessions"] = ([new if s is old else s for s in sessions] if old else [*sessions, new])[-SESSIONS_MAX:]
        _place(data, position, length, at_ms)
        library.save_json(file.parent, file.name, data)
        return data


def import_position(file: Path, position: float, length: float, at_ms: int) -> bool:
    """浏览器里以前记的「看到哪」搬过来：只有位置，不算次数；已经有更新的就不动。"""
    with _lock:
        data = load(file)
        if not _place(data, position, length, at_ms):
            return False
        library.save_json(file.parent, file.name, data)
        return True


def _place(data: dict, position: float, length: float, at_ms: int) -> bool:
    if (data.get("position") or {}).get("at", -1) >= at_ms:
        return False
    data["position"] = {"t": round(position), "d": round(length), "at": at_ms,
                        "done": length > 0 and position >= length * DONE_AT}
    return True


def liking(data: dict, length: float) -> int | None:
    """喜爱程度 0–100。看的主要是整个视频放过几遍（一遍 50、两遍 75、三遍 88：分几次看完的长片不会被当成看了好几遍）；
    点开没看几秒就关的次数占得越多，扣得越多。没点开过、不知道多长 = None。"""
    plays, skips = data.get("plays", 0), data.get("skips", 0)
    if length <= 0 or plays + skips <= 0:
        return None
    times = data.get("media_seconds", 0) / length
    return round(100 * (1 - 0.5 ** times) * plays / (plays + skips)) if plays else 0


def summary(file: Path, length: float | None = None) -> dict | None:
    """给页面和助手用的：总数、喜爱程度、看到哪（t、d、done、at 和播放器自己记的一样）；没有记录 = None。"""
    data = load(file)
    if not data:
        return None
    length = length or max((s["length"] for s in data.get("sessions") or []), default=0)
    return {**{k: data.get(k, 0) for k in TOTALS}, "first": data.get("first"), "last": data.get("last"),
            "liking": liking(data, length), **(data.get("position") or {})}


def combine(parts: list[dict | None], length: float) -> dict:
    """一部剧：各集的合计。length = 各集一共多长；喜爱程度照整部剧放过几遍算。"""
    got = [p for p in parts if p]
    out = {k: round(sum(p[k] for p in got), 1) for k in TOTALS}
    return {**out, "first": min((p["first"] for p in got if p["first"]), default=None),
            "last": max((p["last"] for p in got if p["last"]), default=None), "liking": liking(out, length)}


def describe(watch: dict | None) -> str:
    """说给助手听：看过 3 次，看完 2 次，一共看了 40 分钟，最近一次 2026-12-30，喜爱程度 75/100。没看过 = 空。"""
    if not watch or not (watch["plays"] or watch["skips"]):
        return ""
    parts = [f"看过 {watch['plays']:.0f} 次"]
    if watch["finishes"]:
        parts.append(f"看完 {watch['finishes']:.0f} 次")
    if watch["skips"]:
        parts.append(f"点开没看几秒就关 {watch['skips']:.0f} 次")
    parts.append(f"一共看了 {span_text(watch['seconds'])}")
    if watch["last"]:
        parts.append(f"最近一次 {watch['last'][:10]}")
    if watch["liking"] is not None:
        parts.append(f"喜爱程度 {watch['liking']}/100")
    return "，".join(parts)
