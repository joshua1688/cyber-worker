"""做完一件事给多少修为（经验值，XP）。

公式和游戏里给任务经验的做法一样：按难度给、难度越大涨得越慢（开平方）、再乘加成，单件封顶。
防刷（anti-farming）：
- 难度只数真做成的动作：重试、原地等、只是看一眼不算；同一个动作重复做，第二次起只算一小点（diminishing returns）；
- 同一件事（字面去掉数字、网址、标点后一样）当天越做越少，第 4 次起不给；
- 当天给满 DAILY 以后只给 TIRED 那一成（疲劳值，soft cap）。
失败、叫停、只是聊天的不给。修为只加不减。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

BASE = 10  # 难度 1 给多少
CAP = 150  # 一件事最多给多少
FIRST = 1.5  # 第一次用这个程序做成事（首次通关）
CLEAN = 1.2  # 一次做成：没问你、你没插话纠正、没有哪一步没成
REPEAT = (1.0, 0.5, 0.25)  # 同一件事当天第 1、2、3 次；再往后不给
DUPLICATE = 0.2  # 同一个动作重复做：第二次起每次只算这么多步
JOB_SECONDS = 120  # 后台活（下载、分析视频）每干这么久算 1 步
DAILY = 600  # 当天给到这么多以后……
TIRED = 0.2  # ……只给这一成

# 不算干活的工具：交差、提问、等、只是看一眼、查自己的设置这类
OVERHEAD = frozenset({
    "finish", "fail", "ask_user", "wait_agent", "job_kill", "use_skill", "read_result", "wait",
    "zoom", "count_look", "app_query", "list_tabs", "get_dropdown_options", "read_clipboard", "web_list",
    "save_workflow", "create_workflow",
})


@dataclass
class Work:
    """一件事里做了什么：每问一次模型的那一条（tool、args、steps 步名、failed、idle 没做成的几步），
    后台活一共干了几秒。"""

    asks: list[dict] = field(default_factory=list)
    job_seconds: float = 0.0
    asked_user: bool = False  # 中途问过你
    corrected: bool = False  # 干活时你插过话
    used: set[str] = field(default_factory=set)  # 另外知道用了的程序（回放的工作流属于哪个应用：不经过 open）


def difficulty(work: Work) -> float:
    """难度 = 真做成的动作数（重复的打折；失败的、按了画面没变的不算）+ 后台活的时长折算。"""
    seen: set[tuple] = set()
    total = 0.0
    for ask in work.asks:
        tool = ask.get("tool") or ""
        idle = ask.get("idle")  # 没做成的几步；老记录没有它，整条失败就整条不算
        if not tool or tool in OVERHEAD or (idle is None and ask.get("failed")):
            continue
        names = ask.get("steps") or [repr(sorted((ask.get("args") or {}).items()))]
        names = names[:max(0, len(names) - int(idle or 0))]
        for name in names:
            key = (tool, name)
            total += DUPLICATE if key in seen else 1.0
            seen.add(key)
    return total + work.job_seconds / JOB_SECONDS


def programs(work: Work) -> set[str]:
    """这件事用了哪些程序（open 的目标，网址按网站算；加上回放的工作流所属的应用）。"""
    out = {u.lower() for u in work.used if u}
    for ask in work.asks:
        if ask.get("tool") != "open" or ask.get("failed"):
            continue
        target = str((ask.get("args") or {}).get("target") or "").strip()
        if target.startswith(("http://", "https://")):
            target = urlparse(target).hostname or ""
        if target:
            out.add(target.lower())
    return out


_NOISE = re.compile(r"https?://\S+|\d+(?:\.\d+)?|[\s\W_]+", re.UNICODE)


def task_key(text: str) -> str:
    """认「同一件事」：去掉网址、数字、空白和标点（「算 1+1」「算2+3」是同一件）。"""
    return _NOISE.sub("", text).lower()


@dataclass
class Award:
    points: int
    first: bool = False
    clean: bool = False
    repeat: int = 1  # 当天第几次做这件事
    tired: bool = False

    def to_dict(self) -> dict:
        return {"points": self.points, "first": self.first, "clean": self.clean, "repeat": self.repeat, "tired": self.tired}


def award(work: Work, text: str, ledger: dict, day: str) -> tuple[Award | None, dict]:
    """算这件事给多少，返回 (Award，没做什么事就 None；更新后的账本)。账本：{day, today, repeats, programs}。"""
    led = {"day": day, "today": 0, "repeats": {}, "programs": [], **ledger}
    if led["day"] != day:
        led.update(day=day, today=0, repeats={})
    d = difficulty(work)
    if d <= 0:
        return None, led
    key = task_key(text)
    n = led["repeats"].get(key, 0) + 1
    used = programs(work)
    first = bool(used - set(led["programs"]))
    clean = not (work.asked_user or work.corrected or any(a.get("failed") for a in work.asks))
    raw = BASE * math.sqrt(d) * (FIRST if first else 1) * (CLEAN if clean else 1)
    raw = min(CAP, raw) * (REPEAT[n - 1] if n <= len(REPEAT) else 0)
    room = max(0.0, DAILY - led["today"])
    tired = raw > room
    points = round(min(raw, room) + max(0.0, raw - room) * TIRED)
    led["repeats"] = {**led["repeats"], key: n}
    led["programs"] = sorted(set(led["programs"]) | used)
    led["today"] = led["today"] + points
    return Award(points, first, clean, n, tired), led
