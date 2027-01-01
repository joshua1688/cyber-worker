"""一件事的守卫（guardrails）：主循环只在三个钩子上叫它们，先后顺序在这里定。

- after_look：看完画面、问模型之前，补提醒（画面重复、在打转、和预想不一样、题目变了）。
- before_act：模型决定了、动手之前，数第几次尝试，题目变了还原样做就先拦下。
- advice：动手之前看有没有进展（卡住了提醒，太久没进展就停）。
交差前的核对在 guards/finish.before_finish。
"""

from __future__ import annotations

from cyber_worker.automation.agent.guards.chatting import OneByOne
from cyber_worker.automation.agent.guards.lookups import LookupMisses
from cyber_worker.automation.agent.guards.progress import (
    MISMATCH_GAP,
    MISMATCH_NOTE,
    NO_EFFECT,
    SCREEN_ACTS,
    Attempts,
    IdleWaits,
    Stuck,
    brought_new,
    mismatch,
)
from cyber_worker.automation.agent.guards.rereads import Rereads
from cyber_worker.automation.agent.guards.screen import Reread, Revisits, StaleNotes
from cyber_worker.automation.cycle_guard import CycleGuard

RETHINK_FROM = 2  # 勤奋给的「连着失败几次才问」至少这么多，卡住时才换个思路问一次（最懒的一档直接问）
LONG_WORK, LONG_AGAIN = 600, 300  # 一件事自己干活满这么多秒提醒交差、之后每隔多少秒再提醒
LONG_NOTE = ("提醒：这件事已经做了 {n} 分钟，用户在等。手上的内容够回答就现在交差，没查到、没看完的照实说一句；"
             "用户明说要做完的数量、步骤还没做完才接着做，别再为了更全去翻、去搜")
LOOP_NOTE = "提醒：在打转（{}）。别再这样做了，换一个明显不同的办法；画面上已经是要的结果就直接往下走"

SHOTS = frozenset({"screenshot", "capture_desktop", "see_image", "show"})  # 截图、看图、给用户看：不动画面


