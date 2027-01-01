"""有没有进展：卡住了要提醒 / 叫停，第几次尝试由程序数。"""

from __future__ import annotations

import json
import re

from cyber_worker.automation.agent import page_turn
from cyber_worker.engine import grit as effort
from cyber_worker.engine import planner
from cyber_worker.engine.planner.tools import traits

# 卡住了先提醒（换路、问用户、交出已有的），阶梯最后一级才叫停
SAME_LADDER = (3, 6, 9)  # 同一个动作连着几次


NO_CHANGE_LADDER = (3, 6, 9)  # 连着几步画面没变


FAIL_NUDGES = (2, 4)  # 连着失败到这几次，提醒换一条路（还没到该问用户的次数时）


FAIL_STOP = 8  # 连着失败到这么多次就叫停；勤奋高、要多试的，在该问用户的次数之后再留 FAIL_GRACE 次


FAIL_GRACE = 3


# 只看不动手的工具：做成了也不算有进展（死局里停下来看一眼，「第 N 次尝试」接着数）
LOOK_ONLY = {"zoom", "read", "read_all", "find", "extract", "wait", "wait_for", "read_clipboard", "app_query",
             "web_search", "web_fetch", "web_list", "use_skill"}


def brought_new(done: list[str]) -> bool:
    """最近一次滚、划、点「下一页」有没有翻出新内容（刷视频、翻长列表一连几十下都是同一个动作）。"""
    def onward(x: str) -> bool:
        return x.startswith(("滚动", "手指")) or (x.startswith("点击") and page_turn.is_next(x[:x.find("）") + 1]))
    line = next((x for x in reversed(done) if onward(x)), "")
    return "（新出现：" in line


class Stuck:
    """卡住的阶梯：动作重复、画面不变、连续失败，先提醒，最后才叫停。"""

    STOP = "stop"
    NUDGE = "提醒：这样一直没有进展。换一条明显不同的路，或者用 ask_user 问用户，或者用 fail 交出已有的结果、说明缺什么"

    ASK = ("提醒：已经连着失败 {n} 次。别再自己试了：用 ask_user 说清楚卡在哪、问用户怎么办，"
           "或者用 fail 交出已有的结果、说明缺什么")

    def __init__(self, tries: int = effort.tries(None)) -> None:
        self.same, self.flat, self.bad = 0, 0, 0
        self.last, self.prev = "", ""  # 上一次的回答、上一步用的工具
        self.tries = tries  # 连着失败几次就该问用户（人格的勤奋定的）

    def _failed(self) -> str:
        """连着失败：到了该问的次数就让它问；之前提醒换路；问了还接着失败，再留几次就叫停。"""
        if self.bad >= max(self.tries + FAIL_GRACE, min(FAIL_STOP, self.tries * 2 + 2)):
            return self.STOP
        if self.bad == self.tries:
            return self.ASK.format(n=self.tries)
        return self.NUDGE if self.bad in FAIL_NUDGES and self.bad < self.tries else ""

    @property
    def attempt(self) -> int:
        """这一下是第几次尝试：连着没进展（失败、画面没变、原样重复）的次数 + 1；有进展就回到 1。
        操作做成了、目的没达到（页面说「验证失败」）也算没进展：死局多半是这样。"""
        return 1 + max(self.bad, self.flat, self.same - 1)

    @staticmethod
    def _level(n: int, ladder: tuple[int, int, int]) -> str:
        return Stuck.STOP if n >= ladder[2] else Stuck.NUDGE if n in ladder else ""

    def after(self, tool: str, args: str, last_done: str, fresh: bool = False) -> str:
        """fresh：上一下滚、划翻出了新内容（见 brought_new）：接着同样划一下是往前走，不是原地重复。"""
        if tool in ("finish", "fail", "ask_user", "to_review"):
            return ""
        if tool not in LOOK_ONLY:  # 这一步只是看：不打断「原样重复」的计数（看完再做同样的事接着数）
            answer = f"{tool}{args}"
            self.same = self.same + 1 if answer == self.last and not fresh else 1
            self.last = answer
        looked, self.prev = self.prev in LOOK_ONLY, tool
        if not looked:  # 上一步只是看（放大看、读、找、等）：不算进展也不算没进展，连着没进展的次数接着数
            self.flat = self.flat + 1 if last_done.endswith("（画面没有变化）") else 0
            self.bad = self.bad + 1 if "失败" in last_done and not last_done.startswith("提醒") else 0
        levels = [self._failed(), self._level(self.same, SAME_LADDER), self._level(self.flat, NO_CHANGE_LADDER)]
        return self.STOP if self.STOP in levels else next((x for x in levels if x), "")


# 「做了但和预期不一样」的说法：自己的工具报的（点了那一块没变化、拖了没跟着动、拖完弹回原处、只能往一边挪、画面没变、失败），
# 和动手后页面冒出来的报错（错误、不正确、请重试）
UNCHANGED = "（画面没有变化）"  # 动手的结果后面带这句 = 按下去了、画面没变


