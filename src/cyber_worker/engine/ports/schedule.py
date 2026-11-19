"""定时任务（scheduled jobs）：到点把一句话交给助手去做，和用户自己说一句一样。

实现：infra/sqlite/schedule_store.py（存在 state.db）。到点怎么算、怎么跑在 engine/schedule.py。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

# 上次结果：ok 做完了 / failed 没做成 / skipped 没跑（助手一直在忙）/ running 正在做
LAST = ("", "ok", "failed", "skipped", "running")


@dataclass
class Job:
    id: int
    name: str  # 页面上的名字：「看家庭群新消息」
    say: str  # 到点对助手说的话：「看一下家庭群有没有新消息」
    every: int = 0  # 每隔几分钟；0 = 按 at 定点
    at: str = ""  # 定点 HH:MM
    weekday: int = 0  # 旧的「每周几」（一天）；新的写在 days
    days: str = ""  # 一周里哪几天：「1,3,5」（1 周一 … 7 周日）；空 = 每天
    monthday: int = 0  # 每月几号（没有这天的月份在最后一天）；0 = 不按月
    once: str = ""  # 只跑一次：哪天几点（ISO）；跑完就关掉
    between: str = ""  # 每隔几分钟时只在这段时间里跑：「09:00-18:00」
    on: bool = True
    created_at: str = ""
    next_at: str = ""  # 下次什么时候（ISO）
    last_at: str = ""
    last_status: str = ""
    last_note: str = ""
    run_id: str = ""  # 正在做的那次助手任务
    due_since: str = ""  # 到点了在等助手空出来


class ScheduleStore(Protocol):
    def all(self) -> list[Job]: ...

    def get(self, job_id: int) -> Job | None: ...

    def add(self, job: Job) -> int: ...

    def update(self, job_id: int, **values) -> None: ...

    def delete(self, job_id: int) -> None: ...
