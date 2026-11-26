"""一件事的守卫（guardrails）：主循环只在三个钩子上叫它们，先后顺序在这里定。

- after_look：看完画面、问模型之前，补提醒（画面重复、在打转、和预想不一样、题目变了）。
- before_act：模型决定了、动手之前，数第几次尝试，题目变了还原样做就先拦下。
- advice：动手之前看有没有进展（卡住了提醒，太久没进展就停）。
交差前的核对在 guards/finish.before_finish。
"""

from __future__ import annotations

from cyber_worker.flow.agent.guards.progress import (
    MISMATCH_GAP,
    MISMATCH_NOTE,
    SCREEN_ACTS,
    _Attempts,
    _mismatch,
    _Stuck,
)
from cyber_worker.flow.agent.guards.screen import _Reread, _Revisits, _StaleNotes
from cyber_worker.flow.cycle_guard import CycleGuard

LOOP_NOTE = "提醒：在打转（{}）。别再这样做了，换一个明显不同的办法；画面上已经是要的结果就直接往下走"


class Guards:
    """一件事从头到尾的守卫状态。"""

    STOP = _Stuck.STOP

    def __init__(self, tries: int) -> None:
        self.stuck = _Stuck(tries)
        self.attempts = _Attempts()
        self.reread = _Reread()
        self.revisits = _Revisits()
        self.stale = _StaleNotes()
        self.cycles = CycleGuard()  # 一步步做的动作也看打转：同一个动作做完画面来回变、又回到老样子
        self.last_way = ""  # 上一步在画面上做的动作：配上这一步看到的画面，交给 cycles

    def after_look(self, done: list[str], seen: tuple, where, step_name: str) -> None:
        """看完画面：要提醒的写进 done。where 是迷宫里的位置（同样的走廊到处都是，要按位置分），不在迷宫是 None。"""
        texts = [t for _, t in seen]
        if done and not done[-1].endswith("（画面没有变化）") and (back := self.revisits.after(texts, where)):
            done.append(back)  # 画面没变是另一回事，_Stuck 管
        if self.last_way and seen and (loop := self.cycles.note(self.last_way, repr(_Revisits.key(texts)), step_name)):
            done.append(LOOP_NOTE.format(loop))
        self.last_way = ""
        if self.attempts.acted and self.attempts.tool in SCREEN_ACTS and _mismatch(self.attempts.result(done)) \
                and MISMATCH_NOTE not in done[-MISMATCH_GAP:]:  # 在画面上动了手却和预想不一样：先回头确认刚才认的东西
            done.append(MISMATCH_NOTE)
        if note := self.reread.review(seen):  # 题目那块变了：先重新审题（没变就照旧做）
            done.append(note)

    def mark(self, seen: tuple) -> tuple:
        """交给模型的画面：没变过的过期说明、重试提示标上「可能是旧的」。"""
        return self.stale.mark(seen)

    def before_act(self, d, done: list[str], renamed: bool, seen: tuple) -> tuple[int, str]:
        """动手前：(第几次尝试, 拦下时写给模型的话)。拦下就不做这一步。"""
        tries = self.attempts.step(d.tool, d.args, done, renamed)
        if d.tool in SCREEN_ACTS:
            self.last_way = _Attempts.way(d.tool, d.args)[:160]
        if hold := self.reread.hold(d):  # 题目变了还原样再做一遍：先不做，让它看清现在的题目
            return tries, hold
        self.reread.acted(d, seen)
        return tries, ""

    def advice(self, d, done: list[str]) -> str:
        """卡住了的提醒；STOP = 试了很多次都没进展，该停了。等后台任务不算。"""
        if d.tool in ("wait_agent", "job_kill"):
            return ""
        return self.stuck.after(d.tool, str(d.args), done[-1] if done else "")