def came_to_nothing(line: str) -> bool:
    """这一条动手的结果没做成事：按了画面没变，或者回放工作流失败了（回放失败不算失败的一步）。"""
    return line.endswith(UNCHANGED) or (line.startswith("回放工作流") and "失败" in line)


NO_EFFECT = re.compile(r"失败|没有变化|没跟着动|没点上|弹回|只能往.挪|错误|不正确|没通过|请重试|重新输入")


_NOT_A_WAY = frozenset({*planner.DECISION_FIELDS, "reply", "note", "name"})  # 不算做法的字段：卡片上的、回话、记下的


class Attempts:
    """同一个地方第几次尝试（任务卡片上的「第 N 次尝试」）：上一下动手没起作用，这一下换了做法（点的对象、方式不一样，
    或者模型报了新的办法名）就 +1；原样再来一遍是重试，不算；一有进展就回到 1。只是看的步骤不算，也不打断计数。"""

    SKIP = frozenset({"finish", "fail", "ask_user", "to_review", "wait_agent", "job_kill"})

    def __init__(self) -> None:
        self.n = 1
        self.ways: set[str] = set()  # 这个地方用过的做法
        self.acted = False  # 上一次是动手（它的结果是下一回 done 里最新的那行）
        self.stalled = False  # 上一下动手没起作用
        self.tool = ""  # 上一次动手用的工具

    @staticmethod
    def way(tool: str, args: dict) -> str:
        return tool + json.dumps({k: v for k, v in args.items() if k not in _NOT_A_WAY}, ensure_ascii=False, sort_keys=True)

    @staticmethod
    def result(done: list[str]) -> str:
        """最近一下动手的结果：跳过程序后来加的提醒、记下的话。"""
        return next((x for x in reversed(done) if not x.startswith(("提醒", "记下"))), "")

    def progressed(self) -> None:
        """刚才那下动手起了作用（换了关、画面变了）：这个地方做成了，从头数。"""
        self.n, self.ways = 1, set()

    def step(self, tool: str, args: dict, done: list[str], renamed: bool = False) -> int:
        if self.acted:
            self.stalled, self.acted = bool(NO_EFFECT.search(self.result(done))), False
        if tool in LOOK_ONLY or tool in self.SKIP:
            return self.n
        way = self.way(tool, args)
        if self.ways and not self.stalled:
            self.n, self.ways = 1, set()
        elif self.ways and (way not in self.ways or renamed):
            self.n += 1
        self.ways.add(way)
        self.acted, self.tool = True, tool
        return self.n


WAIT_MAX = 10.0  # 一次等待最多等几秒


class IdleWaits:
    """画面一点没变还接着等：等过 LIMIT 次、合计也够 ENOUGH 秒就拦下，先去查是不是自己漏了什么。进度在走（字或样子变了）不算；
    看过一眼、动过手之后重新数。等到几点（until）是说好的，不管。"""

    LIMIT = 2
    ENOUGH = 15.0  # 秒：等得短的页面可能只是加载慢，不拦
    NOTE = ("提醒：已经等了 {n} 次、约 {s} 秒，画面一点没变，再等也不会变，这次没有等。先弄清它在等什么："
            "是不是有必选、必填的没弄（按钮灰着多半是这个），或者刚才那一下没点上；看清楚再动手。"
            "确实是对方在处理、又看不出进度，就照实告诉用户现在停在哪")

    def __init__(self) -> None:
        self.n = 0
        self.spent = 0.0
        self.shown: object = None

    def hold(self, tool: str, args: dict, shown: object) -> str:
        """要拦下时返回写给模型的话。shown：现在画面的样子（字 + 截图的粗样子）。"""
        if tool != "wait" or args.get("until"):
            self.n, self.spent, self.shown = 0, 0.0, None
            return ""
        if shown != self.shown:
            self.n, self.spent, self.shown = 0, 0.0, shown
        if self.n >= self.LIMIT and self.spent >= self.ENOUGH:
            return self.NOTE.format(n=self.n, s=round(self.spent))
        self.n += 1
        self.spent += min(float(args.get("seconds") or 1), WAIT_MAX)
        return ""


MISMATCH_NOTE = ("提醒：刚才这一下和预想的不一样。先别照原来的打算接着做、也别只改一点点再来一遍：先重新看一眼，"
                 "把刚才认定的东西再确认一次（点的是不是那个、要对准的在哪、焦点在哪、题目和画面上的说明要的是什么），"
                 "认错了就按新认的做")


MISMATCH_GAP = 4  # 最近这几行里已经提醒过就不再说


SCREEN_ACTS = traits.having(acts=True)  # 在画面上动手的工具（打开程序、回放工作流、改设置失败不是认错了东西）


WAITS = frozenset({"wait", "wait_for", "ask_user"})  # 等过以后画面可能换了内容


def mismatch(result: str) -> bool:
    """做了、结果和预想不一样，要回头确认刚才认的东西。只是画面没变另有 _Stuck 管（多半是没点上，可以再点）；
    工具自己报错没做成（「失败：……」）不是认错了东西。"""
    return bool(NO_EFFECT.search(result)) and not result.endswith("（画面没有变化）") and "失败：" not in result