class Guards:
    """一件事从头到尾的守卫状态。"""

    STOP = Stuck.STOP

    def __init__(self, tries: int) -> None:
        self.stuck = Stuck(tries)
        self.attempts = Attempts()
        self.reread = Reread()
        self.revisits = Revisits()
        self.stale = StaleNotes()
        self.one_by_one = OneByOne()
        self.lookups = LookupMisses()
        self.cycles = CycleGuard()  # 一步步做的动作也看打转：同一个动作做完画面来回变、又回到老样子
        self.waits = IdleWaits()
        self.look = ""  # 这一步看到的样子（截图缩得很粗）
        self.last_way = ""  # 上一步在画面上做的动作：配上这一步看到的画面，交给 cycles
        self.zooms = 0  # 上次有进展以来放大看了几次：防的是原地反复放大，长任务一关关做下去不会用完
        self.overtime_at = LONG_WORK  # 干到多少秒提醒一次「够了就交差」
        self.rereads = Rereads()
        self.rethought = False  # 这件事里换过思路了（只换一次）

    def acted_on_screen(self) -> bool:
        """上一步在画面上动了手（点、按、拖、滚……），不是只看。"""
        return self.attempts.acted and self.attempts.tool in SCREEN_ACTS

    def after_look(self, done: list[str], seen: tuple, where, step_name: str, look=None) -> None:
        """看完画面：要提醒的写进 done。where 是迷宫里的位置（同样的走廊到处都是，要按位置分），不在迷宫是 None。
        look：这时窗口的截图（有就连样子一起比，字一样图换了不算打转）。"""
        texts = [t for _, t in seen]
        self.look = _rough(look)
        if self.attempts.acted and self.attempts.tool in SCREEN_ACTS and not NO_EFFECT.search(self.attempts.result(done)):
            self.zooms = 0  # 刚才动手起了作用：有进展，重新数
            self.attempts.progressed()  # 卡片上的「第 N 次尝试」马上回到 1，不等下一下动手
        # 上一步只是看（截图、读、找）：画面本来就不会变，不算绕回来
        looked = bool(self.attempts.tool) and (not self.attempts.acted or self.attempts.tool in SHOTS)
        if done and not looked and not done[-1].endswith("（画面没有变化）") \
                and (back := self.revisits.after(texts, where, look)):
            done.append(back)  # 画面没变是另一回事，_Stuck 管
        where_now = repr(Revisits.key(texts)) + _rough(look)
        if self.last_way and seen and (loop := self.cycles.note(self.last_way, where_now, step_name)):
            done.append(LOOP_NOTE.format(loop))
        self.last_way = ""
        if self.attempts.acted and self.attempts.tool in SCREEN_ACTS and mismatch(self.attempts.result(done)) \
                and MISMATCH_NOTE not in done[-MISMATCH_GAP:]:  # 在画面上动了手却和预想不一样：先回头确认刚才认的东西
            done.append(MISMATCH_NOTE)
        if chatting := self.one_by_one.note():
            done.append(chatting)
        if missing := self.lookups.note(done, texts):
            done.append(missing)
        if note := self.reread.review(seen):  # 题目那块变了：先重新审题（没变就照旧做）
            done.append(note)

    def mark(self, seen: tuple) -> tuple:
        """交给模型的画面：没变过的过期说明、重试提示标上「可能是旧的」。"""
        return self.stale.mark(seen)

    def before_act(self, d, done: list[str], renamed: bool, seen: tuple) -> tuple[int, str]:
        """动手前：(第几次尝试, 拦下时写给模型的话)。拦下就不做这一步。"""
        tries = self.attempts.step(d.tool, d.args, done, renamed)
        if d.tool == "zoom":
            self.zooms += 1
        if d.tool in SCREEN_ACTS:
            self.last_way = Attempts.way(d.tool, d.args)[:160]
        if hold := self.reread.hold(d):  # 题目变了还原样再做一遍：先不做，让它看清现在的题目
            return tries, hold
        if seen and (hold := self.waits.hold(d.tool, d.args, (tuple(t for _, t in seen), self.look))):
            return tries, hold
        if hold := self.lookups.hold(d.tool, d.args):
            return tries, hold
        if hold := self.rereads.hold(d.tool, d.args, done):
            return tries, hold
        self.reread.acted(d, seen)
        self.one_by_one.acted(d.tool, d.args, seen)
        return tries, ""

    def advice(self, d, done: list[str]) -> str:
        """卡住了的提醒；STOP = 试了很多次都没进展，该停了。等后台任务不算。"""
        if d.tool in ("wait_agent", "job_kill"):
            return ""
        fresh = d.tool in ("scroll", "swipe") and brought_new(done)
        return self.stuck.after(d.tool, str(d.args), done[-1] if done else "", fresh)


    def overtime(self, asks: list[dict]) -> str:
        """做满 LONG_WORK 提醒一次、以后每隔 LONG_AGAIN 再提醒：手上的够回答就交差。等用户、等后台任务的时间不算。"""
        spent = sum((a.get("read") or 0) + (a.get("think") or 0) + (a.get("act") or 0) for a in asks
                    if a.get("tool") not in ("ask_user", "wait_agent"))
        if spent < self.overtime_at:
            return ""
        self.overtime_at = spent + LONG_AGAIN
        return LONG_NOTE.format(n=round(spent / 60))

    def wants_rethink(self, advice: str) -> bool:
        """这条提醒是不是「卡住了，该去问用户了」：是就先换个思路问一次（一件事一次）。"""
        if self.rethought or not advice or advice == Stuck.STOP or self.stuck.tries < RETHINK_FROM:
            return False
        return advice == Stuck.ASK.format(n=self.stuck.tries) or self.stuck.attempt > self.stuck.tries

    def rethought_once(self) -> None:
        """换了思路：再给一次机会，下一次失败才提醒去问用户。"""
        self.rethought = True
        self.stuck.tries += 1


def _rough(look) -> str:
    """截图的粗样子（8×5 格、8 级灰）：字一样图换了，局面就不一样。没截图、截图不像图是空的。"""
    if look is None:
        return ""
    try:
        t = Revisits.thumb(look)
    except (TypeError, ValueError, IndexError, AttributeError):
        return ""
    return (t[::4, ::4] // 32).astype("uint8").tobytes().hex()
