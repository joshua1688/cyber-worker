"""助手的任务：先找能复用的流程，有就填上变量直接回放，没有才新建、边做边录、保存。全程在虚拟屏里，页面看直播。

流程 = 固定的步骤 + 会变的 {变量}。存下来的步骤就是回放时真正执行的步骤，编辑器里看到的也是它们。

这里不碰任何平台接口：虚拟屏、被操作的程序由外面传进来（macOS 的实现在 io/mac_live.py），
流程库也由外面传进来（studio/library.py）。还没接模型，所以现在只会用计算器做算术；
接上模型后，换掉「看懂指令」和「新建时怎么操作」，找流程、录步骤、回放这条路不变。
"""

from __future__ import annotations

import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from decimal import Decimal, DivisionByZero, InvalidOperation
from typing import Protocol

import numpy as np

from cyber_worker.engine import grit as effort
from cyber_worker.engine import planner
from cyber_worker.engine.lessons import worth_learning
from cyber_worker.flow import glide, kit
from cyber_worker.flow import walk as walking
from cyber_worker.flow.io.base import CalibrationError, WindowGeometry
from cyber_worker.flow.vision.auto_anchor import pick_stable_region
from cyber_worker.flow.vision.longshot import Long
from cyber_worker.flow.vision.template import find_all

Rect = tuple[float, float, float, float]  # 屏幕坐标（点）：x, y, 宽, 高

FLOW_NAME = "计算器算术"
FRAME_GAP = 1 / 25  # 两帧之间至少隔多久
MOVE_TIME = 0.12  # 先告诉页面目标在哪，光标滑过去这么久，到位了才真的按（「显示操作效果」关着时）
GLIDE_KEYS = 40  # 游过去的路线发给页面几个点
PRESS_GAP = 0.15  # 按完一下留点时间，看得清
EDGE = 24.0  # 程序窗口在虚拟屏上四周至少留这么多点：整个窗口都看得见
TYPE_GAP = 0.06  # 打字时两个字符之间
TYPE_MAX = 1.5  # 一段字的打字动画最多这么久：再长就打快点，只是看着，不影响对错
LINGER = 0.5  # 做完以后虚拟屏再留多久，让最后一帧是结果
REPLAY_MARK = "⟲ "  # 照存好的流程做的那一步：页面把它画成回放图标，后面是流程名和进度（计算器算术 · 3/3）
WARM_WAIT = 15.0  # 要开程序时，先建的虚拟屏最多再等它多久
# 一句话里有这些字，多半要动手：先把虚拟屏建上（问问题、聊天不建）
_HANDS = re.compile(r"打开|启动|玩|点击|点开|点一下|按一下|发(?:给|送|一条|消息)|回复|搜|填|输入|算一下|计算"
                    r"|查一下|关掉|关闭|删掉|删除|改成|下载|上传|播放|登录|拼好|下棋|用.{1,8}(?:算|搜|发|打开|填|写)")
NOT_PLAIN = {"enter", "return", "回车", "esc", "escape"}
QUIT_NOTE = "做完程序就退出了，多半是这一下让它关的。画面看不到了，不要再点，按这件事本来会怎样判断做没做成"
_FOLD = re.compile(r"展开|点击查看|查看更多|更多回复|条回复|加载更多|下一页")
_NOT_FOLD = re.compile(r"收起|上一页")
READ_ALL_MAX = 120  # 读全部最多做多少下（点开 + 滚动）
LONG_MAX = 40  # 截长图最多滚多少屏：再长的先交出读到的，告诉模型没读完
LONG_STILL = 1.5  # 滚完最多等这么久让画面停下来（图片、评论还在加载）
EDGE_CHARS = 160  # 读完告诉模型最上面、最下面各是什么，各给这么多字
BLIND_CHARS = 30  # 控件里读到的字不到这么多，就是读不到控件的程序（微信这类）：改成截长图认字
WAIT_POLL = 0.3
_SUBMIT_LIKE = re.compile(r"发送|发布|发表|提交|注册|报名|领取|保存|好友|下单|确定|确认|send|submit", re.I)
THOUGHTS, THOUGHT_CHARS = 3, 240  # 带给下一步的前几步判断：几条、每条多长
SINGLE_PRESSES = 4  # 连着单按这么多下（多是游戏），提醒一次可以一次规划几步
BATCH_HINT = ("已经一下一下做了好几次。规则清楚、接下来几步都确定时（前面的路看得到、推出了好几个安全的格子），"
              "用 steps 一次连着做完，做到下一个要重新判断的地方为止；看不清才一步一步试")
HOLD_NOTE = "要发出去之前，用户又说了话：这一步先没做。先看用户补充的话，按新的要求重新决定"
END_MARK = "到头了"  # 滚不动时告诉模型的话；planner 认这个字
# 清空、复位一类的按钮：点了没变化，是本来就是空的（计算器已经是 0 再按「全部清除」），等于做到了，连点不用停
_RESET = re.compile(r"(?:全部)?清除|清空|重置|复位|AC|C|CE|Clear(?: All)?|Reset", re.I)
ALREADY_CLEAR = "画面没有变化：本来就是空的，等于已经清好了，接着往下做"
BLIND = "读不到画面上的控件，不知道有没有按上"  # 前后两次都读不到：不能说成「没变化」
COUNT_NOTE = "一共读到 {n} 段（同一条的字算一段，标题、按钮也算）"
_COUNTED = re.compile(r"一共读到 (\d+) 段")
_TOTAL = re.compile(r"(?:一共|总共|共计|共有|全部|所有|共)\s*(\d+)\s*(?:条|个|篇|则|楼)")
HISTORY = 6  # 记住最近几轮对话，「再来一个」才听得懂
TRANSCRIPT = 200  # 聊天窗里的记录最多留多少条（只在内存里：程序重启就清空）
AGENT_STEPS = 60  # 模型一次任务问到这么多次以后，要一直有进展才接着问：读长评论要翻很多次；原地打转由 _Stuck 拦
AGENT_STEPS_MAX = 200  # 有进展也到此为止
PROGRESS_WITHIN = 10  # 最近这么多次里看到过新东西（新的字、新走到的格子）就算还有进展
VIEWED_MAX = 12000  # 看过的内容最多留多少字给模型
# 卡住了先提醒（换路、问用户、交出已有的），阶梯最后一级才叫停
SAME_LADDER = (3, 6, 9)  # 同一个动作连着几次
NO_CHANGE_LADDER = (3, 6, 9)  # 连着几步画面没变
FAIL_NUDGES = (2, 4)  # 连着失败到这几次，提醒换一条路（还没到该问用户的次数时）
FAIL_STOP = 8  # 连着失败到这么多次就叫停；勤奋高、要多试的，在该问用户的次数之后再留 FAIL_GRACE 次
FAIL_GRACE = 3
ANSWER_WAIT = 600.0  # 问了用户，最多等多久
MISSES_OFF = 2  # 回放连着失败几次就不再用
MAX_QUESTIONS = 3  # 一件事最多问用户几次
NEW_TEXTS = 3  # 一步做完，新出现的字最多记几段
NEW_TEXT_CHARS = 24  # 太长的不算（是整段内容，不是结果）
LOOKALIKE = 0.9  # 按钮和窗口里别处像到这个分数，就分不清是哪一个
KEY_GAP = 0.05  # 连按时两下之间：给程序一点时间处理，不等画面
WAIT_MS, WAIT_MAX_MS = 600_000, 3_600_000  # wait_agent 默认等多久、最多等多久：有新情况马上回来
GAME_ROUNDS, GAME_ROUNDS_MAX = 3, 10  # play_game 默认玩几局、最多几局
GAME_EVENT = "@cw "  # 游戏智能体输出里给工作室的那几行（cyber_worker.game.play.EVENT）
GAME_CMD = ["-m", "cyber_worker.game.play"]  # 游戏智能体的子进程入口（python 后面接的）
_NUMBER = re.compile(r"\d[\d,.]*\d|\d{2,}")
SETTLE = 0.6  # 操作完最多等这么久看界面变不变；一变就走
SETTLE_POLL = 0.1
DOUBLE_SEC = 2.0  # 回放时同一个位置连着两下算双击（两下之间有等待，这里放宽）
WAIT_MAX = 10.0  # 模型要等待时最多等几秒
READ_MAX = 3000  # 读到的字最多给模型多少
TOGGLE_ON, TOGGLE_OFF = "（已选）", "（没选）"  # 勾选框的状态写在字后面，步骤名和比较时不算

VARIABLE = "算式"
OPS = {"+": "加", "-": "减", "*": "乘", "×": "乘", "x": "乘", "X": "乘", "/": "除", "÷": "除"}
_EXPR = re.compile(r"(\d+(?:\.\d+)?)\s*([+\-*/×÷xX])\s*(\d+(?:\.\d+)?)")


def unmark(text: str) -> str:
    return text.removesuffix(TOGGLE_ON).removesuffix(TOGGLE_OFF)


def _same_thing(label: str) -> str:
    """比较是不是同一个东西：框里的字、勾选状态本来就会变。"""
    return "输入框" if label.startswith("输入框") else unmark(label)


def target_moved(args: dict, planned: dict, now: dict) -> str:
    """模型决定时看到的控件现在还是不是它。列表滚动、重新排序后，同一个位置可能已经是别的东西（点错人比不点更糟）。"""
    for key in ("target", "to"):
        ref = str(args.get(key) or "")
        if ref not in planned:  # 按字写的目标，到时候按字找
            continue
        was, is_now = planned[ref], now.get(ref)
        if is_now is None or _same_thing(was) != _same_thing(is_now):
            shown = f"现在是「{is_now}」" if is_now is not None else "已经不在画面上了"
            return f"操作 {ref}（{was}）失败：界面变了，它{shown}。看当前画面重新决定"
    return ""


def relocated(args: dict, planned: dict, now: dict) -> tuple[dict, dict]:
    """有的程序每动一下就把控件整个重画，编号全换了，可东西还在原处（棋盘的格子、手里的牌）。
    原来的编号不在了、画面上又只有一个和它同名的，就是它：换成新编号接着做，不算界面变了。
    同名的有好几个就分不清是哪一个，照旧不做。返回（改过的参数, 改过的画面记录）。"""
    for key in ("target", "to"):
        ref = str(args.get(key) or "")
        if ref not in planned or ref in now or not _same_thing(planned[ref]).strip():
            continue
        same = [r for r, label in now.items() if _same_thing(label) == _same_thing(planned[ref])]
        if len(same) == 1:
            args, planned = {**args, key: same[0]}, {**planned, same[0]: now[same[0]]}
    return args, planned


def replay_note(name: str, inputs: dict) -> str:
    """记一次回放，写明这次填了什么：模型靠它分清这次做没做，同样的内容不做第二遍。"""
    filled = "，".join(f"{k}={v}" for k, v in inputs.items())
    return f"回放流程「{name}」（{filled}）"


NOT_FOUND = "这台电脑上没找到"  # 打开程序失败里只有这一种该换个叫法再试（其余的照实说）


class LiveError(RuntimeError):
    """任务做不下去。message 说发生了什么，hint 说怎么办。"""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class LiveBusy(RuntimeError):
    """已经有一个任务在跑。"""


class LiveCancelled(RuntimeError):
    pass


class Display(Protocol):
    """一块虚拟屏。"""

    def start(self) -> Rect: ...  # 建好，返回它在全局坐标里的位置
    def frame(self) -> bytes | None: ...  # 当前画面的 JPEG；抓不到返回 None
    def stop(self) -> None: ...


class Target(Protocol):
    """被操作的程序（读控件树、按控件，不动鼠标键盘，也不改它的设定）。"""

    def open(self) -> None: ...
    def move_to(self, x: float, y: float) -> Rect: ...  # 搬到这个位置，返回窗口范围
    def app_name(self) -> str: ...  # 窗口所属的程序名
    def geometry(self) -> WindowGeometry: ...
    def capture(self) -> np.ndarray: ...  # 窗口自己的画面
    def locate(self, name: str) -> Rect: ...  # 找到名字叫 name 的按钮，返回它的范围
    def press(self, name: str) -> None: ...
    def press_at(self, x: float, y: float) -> None: ...  # 按这个位置上的按钮（回放时图找到的位置）
    def type_char(self, ch: str) -> None: ...  # 输入一个字符，不动你的键盘
    def read(self) -> tuple[str, Rect | None]: ...  # 屏幕上显示的结果和它的范围
    def close(self) -> None: ...


@dataclass
class Recorded:
    """新建时录下的一步。click：按图找着按；type：输入 text（可以含 {变量}）。"""

    label: str
    shot: np.ndarray  # 这一步动作之前的窗口画面
    box: Rect | None = None  # 按钮在窗口内的位置（点）
    crop: np.ndarray | None = None  # 按钮的样子
    text: str = ""
    key: str = ""  # 按键（如 enter）
    gesture: dict = field(default_factory=dict)  # 其他手势：kind = double / right / hover / drag / scroll，加上要用的参数
    lookalike: bool = False  # 窗口里还有长得一样的（每行都有的「加入购物车」）：点哪个要看这次的内容


class Driver(Protocol):
    """模型操作的程序：看控件、按控件，不动你的鼠标键盘。做不到就抛 LiveError，模型会换办法。"""

    def open(self, target: str) -> None: ...
    def move_to(self, x: float, y: float) -> Rect: ...
    def frame(self) -> Rect | None: ...  # 窗口现在的范围（只读，不动它）
    def resize(self, w: float, h: float) -> Rect: ...  # 改窗口大小（收尾时放回原来的大小），返回改完的范围
    def elements(self) -> list[tuple[str, str]]: ...  # 当前画面：（编号, 文字）
    def rect(self, ref: str) -> Rect | None: ...
    def screen_note(self) -> str: ...  # 当前画面没列全时给模型的一句话
    def find(self, text: str) -> int: ...  # 按字找，找到的下次排在当前画面最前面；返回找到几个
    def click(self, ref: str) -> None: ...
    def type_char(self, ch: str) -> None: ...
    def read_back(self, text: str) -> str | None: ...  # 写完对一遍：对不上返回框里现在的内容
    def press_key(self, key: str) -> None: ...
    def tap(self, key: str) -> None: ...
    def scroll(self, direction: str, amount: int = 5, ref: str | None = None) -> None: ...
    def hover(self, ref: str) -> None: ...
    def drag(self, ref: str, to: str) -> None: ...
    def click_with(self, ref: str, button: str, count: int, hold: float, modifiers: tuple[str, ...]) -> None: ...
    def click_at(self, x: float, y: float, button: str = "left", count: int = 1, mods: tuple[str, ...] = ()) -> None: ...  # 回放
    def mouse_event(self, kind: str, x: float, y: float, button: str = "left") -> None: ...
    def scroll_at(self, x: float, y: float, dy: int, dx: int = 0) -> None: ...
    def hover_at(self, x: float, y: float) -> None: ...
    def app_name(self) -> str: ...
    def pid(self) -> int | None: ...  # 当前操作的程序的进程号（交给游戏智能体时用）
    def geometry(self) -> WindowGeometry: ...
    def capture(self) -> np.ndarray: ...
    def press_at(self, x: float, y: float) -> None: ...  # 回放：按这个位置上的东西
    def close(self) -> None: ...


class Library(Protocol):
    """流程库。"""

    def find(self, name: str) -> str | None: ...  # 按名字找流程，返回 flow_id
    def save_built(self, name: str, app: str, geo: WindowGeometry, reference: np.ndarray, anchor: Rect,
                   steps: list[Recorded], *, variables: tuple[str, ...] = (VARIABLE,), description: str = "") -> str: ...
    def labels(self, flow_id: str) -> list[str]: ...  # 流程每一步给人看的字（不含延迟）
    def backstage(self, name: str) -> tuple[str, str] | None: ...  # 能在虚拟屏里回放的流程：（flow_id, 程序名）
    def discard(self, flow_id: str) -> None: ...  # 这次没办成：刚存的流程不留
    def note_replay(self, flow_id: str, ok: bool) -> None: ...  # 记回放成败，老失败的就不再用
    def operations(self) -> list: ...  # 模型能复用的现有流程（名字、说明、变量）
    def run_flow(self, name: str, inputs: dict[str, str], cancelled: threading.Event) -> tuple[str, str]:
        """回放现有流程（和点「执行」一样排队）。返回（ok / cancelled / 别的, 原因或读到的内容）。"""
        ...
    def replay(self, flow_id: str, variables: dict[str, str], io, gate) -> tuple[str, str]:
        """填上变量，回放存下来的步骤。返回（ok / cancelled / 别的, 原因）。"""
        ...


Tools = tuple[Display, Target]
ACTIVE = ("running", "waiting")  # waiting：问了用户，在等回答


@dataclass
class Step:
    name: str
    think: str
    action: str = ""  # click：要按一下
    hit: bool = False  # 真的按下去了：页面这时才放波纹和音效
    failed: bool = False  # 这一步没成，任务还在继续（模型换个办法）
    typed: str = ""  # 这一步已经打出来的字：多一个字，页面就响一下键盘声、标签长一点
    keys: list[str] = field(default_factory=list)  # 工具一口气按的键（walk、route）：多一个，页面就响一下按键声
    at: tuple[float, float] | None = None  # 画面上的位置（0–1）
    glide: list[tuple[float, float, float]] | None = None  # 光标游过去的路线（x、y 0–1，t 秒）：页面照着播；没有就直接滑过去
    box: Rect | None = None  # 画面上的目标框（0–1）
    sec: float | None = None
    moment: str = ""  # 游戏字幕是哪个场合（got 得分 / died 输了 / perk 发现好处 / round 一局打完）：页面按人格加口气
    short: str = ""  # 同一句的精简版：话少、高冷的人格用
    facts: dict = field(default_factory=dict)  # 拆开的事实（what / verb / d / score / n）：页面换着句式说
    doing: str = ""  # 这一步正在做、但眼下主要在等模型：「思考中」（游戏控制器在等模型，游戏可能还在跑）；空 = 操作中


@dataclass
class Job:
    """后台任务（background job）：跑很久的工具（play_game）一开始就返回编号，主循环空出来接用户的话；
    结束时往收件箱发完成通知（completion notice）。模型用 wait_agent 等、job_kill 停。"""

    id: str
    title: str  # 在干什么：玩「贪吃蛇」3 局
    step: Step  # 链上那一步：字幕、胶囊跟着它
    stop: threading.Event = field(default_factory=threading.Event)
    status: str = "running"  # running / done / failed / stopped
    scores: list[int] = field(default_factory=list)
    playing: int = 0  # 正在打第几局；0 = 还没开打
    result: str = ""
    thread: threading.Thread | None = None

    def progress(self) -> str:
        """给模型看的一行：问进度时照这个答。"""
        f = self.step.facts or {}
        bits = [f"已打完 {len(self.scores)} 局" + (f"（每局 {'、'.join(map(str, self.scores))} 分）" if self.scores else "")]
        if self.playing > len(self.scores):
            bits.append(f"正在打第 {self.playing} 局" + (f"，这局现在 {f['score']} 分" if f.get("score") else ""))
        if self.step.think:
            bits.append(f"刚才：{self.step.think}")
        return f"{self.id}：{self.title}，" + "，".join(bits)


@dataclass
class Run:
    id: str
    text: str
    steps: list[Step] = field(default_factory=list)  # 只有做过的和正在做的：走到哪才知道下一步
    status: str = "running"  # running / done / stopped / failed
    began: float = field(default_factory=time.monotonic)
    ended: float | None = None
    result: str = ""
    note: str = ""  # 做完告诉你的话
    flow_id: str = ""  # 用到的流程，页面上能点开
    flow: str = ""  # 点名要跑的流程（起始窗口的例子）：不经过模型，直接在虚拟屏里回放
    kept: bool = False  # 做完以后虚拟显示器留着（设置里「任务结束后保留虚拟显示器」）：直播窗也留着
    live: bool = False  # 虚拟屏开了：页面这时才出现直播窗，只是聊天、问问题不开
    told: int = 0  # 任务进行中用户插了几句话
    heard: int = 0  # 其中几句模型已经读到了
    talk: list[dict] = field(default_factory=list)  # 干活时插的话：you 说的，at 当时第几步，heard 读到没，reply 回的一句
    task: bool = False  # 确定是要动手的事（不是闲聊）：页面这时就显示「规划中」、上班中、亮小点
    phase: str = "think"  # think：在等模型想；act：在动手（点、打字、翻页）。页面据此显示「思考中」或「操作中」
    error: str = ""
    hint: str = ""
    said: list[str] = field(default_factory=list)  # 这次任务用户说的所有话：记忆只从这里记
    trace: list[str] = field(default_factory=list)  # 这次做过的每一步和结果：整理经验用
    retro: list[str] = field(default_factory=list)  # 复盘用：每一步当时怎么想的，夹在做了什么、结果怎样中间
    retro_at: int = 0  # trace 里已经抄进 retro 的条数
    asks: list[dict] = field(default_factory=list)  # 每问一次模型记一条：读画面、想、动手各用了几秒，好查慢在哪

    def snapshot(self) -> dict:
        end = self.ended if self.ended is not None else time.monotonic()
        return {
            "id": self.id, "text": self.text, "status": self.status, "live": self.live, "phase": self.phase, "task": self.task,
            "told": self.told, "heard": self.heard, "talk": [dict(t) for t in self.talk],
            "sec": round(end - self.began), "result": self.result, "note": self.note, "flow_id": self.flow_id,
            "kept": self.kept, "error": self.error, "hint": self.hint,
            "steps": [{"name": s.name, "think": s.think, "action": s.action, "hit": s.hit, "failed": s.failed, "typed": s.typed,
                       "keys": list(s.keys),
                       "at": s.at, "glide": s.glide, "box": s.box, "sec": s.sec, "doing": s.doing,
                       "moment": s.moment, "short": s.short, "facts": s.facts} for s in self.steps],
        }


# 一看就要动手的：不走闲聊的短路，直接按完整流程想
_TASKY = re.compile(r"记一下|记下|记住|存|保存|提醒|设置|安装|截图|截屏|看看.{0,6}(?:消息|未读|群|邮件|文件|画面|屏幕)"
                    r"|发给|告诉.{1,8}说|整理|复制|粘贴|新建|创建|流程|窗口|程序|软件|应用|电脑上")


# 接着上一件事说的：「再算21~50」「接着做」「然后发给张三」「那换成 B 口」
_GO_ON = re.compile(r"^\s*(?:再|接着|继续|然后|还|顺便|那|也|又)|再(?:来|做|算|查|发|开|点|试|弄|搞|跑)")


def goes_on(text: str, last_was_task: bool) -> bool:
    """上一件是动手干活的，这句又像接着说的：交给完整的规划接着做，不走闲聊短路（短路会直接心算、编个结果给你）。"""
    return last_was_task and bool(_GO_ON.search(text))


def tasky(text: str, operations=()) -> bool:
    """这句话一看就要动手（有动手的词、提到现成的流程或程序）。拿不准的不算：交给闲聊短路去判断，它拿不准会转回来。"""
    if _HANDS.search(text) or _TASKY.search(text):
        return True
    return any(op.name and op.name in text for op in operations)


def past(snapshot: dict) -> dict:
    """做完的任务留进聊天记录的样子：画卡片和回答用得上的，不要光标轨迹、框这些只给直播窗用的。"""
    keep = ("name", "think", "action", "hit", "failed")
    return {**snapshot, "live": False, "steps": [{k: s[k] for k in keep} for s in snapshot["steps"]]}


def centred(screen: Rect, w: float, h: float) -> tuple[float, float]:
    """窗口在虚拟屏上居中的左上角；比屏幕还大的那一边贴着留边的位置（尽量多露出来）。"""
    sx, sy, sw, sh = screen
    return sx + max(EDGE, (sw - w) / 2), sy + max(EDGE, (sh - h) / 2)


def place(driver: Driver, screen: Rect) -> Rect:
    """打开的程序摆到虚拟屏正中，整个窗口都在画面里。放得下：一步搬到正中。
    放不下：先搬上虚拟屏（不在你的屏幕上改大小），缩到放得下，再居中；不让缩就贴着左上角，尽量多露出来。"""
    room_w, room_h = screen[2] - 2 * EDGE, screen[3] - 2 * EDGE
    now = driver.frame()
    if now is not None and now[2] <= room_w and now[3] <= room_h:
        return driver.move_to(*centred(screen, now[2], now[3]))
    rect = driver.move_to(screen[0] + EDGE, screen[1] + EDGE)
    if rect[2] <= room_w and rect[3] <= room_h:
        return driver.move_to(*centred(screen, rect[2], rect[3]))
    try:
        rect = driver.resize(min(rect[2], room_w), min(rect[3], room_h))
    except LiveError:
        return rect  # 不让改大小：留在左上角
    return driver.move_to(*centred(screen, rect[2], rect[3]))


def retro(run: Run) -> list[str]:
    """复盘材料：按顺序「想：…」→ 做了什么、结果怎样，用户中途的纠正夹在当时那一步。"""
    return [*run.retro, *run.trace[run.retro_at:]] if run.retro else list(run.trace)


def parse_sum(text: str) -> tuple[str, str, str] | None:
    """从一句话里认出算式：（第一个数, 运算符, 第二个数）。认不出返回 None。"""
    m = _EXPR.search(text)
    return (m.group(1), m.group(2), m.group(3)) if m else None


def expected(a: str, op: str, b: str) -> Decimal | None:
    try:
        x, y = Decimal(a), Decimal(b)
        return {"加": x + y, "减": x - y, "乘": x * y, "除": x / y if y else None}[OPS[op]]
    except (InvalidOperation, DivisionByZero):
        return None


def same_number(shown: str, want: Decimal | None) -> bool:
    """计算器显示的位数有限：除不尽时只比到它显示的那一位。"""
    if want is None:
        return False
    try:
        got = Decimal(shown)
    except InvalidOperation:
        return False
    return got == want or abs(got - want) < Decimal(10) ** got.as_tuple().exponent  # 差不到显示的最后一位


class _Gate:
    """回放的闸门：你用着电脑也不打断（走的是后台，不抢鼠标键盘），只听「停下」和急停。"""

    def __init__(self, cancelled: threading.Event, cancel_error: type[Exception]) -> None:
        self._cancelled, self._error = cancelled, cancel_error

    def check(self) -> None:
        if self._cancelled.is_set():
            raise self._error("已停下")


class BackgroundIO:
    """回放器用的「屏幕」：不动真实鼠标键盘，点击、打字都变成操作目标程序的控件。流程本身不用改。
    现在只会点击和打字；别的动作（拖动、按键…）明确报错，不假装做了。"""

    def __init__(self, target: Target, on_aim: Callable[[float, float], float | None], on_press: Callable[[], None],
                 on_type: Callable[[str], None] = lambda ch: None, sleep: Callable[[float], None] = time.sleep,
                 on_key: Callable[[str], None] = lambda combo: None) -> None:
        self._target, self._on_aim, self._on_press, self._on_type = target, on_aim, on_press, on_type
        self._on_key = on_key
        self._down: str | None = None  # 按住的是哪个键
        self._mods: list[str] = []  # 流程里按住的修饰键（Ctrl+点击）
        self._last_click: tuple[tuple[float, float], float] | None = None
        self._sleep = sleep
        self._at = (0.0, 0.0)

    def _go(self, at: tuple[float, float], plain: float = 0.0) -> None:
        """告诉页面要去哪，等光标游到（on_aim 返回要等的秒数；没返回就等 plain）。"""
        wait = self._on_aim(*at)
        self._sleep(plain if wait is None else wait)

    def calibrate(self, window, avoid=()) -> WindowGeometry:
        return self._target.geometry()

    locate_window = calibrate

    def capture(self, geo: WindowGeometry) -> np.ndarray:
        return self._target.capture()

    def mouse_position(self) -> tuple[float, float]:
        return self._at

    def move_mouse(self, x: float, y: float) -> None:
        self._at = (x, y)
        if self._down:  # 按住时移动：拖动的路上
            self._need("mouse_event")("drag", x, y, self._down)

    def _need(self, name: str):
        """这个程序不支持的动作明确报错，不假装做了。"""
        found = getattr(self._target, name, None)
        if found is None:
            raise CalibrationError(f"这个程序的回放不支持这个动作（{name}）")
        return found

    def click(self, button: str) -> None:
        at, last = self._at, self._last_click
        if last and last[0] == at and time.monotonic() - last[1] < DOUBLE_SEC:  # 流程里的双击：紧接着的第二下
            self._need("click_at")(*at, button, 2, tuple(self._mods))
            self._on_press()
            self._last_click = None
            return
        if button != "left" or self._mods:
            click_at = self._need("click_at")
        self._go(at, MOVE_TIME)
        if button == "left" and not self._mods:
            self._target.press_at(*at)
        else:
            click_at(*at, button, 1, tuple(self._mods))
        self._on_press()
        self._last_click = (self._at, time.monotonic())

    def type_char(self, ch: str) -> None:
        self._target.type_char(ch)
        self._on_type(ch)  # 真的打出去了才告诉页面，和点击一样

    def press_combo(self, combo: str) -> None:
        press = getattr(self._target, "press_key", None)
        if press is None:
            raise CalibrationError("虚拟屏回放现在只会点击和打字，这个程序不支持按键")
        self._on_key(combo)
        press(combo)

    def clear_field(self) -> None:
        clear = getattr(self._target, "clear_field", None)
        if clear:
            clear()

    def effect(self, kind: str, **_kw) -> None:
        if kind == "hover":  # 流程里的悬停：让程序收到鼠标移动
            self._go(self._at)
            self._need("hover_at")(*self._at)

    def scroll(self, dy: int, dx: int = 0) -> None:
        self._go(self._at)
        self._need("scroll_at")(*self._at, -dy, -dx)  # 流程里正数向下；系统的滚轮事件正数向上

    def mouse_down(self, button: str = "left") -> None:
        self._go(self._at)
        self._need("mouse_event")("down", *self._at, button)
        self._down = button

    def mouse_up(self, button: str = "left") -> None:
        self._need("mouse_event")("up", *self._at, button)
        self._down = None

    def key_down(self, key: str) -> None:
        self._mods.append(key)

    def key_up(self, key: str) -> None:
        if key in self._mods:
            self._mods.remove(key)

    def __getattr__(self, name: str):
        def refuse(*_a, **_k):
            raise CalibrationError(f"虚拟屏回放现在只会点击和打字，还不支持这个动作（{name}）")

        return refuse


def new_texts(before: dict, after: dict) -> str:
    """这一步做完画面上新出现的短字（计算器显示的结果、弹出的提示）：一串连着做时，中间每一步的结果也看得到，不用停下来看。"""
    old = set(before.values())
    fresh = [t.strip() for t in after.values() if t and t.strip() and t not in old and len(t.strip()) <= NEW_TEXT_CHARS]
    fresh = list(dict.fromkeys(fresh))[:NEW_TEXTS]
    return f"（新出现：{'、'.join(fresh)}）" if fresh else ""


def unseen_numbers(answer: str, read: list[str]) -> list[str]:
    """回答里的数（两位以上）在读到的内容里有没有。算出来的结果要显示在屏幕上才算。"""
    material = "".join(read).replace(",", "").replace(" ", "")
    return [n for n in dict.fromkeys(_NUMBER.findall(answer)) if n.replace(",", "") not in material]


# 说做完了：画面上却还写着「还空着 10 格」「剩余 3 个」—— 没做完就交差，比做不成还糟
_DONE_CLAIM = re.compile(r"(?:都|全|已经?|已)(?:部|都)?(?:完成|做完|填完|填好|拼好|走完|处理完|搞定)"
                         r"|全部正确|全对|通关|完成了|做完了|填完了|拼好了")
_LEFT = re.compile(r"(?:还|仍|尚)(?:有|剩|空着|差|没\S{0,2}|未\S{0,2})?\s*(\d+)\s*(?:格|个|步|处|项|题|条|张|关|块|次)"
                   r"|(?:剩余|剩下|未完成|待完成)[：:\s]*(\d+)")


_FINISHED = re.compile(r"你赢了|完成[！!了]|已完成|通关|全部正确|胜利|大功告成")


def left_on_screen(answer: str, screen: list[str]) -> str:
    """要交差了，画面上却还写着没做完的数（大于 0）：返回那段字，好告诉模型。
    说了「做完了」的一定要核对；没说也核对（回答只有几个字、像「占位」这样的也算交差）。"""
    del answer  # 只要是交差（finish）就核对；照实说没做完的该用 fail
    if any(_FINISHED.search(text) for text in screen):  # 画面上已经写着做成了（「你赢了！」）：「还剩 5 张」是对手的，不是没做完
        return ""
    for text in screen:
        for m in _LEFT.finditer(text):
            if int(m.group(1) or m.group(2)) > 0:
                return m.group(0).strip()
    return ""


_OPEN_VERB = re.compile(r"^(?:请|帮我|你)?(?:打开|启动|用|在|去|进)+")


def said_names(target: str, said: list[str]) -> list[str]:
    """用户原话里包含这个名字的更长的叫法（「打开练习扫雷」里的「练习扫雷」）：模型缩短了名字时照原话再开一次。"""
    name = target.strip()
    if len(name) < 2:
        return []
    out: list[str] = []
    for text in said:
        for piece in re.findall(rf"[^\s，。,.、；;：:！!？?「」\"']*{re.escape(name)}[^\s，。,.、；;：:！!？?「」\"']*", text):
            piece = _OPEN_VERB.sub("", piece)
            piece = re.split(r"(?:里|上|中)(?:的|把|，|$)", piece)[0]
            if piece != name and name in piece and piece not in out:
                out.append(piece)
    return out


_CHANGED = re.compile(r"改成|换成|改为|换为|不要.{0,6}要")


def _head_after(m: walking.Map, keys: list[str]) -> int | None:
    """按完这串转向 / 前进键以后面朝哪。"""
    head = m.head
    if head is None:
        return None
    for k in keys:
        head = (head + walking.TURNS.get(k.casefold(), 0)) % 4
    return head


_MOVE_KEYS = {"up", "down", "left", "right", "arrowup", "arrowdown", "arrowleft", "arrowright", "w", "a", "s", "d", "space"}
MOVES_ONLY = 8  # 这么多步以上全是方向键：是这一局的走法，下次地图一变就不对，不存流程，也省下整理和判断的时间


def just_moves(steps: list[Recorded]) -> bool:
    return len(steps) >= MOVES_ONLY and all(s.key.casefold() in _MOVE_KEYS and not s.box for s in steps)


def typed_stale(one: dict, variables: dict, task: str, steers: list[str]) -> str:
    """用户中途说了「改成……」，要输入的却还是一开始说的内容：返回那段旧内容，没有就返回空。"""
    if not isinstance(one, dict) or one.get("tool") != "type" or not any(_CHANGED.search(x) for x in steers):
        return ""
    args = one.get("args") or {}
    values = {**variables, **(args.get("inputs") if isinstance(args.get("inputs"), dict) else {})}
    text = re.sub(r"\{([^{}]+)\}", lambda m: str(values.get(m.group(1), m.group(0))), str(args.get("text", ""))).strip()
    if len(text) < 2 or text not in task or any(text in x for x in steers):
        return ""
    return text


def typed_unseen(one: dict, variables: dict, read: list[str]) -> list[str]:
    """要打进去的数（单号、金额）在这次读到 / 用户说过的内容里没有：多半是模型自己编的。"""
    if not isinstance(one, dict) or one.get("tool") != "type":
        return []
    args = one.get("args") or {}
    values = {**variables, **(args.get("inputs") if isinstance(args.get("inputs"), dict) else {})}
    text = re.sub(r"\{([^{}]+)\}", lambda m: str(values.get(m.group(1), m.group(0))), str(args.get("text", "")))
    return unseen_numbers(text, read)


def _entries(seen: dict, groups: dict) -> list[tuple[str, str]]:
    """同一条的字连成一行（「3楼 甲一 LV3 | 东西用两天就坏了 | 赞 26」）：翻走以后也分得清哪句是谁说的。"""
    out: list[tuple[str, list[str]]] = []
    last = object()
    for ref, text in seen.items():
        g = groups.get(ref)
        if g is None or g != last or not out:
            out.append((ref, []))
        out[-1][1].append(text)
        last = g
    return [(ref, " | ".join(texts)) for ref, texts in out]


def blind(screen) -> bool:
    """控件里几乎读不到字：这个程序的内容要靠看画面。"""
    return sum(len(text.strip()) for _, text in screen) < BLIND_CHARS


def remember_viewed(viewed: dict[str, None], screen) -> None:
    """记下这件事里看过的字（按看到的先后，重复的不记）。"""
    for _, text in screen:
        if len(text.strip()) >= 2:
            viewed.setdefault(text.strip())


def keep_in_order(viewed: dict[str, None], lines) -> None:
    """一口气读完的长内容，按它在页面上从上到下的顺序记（从下往上翻着读的也一样）：不然最早的反而排在最后，
    问「第一条」「最后一条」时模型分不清哪头是哪头。"""
    for text in lines:
        text = text.strip()
        if len(text) >= 2:
            viewed.pop(text, None)
            viewed[text] = None


def both_ends(lines) -> str:
    """读到的内容最上面和最下面各是什么：直接告诉模型，不用它自己从一长串里找头尾。"""
    text = [x.strip() for x in lines if len(x.strip()) >= 2]
    if not text:
        return ""
    top, bottom = " / ".join(text[:3])[:EDGE_CHARS], " / ".join(text[-3:])[-EDGE_CHARS:]
    return f"。最上面是：「{top}」；最下面是：「{bottom}」"


def off_screen(viewed: dict[str, None], screen) -> tuple[str, ...]:
    """当前画面已经有的不用再说一遍；太多时留最新的，省得模型越读越慢。"""
    now = {text.strip() for _, text in screen}
    kept: list[str] = []
    room = VIEWED_MAX
    for text in reversed([t for t in viewed if t not in now]):
        room -= len(text)
        if room < 0:
            break
        kept.append(text)
    return tuple(reversed(kept))


def _submits(one: dict, seen: dict) -> bool:
    """这一步会把东西发出去 / 提交出去：点「发送」「发表」这类按钮，或按回车。"""
    if not isinstance(one, dict):
        return False
    args = one.get("args") or {}
    if one.get("tool") == "press_key":
        return str(args.get("key", "")).strip().casefold() in NOT_PLAIN - {"esc", "escape"}
    if one.get("tool") != "click":
        return False
    target = str(args.get("target", ""))
    return bool(_SUBMIT_LIKE.search(seen.get(target, target)))


def _plain_key(one: dict) -> bool:
    """连按时可以不等画面的键：组合键可能是复制粘贴，回车可能发出去，都要看结果。"""
    if not isinstance(one, dict) or one.get("tool") != "press_key":
        return False
    key = str((one.get("args") or {}).get("key", "")).strip().casefold()
    return bool(key) and key not in NOT_PLAIN and ("+" not in key or key == "+")


@dataclass
class _Sub:
    """一次多步里的一步。"""

    tool: str
    args: dict
    think: str
    quick: bool = False  # 连按里不是最后一下：只按，不等画面


class _Stuck:
    """卡住的阶梯：动作重复、画面不变、连续失败，先提醒，最后才叫停。"""

    STOP = "stop"
    NUDGE = "提醒：这样一直没有进展。换一条明显不同的路，或者用 ask_user 问用户，或者用 fail 交出已有的结果、说明缺什么"

    ASK = ("提醒：已经连着失败 {n} 次。别再自己试了：用 ask_user 说清楚卡在哪、问用户怎么办，"
           "或者用 fail 交出已有的结果、说明缺什么")

    def __init__(self, tries: int = effort.tries(None)) -> None:
        self.same, self.flat, self.bad = 0, 0, 0
        self.last = ""
        self.tries = tries  # 连着失败几次就该问用户（人格的勤奋定的）

    def _failed(self) -> str:
        """连着失败：到了该问的次数就让它问；之前提醒换路；问了还接着失败，再留几次就叫停。"""
        if self.bad >= max(self.tries + FAIL_GRACE, min(FAIL_STOP, self.tries * 2 + 2)):
            return self.STOP
        if self.bad == self.tries:
            return self.ASK.format(n=self.tries)
        return self.NUDGE if self.bad in FAIL_NUDGES and self.bad < self.tries else ""

    @staticmethod
    def _level(n: int, ladder: tuple[int, int, int]) -> str:
        return _Stuck.STOP if n >= ladder[2] else _Stuck.NUDGE if n in ladder else ""

    def after(self, tool: str, args: str, last_done: str) -> str:
        if tool in ("finish", "fail", "ask_user", "to_review"):
            return ""
        answer = f"{tool}{args}"
        self.same = self.same + 1 if answer == self.last else 1
        self.last = answer
        self.flat = self.flat + 1 if last_done.endswith("（画面没有变化）") else 0
        self.bad = self.bad + 1 if "失败" in last_done and not last_done.startswith("提醒") else 0
        levels = [self._failed(), self._level(self.same, SAME_LADDER), self._level(self.flat, NO_CHANGE_LADDER)]
        return self.STOP if self.STOP in levels else next((x for x in levels if x), "")


_COUNTER = re.compile(r"已|共|步|次|秒|分钟|计时|得分|分数")


class _Revisits:
    """局面绕回来了：同一个画面（步数、计时这类计数不算）这件事里第三次出现，多半是把上一步又撤了回去。
    不分游戏、不分程序：解谜来回推、迷宫在同一格同一朝向转圈、页面来回切都算。"""

    AGAIN = 2  # 之前已经见过几次才提醒
    NOTE = ("提醒：现在的局面之前已经出现过 {n} 次了，你在来回打转（刚才那步很可能把前面的一步撤了回去）。"
            "先把从这里到目标的整条路线想清楚、记下来，再一步步照着做；不要做和上一步正好相反的动作")

    def __init__(self) -> None:
        self.count: dict[tuple, int] = {}

    @staticmethod
    def key(texts, where=None) -> tuple:
        return (tuple(re.sub(r"\d+", "#", t) if _COUNTER.search(t) else t for t in texts), where)

    def after(self, texts, where=None) -> str:
        """这一步看到的画面；该提醒就返回提醒的话。画面空着（还没打开程序）不算。"""
        if not texts:
            return ""
        k = self.key(texts, where)
        self.count[k] = self.count.get(k, 0) + 1
        n = self.count[k] - 1
        return self.NOTE.format(n=n) if n >= self.AGAIN else ""


class _Recording:
    """模型新建流程时走过的每一步。"""

    def __init__(self) -> None:
        self.steps: list[Recorded] = []
        self.geo: WindowGeometry | None = None
        self.reference = None
        self.app = ""
        self.mixed = False  # 这次操作了不止一个程序：流程只记一个窗口，存下来回放会点错地方

    def before(self, driver: Driver) -> np.ndarray | None:
        """动作之前的画面。第一次顺便记下窗口：流程的参考图和尺寸。"""
        try:
            shot = driver.capture()
            if self.geo is None:  # geometry 自己也要截一张，只在第一次要
                self.geo, self.reference, self.app = driver.geometry(), shot, driver.app_name()
            elif driver.app_name() != self.app:
                self.mixed = True
        except (LiveError, CalibrationError):
            return None
        return shot

    def click(self, label: str, shot: np.ndarray, rect: Rect | None, *, by_image: bool = True) -> None:
        if rect is None or self.geo is None:
            return
        scale = shot.shape[1] / self.geo.width
        x, y, w, h = rect[0] - self.geo.x, rect[1] - self.geo.y, rect[2], rect[3]
        if not by_image:
            self.steps.append(Recorded(label, shot, (x, y, w, h)))
            return
        crop = shot[round(y * scale):round((y + h) * scale), round(x * scale):round((x + w) * scale)].copy()
        if crop.size:
            twins = len(find_all(shot, crop, LOOKALIKE)[0]) > 1
            self.steps.append(Recorded(label, shot, (x, y, w, h), crop, lookalike=twins))

    def gesture(self, label: str, shot: np.ndarray, kind: str, rect: Rect | None, to: Rect | None = None, **more) -> None:
        """双击、右键、悬停、拖动、滚动：按位置存（窗口内坐标）。"""
        if self.geo is None:
            return
        def center(r):
            return ((r[0] + r[2] / 2 - self.geo.x, r[1] + r[3] / 2 - self.geo.y))
        at = center(rect) if rect else (self.geo.width / 2, self.geo.height / 2)
        size = (self.geo.width, self.geo.height)
        gesture = {"kind": kind, "at": at, "to": center(to) if to else None, "size": size, **more}
        self.steps.append(Recorded(label, shot, gesture=gesture))

    def waits(self, label: str, seconds: float) -> None:
        if self.reference is not None:
            self.steps.append(Recorded(label, self.reference, gesture={"kind": "wait", "seconds": seconds}))

    def anchor(self, driver: Driver) -> Rect:
        """页面锚点：这几步画面里一直没变的一块。标题栏不一定行：字典的标题会跟着查的词变。"""
        if self.geo is None or not self.steps:
            raise LiveError("还没有做过任何步骤，没东西可存")
        frames = [self.reference, *(s.shot for s in self.steps), driver.capture()]
        region = pick_stable_region(frames, frames[0].shape[1] / self.geo.width)
        return tuple(region) if region else (0.0, 0.0, self.geo.width, min(28.0, self.geo.height))

    def fixed(self, variables: dict) -> list[Recorded]:
        """只存固定的路：点到这次内容（比如搜索结果里的「外滩」）就停，后面每次都不一样，回放时交给模型。"""
        values = [v for v in variables.values() if v]
        kept = []
        for step in self.steps:
            if step.lookalike or (not step.text and any(v in step.label for v in values)):
                break
            kept.append(step)
        return kept


def _uses(steps: list[Recorded], variable: str) -> bool:
    return any(f"{{{variable}}}" in s.text for s in steps)


class LiveRunner:
    """同一时间只跑一个任务。页面轮询 state() 和 frame()，version 变了才取。"""

    def __init__(self, make: Callable[[], Tools] | None, library: Library | None = None, *,
                 sleep: Callable[[float], None] = time.sleep, cancel_error: type[Exception] = LiveCancelled,
                 agent: Callable[[], tuple[Display, Driver]] | None = None, plan: Callable | None = None,
                 judge: Callable[[str, str], str] | None = None, learn: Callable[[list[str]], None] | None = None,
                 read_text: Callable[[np.ndarray], str] | None = None,
                 tidy: Callable[[str, list[str], tuple[str, ...]], list[int] | None] | None = None,
                 lessons: Callable[[str, list[str]], None] | None = None,
                 review: Callable[..., int] | None = None,
                 chat: Callable[[str, tuple, str], str | None] | None = None, quiet: float = 8.0,
                 reach: Callable[[str, tuple, str], str | None] | None = None,
                 record: Callable[[dict], None] | None = None,
                 motion: Callable[[], bool] = lambda: False, game: Callable[[], dict | None] | None = None) -> None:
        self._game = game  # 实时游戏交给游戏智能体（cyber_worker.game，子进程）：给它的环境变量；None = 这里交不了
        self._motion = motion  # 「显示操作效果」开着：光标按规划的路线游过去，到了才按
        self._glider: glide.Glider | None = None  # 光标现在在哪、朝哪（虚拟屏上的点）
        self._record = record  # 一件事做完，把每一步用了多久交出去存起来
        self._acting: tuple[float, int] | None = None  # 正在动手的这一步：从什么时候开始、当时已经做了几件事
        self._reach = reach  # 主动找你说一句（问候、关心）：页面看时机，这里问模型
        self._chat = chat  # 闲聊走短路：只带很短的说明问一次，是闲聊就直接回；要动手、拿不准返回 None，走完整流程
        self._quiet = quiet  # 后台整理（记忆、经验）等你这么久不说话再做，不挡你的下一句
        self._said_at = 0.0
        self._read_text = read_text  # 认字：控件读不到的程序（比如微信）靠它看画面
        self._make = make
        self._agent_tools, self._plan = agent, plan  # 模型操作用的程序和规划（engine/planner），由外面传进来
        self._judge, self._learn = judge, learn  # 办没办成（只从办成的里学）、从用户的话里记东西
        self._tidy = tidy  # 录下的步骤哪些值得存：走错的、下次不对的不进流程
        self._lessons = lessons  # 走过弯路的：整理成这个程序的经验，下次少犯错
        self._review = review  # 模型自己写的内容放进待审队列，用户点了才发
        self._inbox: queue.Queue[str] = queue.Queue()  # 任务进行中用户说的话
        self._jobs: dict[str, Job] = {}  # 后台任务（job registry）
        self._notices: list[str] = []  # 后台任务的完成通知，交给模型前先攒着
        self._job_seq = 0
        self._persona = ""
        self.grit = effort.DEFAULT  # 人格的勤奋（1–10），页面每次发话时带来
        self.keep_display = False  # 设置 › 录制与执行 › 任务结束后保留虚拟显示器（工作室按设置给，默认留着）
        self._kept: dict | None = None  # 上一件事留下的虚拟显示器、程序、取画面的线程：下一件事接着用
        self._last_was_task = False  # 上一件是动手干活的（不是闲聊）：接着说的话也当干活
        self._history: list[tuple[str, str]] = []
        self._transcript: list[dict] = []  # 这次启动以来聊天窗里的每件事（做完的任务、它主动说的话），换页、刷新时页面照着重画
        self._queued: list[tuple[str, str]] = []  # 它在想怎么回你时你又说的话：回完一句接着回下一句
        self._prev: dict | None = None  # 接着做下一句时，上一句做完的样子
        self._library = library
        self._sleep = sleep
        self._cancel_error = cancel_error
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._run: Run | None = None
        self._map: walking.Map | None = None  # 这件事里程序记的地图（只看得到眼前的画面时用）
        self._frame: bytes | None = None
        self._step_began = 0.0
        self.version = 0
        self.frame_version = 0

    @property
    def supported(self) -> bool:
        return self._make is not None

    def state(self) -> dict | None:
        with self._lock:
            if not self._run:
                return None
            d = self._run.snapshot()
            if self._prev and self._prev["id"] != d["id"]:
                d["prev"] = self._prev  # 上一句刚做完就接着做排队的下一句：页面靠这个把上一句收尾，不卡在「操作中」
            return d

    def transcript(self) -> list[dict]:
        """这次启动以来聊天窗里的记录，按先后：{"kind": "run", "run": 做完时的样子} / {"kind": "reach", "text": 它主动说的话}。
        正在做的那件不在里面（页面照常跟上它）。只在内存里，程序重启才清空：刷新、换页都还在，模型记得的最近几轮也一样。"""
        with self._lock:
            return list(self._transcript)

    def _keep(self, entry: dict) -> None:
        with self._lock:
            self._transcript = [*self._transcript, entry][-TRANSCRIPT:]

    def reach(self, why: str, persona: str = "") -> str | None:
        """它主动开口（页面定的时机：在线时间、你有一阵没说话）。手上有活、有话排着队就不说；
        说了就记进最近的对话（用户那一句是空的），你接着回它也听得懂。"""
        if self._reach is None:
            return None
        with self._lock:
            if (self._run and self._run.status in ACTIVE) or self._queued:
                return None
            history = tuple(self._history)
        text = self._reach(why, history, persona)
        if not text:
            return None
        with self._lock:
            if (self._run and self._run.status in ACTIVE) or self._queued:
                return None  # 它想的时候你发话了：不插嘴
            self._history = [*self._history, ("", text)][-HISTORY:]
        self._keep({"kind": "reach", "text": text})
        return text

    def frame(self) -> bytes | None:
        return self._frame

    def _background(self, name: str, fn: Callable, *args) -> None:
        """记忆、经验这类后台整理：等手上没活、你一阵子没说话再问模型，免得你接着问的那句排在它后面。"""
        def go():
            give_up = time.monotonic() + 600
            while time.monotonic() < give_up:
                with self._lock:
                    busy = bool(self._run and self._run.status in ACTIVE)
                if not busy and time.monotonic() - self._said_at >= self._quiet:
                    break
                time.sleep(0.5)
            fn(*args)
        threading.Thread(target=go, daemon=True, name=name).start()

    def say(self, text: str, persona: str = "", flow: str = "") -> tuple[str, bool | str]:
        """用户说了一句话：干活时交给它（插话、回答问题）；它还在想怎么回上一句就排队（"queued"）；否则开始新任务。
        返回（任务 id, True 交给了进行中的 / "queued" 排队 / False 新开的）。"""
        self._said_at = time.monotonic()
        with self._lock:
            run = self._run
            active = bool(run and run.status in ACTIVE and self._plan is not None)
        if active and not (run.steps or run.live or run.task) and run.status != "waiting":
            # 它只是在想怎么回你一句话（还不知道要动手）：你再说的是下一句，排队，回完这句接着回，不当成插话。
            # 已经确定要干活（页面写着「规划中」）就是插话，和动了手以后一样
            with self._lock:
                self._queued.append((text, persona))
                self.version += 1
            return run.id, "queued"
        if active:
            with self._lock:
                run.told += 1
                run.talk.append({"you": text, "at": len(run.steps), "heard": False, "reply": "",
                                 "answer": run.status == "waiting"})  # answer：回答它问的问题，照常进聊天框
                self.version += 1
            self._inbox.put(text)
            return run.id, True
        return self.start(text, persona, flow), False

    def _next(self, stopped: bool) -> None:
        """这一句做完了：排着队的、插了话却没来得及读的，合成一句一起交给它（一次回完，不一句一句排着回），
        一句都不丢。你点了停下就都不做了。"""
        leftover = []
        while True:
            try:
                leftover.append((self._inbox.get_nowait(), self._persona))
            except queue.Empty:
                break
        with self._lock:
            pending = [] if stopped else [*leftover, *self._queued]
            self._queued = []
        if pending:
            text, persona = "\n".join(t for t, _ in pending), pending[-1][1]
            with self._lock:
                self._prev = self._run.snapshot() if self._run else None
            self.start(text, persona)

    def start(self, text: str, persona: str = "", flow: str = "") -> str:
        if self._make is None or self._library is None:
            raise LiveError("这台电脑还不能直播", "虚拟屏直播目前只支持 macOS，Windows 版之后会加上。")
        with self._lock:
            if self._run and self._run.status in ACTIVE:
                raise LiveBusy
            self._cancel.clear()
            self._inbox = queue.Queue()
            self._persona = persona
            self._frame = None
            self.frame_version += 1
            self._run = Run(uuid.uuid4().hex, text, flow=flow)
            self._glider = None  # 新的一件事：光标重新游进来
            run = self._run
            self.version += 1
        threading.Thread(target=self._work, args=(run,), daemon=True, name="live-run").start()
        return run.id

    def cancel(self) -> bool:
        """停下（「停下」按钮、急停）。返回当时有没有任务在跑。"""
        with self._lock:
            running = bool(self._run and self._run.status in ACTIVE)
        if running:
            self._cancel.set()
        return running

    # ---------- 任务线程 ----------
    def _touch(self) -> None:
        with self._lock:
            self.version += 1

    def _end(self, run: Run, status: str, **fields: str) -> None:
        with self._lock:
            self._finish_step(run)
            run.status = status
            for k, v in fields.items():
                setattr(run, k, v)
            run.ended = time.monotonic()
            self.version += 1

    def _check(self) -> None:
        if self._cancel.is_set():
            raise LiveCancelled

    def _begin(self, run: Run, name: str, think: str, action: str = "") -> Step:
        """开始新的一步：上一步记下用时，这一步排到链上。"""
        self._check()
        step = Step(name, think, action)
        with self._lock:
            self._finish_step(run)
            run.steps.append(step)
            self.version += 1
        self._step_began = time.monotonic()
        return step

    def _phase(self, run: Run, phase: str) -> None:
        """在等模型还是在动手：变了才通知页面。"""
        if run.phase != phase:
            with self._lock:
                run.phase = phase
                self.version += 1

    def _finish_step(self, run: Run) -> None:
        if run.steps and run.steps[-1].sec is None:
            run.steps[-1].sec = round(time.monotonic() - self._step_began, 1)

    def _warm(self, run: Run, held: dict) -> None:
        """要动手的事：模型想第一步的同时先把虚拟屏建好（建屏要一两秒），它一决定打开程序就能开，直播窗早点出来。
        只是聊天、问问题的不建（_HANDS 认不出要动手就不建）。"""
        if self._agent_tools is None or not _HANDS.search(run.text) or "display" in held:
            return

        def go():
            try:
                display, driver = self._agent_tools()
                held["display"] = display  # 收尾照样关掉：没用上也不会留着
                held["warm"] = (display, driver, display.start())
            except Exception:  # noqa: BLE001 —— 先建没建成，打开程序时照原样再建
                held.pop("warm", None)

        held["warming"] = threading.Thread(target=go, daemon=True, name="live-warm")
        held["warming"].start()

    def _tools(self, held: dict):
        """要开程序了：上一件事留下的虚拟显示器、先建好的就用它，没有再现建。"""
        if "display" in held and "target" in held:
            return held["display"], held["target"]
        if "warming" in held:
            held.pop("warming").join(WARM_WAIT)
        warm = held.pop("warm", None)
        if warm:
            held["warm_for"], held["warm_screen"] = warm[0], warm[2]
            return warm[0], warm[1]
        return self._agent_tools()

    def _show(self, run: Run, held: dict, stop: threading.Event, display: Display, target) -> Rect:
        """开虚拟屏、开始往页面送画面。先建好了、上一件事留下的就不再建。"""
        if held.get("display") is display and "screen" in held:
            screen = held["screen"]
        else:
            held.update(display=display, target=target)
            screen = held.pop("warm_screen", None) if held.get("warm_for") is display else None
            screen = held["screen"] = screen or display.start()
            held["pump"] = threading.Thread(target=self._pump, args=(display, stop), daemon=True, name="live-frames")
            held["pump"].start()
        with self._lock:
            run.live = True
            self.version += 1
        return screen

    def _pump(self, display: Display, stop: threading.Event) -> None:
        while not stop.is_set():
            shot = display.frame()
            if shot is not None and shot != self._frame:
                self._frame = shot
                self.frame_version += 1
            stop.wait(FRAME_GAP)

    def _work(self, run: Run) -> None:
        with self._lock:  # 用到才开的虚拟屏、程序、取画面的线程；上一件事留下的接着用
            held, self._kept = self._kept or {}, None
        stop_frames = held.setdefault("stop", threading.Event())
        if "screen" in held:  # 留着的虚拟显示器：直播窗马上就有画面
            with self._lock:
                run.live = True
                self.version += 1
        ending: dict = {"status": "done"}
        try:
            parts = parse_sum(run.text)
            if run.flow and self._agent_tools is not None:  # 点名的流程：照存好的步骤做，不经过模型
                ending.update(self._named(run, held, stop_frames))
            elif self._plan is not None and self._agent_tools is not None:  # 做什么、开什么程序都由模型按这句话决定
                ending.update(self._agent(run, held, stop_frames))
            elif parts is None:
                raise LiveError("现在还没接模型，只会用计算器做算术", "试试：打开计算器算一下 1+1")
            else:
                step = self._begin(run, "查找现成流程", "先看看有没有能复用的流程")
                flow_id = self._library.find(FLOW_NAME)
                step.name = f"找到现成流程「{FLOW_NAME}」" if flow_id else "没有现成流程，要新建"
                self._touch()
                screen = self._show(run, held, stop_frames, *self._make())
                ending.update(self._reuse(run, screen, held["target"], flow_id, parts) if flow_id
                              else self._build(run, screen, held["target"], parts))
            if "display" in held:
                self._sleep(LINGER)
        except LiveCancelled:
            did = "、".join(s.name for s in run.steps[-5:] if not s.failed)
            ending = {"status": "stopped", "note": f"已停下。停之前做了：{did}" if did else "已停下，还没做什么。"}
        except LiveError as e:
            ending = {"status": "failed", "error": str(e), "hint": e.hint}
        except Exception as e:  # noqa: BLE001 —— 后台线程，任何错误都要让页面知道，不能一直转圈
            traceback.print_exc()  # 意外的错：完整的报错打到运行 studio 的终端里，好查是哪一行
            ending = {"status": "failed", "error": f"出错了：{e}", "hint": "再试一次；还不行就把这句话告诉开发者。"}
        self._stop_jobs()  # 这件事结束：后台任务一律停掉，不留孤儿进程
        if self.keep_display and "screen" in held:  # 设置里要保留：虚拟显示器和上面的程序都留着，下一件事接着用
            ending["kept"] = True
            with self._lock:
                self._kept = held
        else:
            self._close(held)
        self._close_ask(run)
        self._last_was_task = run.task
        answer = ending.get("note") or ending.get("error") or ("（这件事中途被停下了）" if ending["status"] == "stopped" else "")
        if self._record and run.asks:
            with suppress(Exception):  # 记不上不影响这件事本身
                self._record({"text": run.text, "status": ending["status"], "sec": round(time.monotonic() - run.began, 1),
                              "answer": answer, "asks": run.asks})
        self._history = [*self._history, (run.text, answer)][-HISTORY:]
        if self._learn and ending["status"] == "done":
            self._background("live-learn", self._learn, run.said or [run.text])
        if self._lessons and ending["status"] in ("done", "failed") and worth_learning(run.trace):
            goal = "；".join(run.said or [run.text])
            self._background("live-lessons", self._lessons, goal, retro(run))
        stopped = ending["status"] == "stopped"
        self._end(run, ending.pop("status"), **ending)  # 收尾干净了才告诉页面结束
        self._keep({"kind": "run", "run": past(run.snapshot())})
        self._next(stopped)

    def _named(self, run: Run, held: dict, stop: threading.Event) -> dict:
        """点名要跑的流程：在虚拟屏里照存好的步骤回放（判断、结束照流程走），每一步照常上思考链。"""
        with self._lock:
            run.task = True
            self.version += 1
        name = run.flow
        found = self._library.backstage(name)
        if found is None:
            raise LiveError(f"没有叫「{name}」的流程", "到应用页看看它还在不在。")
        flow_id, start = found
        self._begin(run, f"用现有流程「{name}」", "照存好的步骤做").hit = True
        display, driver = self._tools(held)
        screen = self._show(run, held, stop, display, driver)
        driver.open(start)
        place(driver, screen)
        status, detail = self._replay_backstage(run, screen, driver, flow_id, start, {}, name)
        self._library.note_replay(flow_id, status in ("ok", "held", "ended"))
        if status == "cancelled":
            raise LiveCancelled
        if status == "ok":
            return {"note": detail or f"「{name}」做完了。", "flow_id": flow_id}
        return {"status": "failed", "error": detail or f"「{name}」没做完。", "hint": ""}

    def _close_ask(self, run: Run) -> None:
        """上一次问完模型以后动手用了多久、做了什么，补进那一条。"""
        if self._acting is None or not run.asks:
            return
        began, had = self._acting
        self._acting = None
        run.asks[-1].update(act=round(time.monotonic() - began, 1), did=[x[:200] for x in run.trace[had:]])

    @staticmethod
    def _close(held: dict) -> None:
        """关掉虚拟显示器和这次自己开的程序（程序先放回原处）。"""
        for quiet in (lambda: "target" in held and held["target"].close(), lambda: "stop" in held and held["stop"].set(),
                      lambda: "pump" in held and held["pump"].join(1), lambda: "display" in held and held["display"].stop()):
            try:
                quiet()
            except Exception:  # noqa: BLE001, S110 —— 收尾出错不能盖住任务本身的结果
                pass

    def release(self) -> None:
        """不再保留了（设置关掉、工作室退出）：上一件事留下的虚拟显示器和程序现在就关。正在做的那件做完会照设置收尾。"""
        with self._lock:
            kept, self._kept = self._kept, None
        if kept:
            self._close(kept)

    def _agent(self, run: Run, held: dict, stop: threading.Event) -> dict:
        """模型一步一步决定，这里照做并把结果（含失败）告诉它：走一步看一步，错了它换办法。
        步数和重复次数的上限在这里，不靠模型自觉。"""
        done: list[str] = run.trace  # 同一份：收尾时整理经验
        viewed: dict[str, None] = {}  # 这件事里看过的字：翻走的也还记得
        before: set[str] = set()  # 上一步画面上的编号：这一步新出现的要标出来
        building, variables, driver, screen = None, {}, held.get("target"), held.get("screen")
        self._warm(run, held)
        operations = tuple(self._library.operations())
        if (self._chat is not None and not tasky(run.text, operations)
                and not goes_on(run.text, self._last_was_task)):  # 看着像闲聊、提问：先走短路
            answer = self._chat(run.text, tuple(self._history), self._persona)
            if answer:
                done.append("直接回答（不用操作电脑）")
                return {"note": answer}
        with self._lock:  # 走到这里就是要认真做的事（一看就要动手，或者闲聊短路交回来了）：告诉页面
            run.task = True
            self.version += 1
        looked = False  # 「查流程」这一步：真要动手才显示，打个招呼不用
        rec = _Recording()  # 这次新建走过的每一步：存下来就是用户在应用页看到的流程
        stuck = _Stuck(effort.tries(self.grit))
        revisits = _Revisits()
        steers: list[str] = []
        saved_flow, used_flow, checked, ready, description = "", "", False, driver is not None, ""  # 留着的程序：开着就能接着做
        acted = False  # 提醒过「还没操作过」
        asked: list[str] = []
        totaled = False  # 核对过总数
        unfinished = False  # 核对过「画面上还写着没做完」
        doubted: set[str] = set()  # 提醒过「这个数没读到」的：再坚持就照做
        singles = 0  # 连着几次「问一次、做一下」
        thoughts: list[str] = []  # 前几步模型自己想的
        self._map = walking.Map()  # 只看得到眼前的画面时，程序替模型记地图

        def made_up(one: dict) -> bool:
            old = typed_stale(one, variables, run.text, steers)
            if old and old not in doubted:
                doubted.add(old)
                done.append(f"用户后来说了「{steers[-1]}」，要输入的「{old}」还是改之前的内容，这一步先没做。"
                            "按用户新说的输入；用了变量就在 type 里带 inputs 把它改掉")
                return True
            read = [run.text, *steers, *done, *viewed, *(x for p in self._history for x in p)]
            new = [n for n in typed_unseen(one, variables, read) if n not in doubted]
            if new:
                doubted.update(new)
                done.append(f"要输入的 {'、'.join(new)} 在这次读到的内容里没有，这一步先没做。"
                            "回到画面看清楚真实的内容再输入；还在加载就等一等（wait_for）")
            return bool(new)

        news = (0, 0)  # 上次有进展时：看过多少字、走过多少格
        fresh_at = 0
        for asked_times in range(AGENT_STEPS_MAX):
            self._check()
            now = (len(viewed), len(self._map.visited))
            if now[0] > news[0] or now[1] > news[1]:
                news, fresh_at = (max(now[0], news[0]), max(now[1], news[1])), asked_times
            if asked_times >= AGENT_STEPS and asked_times - fresh_at > PROGRESS_WITHIN and not self._running_jobs():
                break  # 问了很多次，最近又一直没有新东西：不是还在往前走，是在耗
            new_words = self._take_steers()
            steers += new_words
            done.extend(f"用户刚补充：{w}" for w in new_words)  # 中途纠正也是弯路：做完复盘时看得到在哪一步说的
            run.said = [run.text, *steers]
            self._close_ask(run)
            looking = time.monotonic()
            seen = tuple(driver.elements()) if driver and ready else ()
            remember_viewed(viewed, seen)
            if done and not done[-1].endswith("（画面没有变化）"):  # 画面没变是另一回事，_Stuck 管
                where = (self._map.pos, self._map.head) if self._map.on else None  # 迷宫：同样的走廊到处都是，要按位置分
                if back := revisits.after([t for _, t in seen], where):
                    done.append(back)
            refs = {r for r, _ in seen}
            fresh = frozenset(refs - before) if before else frozenset()  # 第一眼全是新的，不用标
            before = refs
            self._phase(run, "think")
            thinking = time.monotonic()
            d = self._plan(run.text, building, variables, tuple(done), seen, operations, tuple(self._history),
                           steers=tuple(steers), persona=self._persona,
                           note="；".join(x for x in (driver.screen_note(), self._map.summary()) if x) if seen else "",
                           viewed=off_screen(viewed, seen), groups=getattr(driver, "groups", dict)() if seen else {},
                           fresh=fresh, thoughts=tuple(thoughts[-THOUGHTS:]), new_words=tuple(new_words),
                           **self._job_situation(done))
            decided = time.monotonic()
            run.asks.append({"at": round(decided - run.began, 1), "read": round(thinking - looking, 1),
                             "think": round(decided - thinking, 1), "gear": getattr(self._plan, "gear", ""),
                             "tool": d.tool if d else "", "thought": (d.think if d else "")[:200]})
            self._acting = (decided, len(done))
            self._check()
            run.retro += done[run.retro_at:]
            run.retro_at = len(done)
            if d is not None:
                run.retro.append(f"想：{d.think}" + (f"（回用户：{d.reply}）" if getattr(d, "reply", "") else ""))
            if new_words and d is not None and getattr(d, "reply", ""):  # 模型回了插话：给最后一句，页面冒在头顶
                with self._lock:
                    heard_now = [t for t in run.talk if t["heard"] and not t["answer"] and not t["reply"]]
                    if heard_now:
                        heard_now[-1]["reply"] = d.reply
            self._phase(run, "act")
            if d is None:
                raise LiveError("模型没有给出能做的下一步", "换个说法再试一次。")
            a = d.args
            advice = "" if d.tool in ("wait_agent", "job_kill") else stuck.after(d.tool, str(a), done[-1] if done else "")
            if getattr(d, "note", ""):  # 画面翻走就看不到了：记在这里，后面每一步都看得到
                done.append(f"记下：{d.note}")
            if advice == _Stuck.STOP:
                raise LiveError("试了很多次还是没有进展", "打开这个程序看看卡在哪，或者换个说法。")
            if advice:
                done.append(advice)
            if not looked and d.tool in ("reuse_flow", "create_flow"):
                looked = True
                self._begin(run, f"找到能用的流程「{a.get('flow')}」" if d.tool == "reuse_flow" else "没有能用的流程，要新建",
                            "先看现有的流程，有能用的就不用重新操作")
            if d.tool == "finish":
                answer = str(a.get("result", ""))
                if building and ready and not rec.steps and not acted:  # 程序可能还留着上次的内容（计算器留着上次的结果）
                    acted = True
                    done.append("这次还没有操作过，画面上的内容可能是上次留下的，不算这次的结果。"
                                "用户要算、要查的要真的操作；只是让你打开程序就再 finish 一次")
                    continue
                read = [run.text, *steers, *done, *(t for _, t in seen), *viewed, *(x for p in self._history for x in p)]
                left = left_on_screen(answer, [t for _, t in seen])
                if left and not unfinished:  # 要交差了，画面上还写着没做完：退回一次
                    unfinished = True
                    claimed = "你说做完了，可" if _DONE_CLAIM.search(answer) else ""
                    done.append(f"{claimed}画面上还写着「{left}」，说明还没做完。"
                                "用户要你做完就接着做，做不完就用 fail 照实说做到哪了；用户只是让你看一看，就照实回答再 finish")
                    continue
                unseen = unseen_numbers(answer, read)
                if unseen and not checked:  # 交出之前核对一次：数字要是真读到的
                    checked = True
                    done.append(f"回答里的 {'、'.join(unseen)} 在这次读到的内容里没有。再看一眼；还确认不了就照实说确认不了")
                    continue
                counted = [int(m) for x in done for m in _COUNTED.findall(x)]
                said = [int(m) for m in _TOTAL.findall(answer)]
                if counted and said and not totaled and any(abs(n - max(counted)) > max(3, max(counted) // 5) for n in said):
                    totaled = True  # 总数要照读到的数：差得多就再核对一次
                    done.append(f"回答里说一共 {'、'.join(map(str, said))}，读全部时一共读到 {max(counted)} 段。"
                                "总数要照真读到的数；数不准就别说总数，只说找到的那几条")
                    continue
                goal = "；".join([run.text, *steers])  # 用户中途改了主意，按改过的算
                building_done = building and rec.steps and not rec.mixed and not just_moves(rec.steps)
                outcome = self._judge(goal, answer) if self._judge and (building_done or saved_flow) else "done"
                if outcome not in ("done", "unknown"):  # 只从办成的里学
                    if saved_flow:
                        self._library.discard(saved_flow)
                    saved_flow, building_done = "", False
                if building_done:  # 省一次问模型：做完了直接存
                    kept = self._worth_keeping(run, rec, variables, goal, done)
                    try:
                        if kept:
                            saved_flow = self._library.save_built(
                                building, rec.app, rec.geo, rec.reference, rec.anchor(driver), kept,
                                variables=tuple(v for v in variables if _uses(kept, v)), description=description)
                    except (LiveError, ValueError, OSError):
                        saved_flow = ""  # 没存上不影响回答
                return {"result": answer, "note": answer or "做完了。", "flow_id": saved_flow or used_flow}
            if d.tool == "fail":
                raise LiveError(str(a.get("reason", "做不了")))
            if d.tool == "ask_user":
                question = str(a.get("question", "")) or "需要你说清楚一点。"
                if question in asked or len(asked) >= MAX_QUESTIONS:  # 问过了还问：不再追着问，这件事到这里
                    return {"note": f"这件事先放下了，还差：{question}"}
                asked.append(question)
                reply = self._wait_answer(run, question)
                if reply is None:
                    return {"note": question}
                steers.append(reply)
                done.append(f"问了用户「{question}」，用户回答：{reply}")
                continue
            if d.tool == "to_review":
                to, text = str(a.get("to", "")), str(a.get("text", ""))
                if not self._review:
                    return {"note": f"拟好了，发给 {to}：{text}（这里没有审核，这次不会发）"}
                opened = [x[3:] for x in done if x.startswith("打开 ") and "失败" not in x]
                item_id = self._review(app=opened[-1] if opened else "", to=to, draft=text,
                                       said=str(a.get("said", "")), why=str(a.get("why", "")), flow=str(a.get("flow", "")))
                return {"note": f"拟好了，放进了审核（第 {item_id} 条）：发给 {to}「{text}」。你在审核页点了才会发"}
            if d.tool == "reuse_flow":
                name, inputs = str(a.get("flow", "")), a.get("inputs") or {}
                filled = "，".join(f"{k}={v}" for k, v in inputs.items())
                step = self._begin(run, f"用现有流程「{name}」" + (f"（{filled}）" if filled else ""), d.think)
                backstage = self._library.backstage(name)
                if backstage:  # 助手自己建的：在虚拟屏里回放，不动你的鼠标键盘
                    flow_used, app = backstage
                    if driver is None:
                        display, driver = self._tools(held)
                        screen = self._show(run, held, stop, display, driver)
                    try:
                        driver.open(app)
                        place(driver, screen)
                        ready = True
                        status, detail = self._replay_backstage(run, screen, driver, flow_used, app, inputs, name)
                    except LiveError as e:
                        status, detail = "failed", str(e)
                    self._library.note_replay(flow_used, status in ("ok", "held", "ended"))
                    used_flow = flow_used if status in ("ok", "held") else used_flow
                else:
                    status, detail = self._library.run_flow(name, inputs, self._cancel)
                if status == "cancelled":
                    raise LiveCancelled
                if status == "held":
                    done.append(f"回放流程「{name}」走到发送前停下了，还没发。先看当前画面：发给的对象、要发的内容都是用户说的，"
                                "再自己按发送；对象不对就别发，从当前画面改到对的地方再发")
                    continue
                if status != "ok":
                    step.failed, step.think = True, detail
                    self._touch()
                    done.append(f"回放流程「{name}」到一半失败：{detail}。程序还开着，看当前画面接着做")
                    continue
                done.append(f"{replay_note(name, inputs)}：做完了" + (f"，读到：\n{planner.as_data(detail)}" if detail else ""))
                continue
            if d.tool == "create_flow":
                building, variables = str(a.get("name", "")), {k: str(v) for k, v in (a.get("inputs") or {}).items()}
                description = str(a.get("description", ""))
                self._begin(run, f"新建流程「{building}」", d.think)
                done.append(f"新建流程「{building}」")
                app = str(a.get("app", ""))
                if app and "://" not in app and driver is None:  # 省一次问模型：要操作哪个程序已经说了
                    driver, screen, ready = self._open_program(run, app, f"先打开{app}", done, held, stop, driver, screen, ready)
                continue
            if d.tool == "save_flow":
                step = self._begin(run, f"保存流程「{building}」", d.think)
                if not rec.steps or rec.mixed:  # 只是打开一下，或者跨了程序：没有能存的，不算失败
                    step.name = "这次操作了不止一个程序，不存流程" if rec.mixed else "这次只打开了程序，不用存流程"
                    self._touch()
                    done.append("没有存流程（不要说已保存）")
                    building = None
                    continue
                kept = self._worth_keeping(run, rec, variables, "；".join([run.text, *steers]), done)
                if not kept:
                    done.append("这次的步骤下次用不上，没有存流程（不要说已保存）")
                    building = None
                    continue
                try:
                    saved_flow = self._library.save_built(
                        building, rec.app, rec.geo, rec.reference, rec.anchor(driver), kept,
                        variables=tuple(v for v in variables if _uses(kept, v)), description=description)
                    done.append(f"保存流程「{building}」：存好了，用户在应用页能看到")
                except (LiveError, ValueError, OSError) as e:
                    step.failed, step.think = True, str(e)
                    self._touch()
                    done.append(f"保存流程「{building}」失败：{e}")
                building = None
                continue
            if d.tool == "open":
                target = str(a.get("target", ""))
                if "://" in target:  # 网址里写了 {搜索词} 这样的变量：填上这次的内容再开，不然搜的是这几个字本身
                    target = self._fill(target, variables)
                driver, screen, ready = self._open_program(run, target, d.think, done, held, stop, driver, screen, ready)
                if "://" in target and ready and "失败" not in done[-1]:
                    acted = True  # 打开网址就是这次做的事：画面上的搜索结果不是上次留下的
                continue
            if d.tool == "calc":
                try:
                    got = kit.calc(str(a.get("expr", "")), a.get("numbers"), str(a.get("op") or "sum"))
                    done.append(f"算：{a.get('expr') or a.get('op')} = {got}")
                except (ValueError, KeyError, SyntaxError, ZeroDivisionError, TypeError) as e:
                    done.append(f"算 失败：{e}")
                continue
            if d.tool == "wait_agent":
                done.append(self._wait_agent(run, a.get("timeout_ms")))
                continue
            if d.tool == "job_kill":
                done.append(self._job_kill(str(a.get("job", ""))))
                continue
            if driver is None or not ready:  # 没打开成功就没有窗口可操作
                done.append(f"{d.tool} 失败：还没有打开任何程序。上一个打不开就换一个，或者用 fail 说明")
                continue
            if d.tool == "play_game":
                done.append(self._start_game(run, d, driver, held.get("display")))
                acted = True
                continue
            if d.tool in ("grid", "route", "read_all", "wait_for", "walk"):
                done.append(self._kit(run, d, driver, viewed, rec if building else None))
                acted = True  # 真读过、走过了：画面上的不是上次留下的
                continue
            if d.tool == "find":
                text = str(a.get("text", ""))
                self._begin(run, f"找「{text}」", d.think)
                found = driver.find(text)
                done.append(f"找「{text}」：找到 {found} 项，排在当前画面最前面" if found
                            else f"找「{text}」：没找到，可能要滚动，或者不在这个窗口")
                continue
            if d.tool == "steps":  # 一次决定好几步，中间不再问模型：错了就停，把情况交回去
                planned = dict(seen)
                batch = a.get("list") or []  # 不限步数：失败、点了没反应、用户插话、急停都会停下
                for i, one in enumerate(batch):
                    if _submits(one, planned) and not self._inbox.empty():
                        done.append(HOLD_NOTE)
                        break
                    if made_up(one):
                        break
                    sub = _Sub(str(one.get("tool", "")), one.get("args") or {}, d.think,
                               i + 1 < len(batch) and _plain_key(one) and _plain_key(batch[i + 1]))
                    self._act(run, sub, driver, screen, variables, done, planned, rec if building else None)
                    if (done[-1].endswith(("（画面没有变化）", f"（{BLIND}）")) and sub.tool == "click") or "失败" in done[-1]:
                        break
                continue
            if made_up({"tool": d.tool, "args": a}):
                continue
            if d.think and d.tool not in ("finish", "fail"):
                thoughts.append(d.think[:THOUGHT_CHARS])
            singles = singles + 1 if d.tool in ("press_key", "click") else 0
            if singles == SINGLE_PRESSES:  # 只提醒一次：探路时一下一下按也是正常的
                done.append(BATCH_HINT)
            if _submits({"tool": d.tool, "args": a}, dict(seen)) and not self._inbox.empty():
                done.append(HOLD_NOTE)  # 发出去之前用户又说话了：先听他说，可能是要改内容
                continue
            self._act(run, d, driver, screen, variables, done, dict(seen), rec if building else None)
        raise LiveError(f"走了 {asked_times} 步还没做完", "这件事可能太复杂，拆小一点再试。")

    def _replay_backstage(self, run: Run, screen: Rect, driver: Driver, flow_id: str, app: str, inputs: dict,
                          name: str = "") -> tuple[str, str]:
        """在虚拟屏里回放存好的步骤，不用模型。每一步在思考链上照常显示，下面写着照哪个流程、第几步。"""
        try:
            all_labels = [self._fill(label, inputs) for label in self._library.labels(flow_id)]
        except LiveError as e:
            return "failed", str(e)
        labels, total = iter(all_labels), len(all_labels)
        current: dict = {"n": 0}

        def begin(action: str = "") -> Step:
            current["n"] += 1
            note = f"{REPLAY_MARK}{name or '存好的流程'}" + (f" · {current['n']}/{total}" if current["n"] <= total else "")
            current["step"] = self._begin(run, next(labels, "下一步"), note, action)
            return current["step"]

        def aim(x: float, y: float) -> float:
            return self._mark(begin("click"), screen, (x - 20, y - 20, 40, 40))

        def pressed() -> None:
            current["step"].hit = True
            self._touch()
            self._sleep(PRESS_GAP)

        def typing(ch: str) -> None:
            step = current.get("step")
            self._typed(begin() if step is None or step.action == "click" else step, ch)

        io = BackgroundIO(driver, aim, pressed, typing, sleep=self._sleep, on_key=lambda combo: begin())
        try:
            status, reason = self._library.replay(flow_id, inputs, io, _Gate(self._cancel, self._cancel_error))
        except LiveError as e:  # 回放对不上：交还模型，它看当前画面接着做
            return "failed", str(e)
        self._sleep(SETTLE)
        return status, reason

    def _settled(self, driver: Driver, seen: dict) -> bool:
        """等界面变：一变就返回（不死等），等满还没变返回 True。"""
        left = SETTLE
        while left > 0:
            now = dict(driver.elements())
            if now != seen:
                self._after = now
                return False
            self._sleep(SETTLE_POLL)
            left -= SETTLE_POLL
        now = dict(driver.elements())
        self._after = now
        return now == seen

    def _open_program(self, run: Run, target: str, think: str, done: list[str], held: dict, stop: threading.Event,
                      driver, screen, ready) -> tuple:
        step = self._begin(run, f"打开 {target}", think)
        try:
            if driver is None:
                display, driver = self._tools(held)  # 先记下：打开失败时下一步还能再开，收尾也关得到
                screen = self._show(run, held, stop, display, driver)
            try:
                driver.open(target)
            except LiveError as first:
                full = said_names(target, [run.text, *run.said])  # 用户说「练习扫雷」，模型只写了「扫雷」
                if not full or not str(first).startswith(NOT_FOUND):  # 找到了但开不了（已经开着等）：照实说，不换名字
                    raise
                target = full[0]
                driver.open(target)
                step.name = f"打开 {target}"
            place(driver, screen)
            ready = True
            self._touch()
            self._sleep(PRESS_GAP)
            done.append(f"打开 {target}")
        except LiveError as e:
            step.failed, step.think = True, str(e)  # 思考链上直接写为什么失败
            self._touch()
            done.append(f"打开 {target} 失败：{e}")
        return driver, screen, ready

    def _take_steers(self) -> list[str]:
        got = []
        while True:
            try:
                got.append(self._inbox.get_nowait())
            except queue.Empty:
                break
        if got:
            self._heard(len(got))
        return got

    def _heard(self, n: int) -> None:
        """插的话交给模型了：页面这时才说「已收到」。"""
        with self._lock:
            if self._run:
                self._run.heard += n
                for t in [t for t in self._run.talk if not t["heard"]][:n]:
                    t["heard"] = True
                self.version += 1

    def _wait_answer(self, run: Run, question: str) -> str | None:
        """问了用户：任务不结束，等他回答。等太久就算了（返回 None）。
        它还在想的时候你已经又说了一句（排着队的）：那就是回答，不让你对着问题干等到超时。"""
        with self._lock:
            early, self._queued = self._queued, []
            if early:
                for text, _ in early:
                    run.told += 1
                    run.heard += 1
                    run.talk.append({"you": text, "at": len(run.steps), "heard": True, "reply": "", "answer": True})
                self.version += 1
                return "\n".join(text for text, _ in early)
            run.status, run.note = "waiting", question
            self.version += 1
        deadline = time.monotonic() + ANSWER_WAIT
        reply = None
        while reply is None and time.monotonic() < deadline:
            self._check()
            try:
                reply = self._inbox.get(timeout=0.2)
            except queue.Empty:
                continue
        with self._lock:
            run.status, run.note = "running", ""
            if reply is not None:
                run.heard += 1
                for t in [t for t in run.talk if not t["heard"]][:1]:
                    t["heard"] = True
            self.version += 1
        return reply

    def _act(self, run: Run, d, driver: Driver, screen: Rect, variables: dict, done: list[str], planned: dict,
             rec: _Recording | None) -> None:
        """动手前再看一眼：模型决定时看到的那个控件变了，就不做，让它看新的画面重新决定。"""
        if d.tool == "press_key" and self._map is not None:  # 按方向键：程序记下走到了哪
            before = [t for _, t in driver.elements()]
            self._act_now(run, d, driver, screen, variables, done, planned, rec)
            self._map.pressed(str(d.args.get("key", "")), before, [t for _, t in driver.elements()])
            return
        self._act_now(run, d, driver, screen, variables, done, planned, rec)

    def _act_now(self, run: Run, d, driver: Driver, screen: Rect, variables: dict, done: list[str], planned: dict,
                 rec: _Recording | None) -> None:
        if getattr(d, "quick", False):  # 连按不看控件，也不等反应：这一串的最后一下才看结果
            self._tap(run, d, driver, done, rec)
            return
        now = dict(driver.elements())
        args, planned = relocated(d.args, planned, now)
        if args is not d.args:
            d = replace(d, args=args)
        moved = target_moved(d.args, planned, now)
        if moved:
            done.append(moved)
            self._touch()
            return
        self._agent_step(run, d, driver, screen, variables, done, now, rec)

    def _worth_keeping(self, run: Run, rec: _Recording, variables: dict, goal: str, done: list[str]) -> list[Recorded]:
        """只存做对了、下次还用得上的步骤：走错的、绕路的、只对这一次才对的都不要。"""
        steps = rec.fixed(variables)
        if not self._tidy or not steps:
            return steps
        step = self._begin(run, "整理这次的步骤", "只留下次还能用的，走错的不存")
        keep = self._tidy(goal, [s.label for s in steps], tuple(done))
        kept = [steps[i - 1] for i in keep or []]
        dropped = len(steps) - len(kept)
        step.name = ("这次的步骤下次用不上，不存流程" if not kept
                     else f"存 {len(kept)} 步，去掉 {dropped} 步" if dropped else f"这 {len(kept)} 步都存")
        self._touch()
        return kept

    def _start_game(self, run: Run, d, driver: Driver, display=None) -> str:
        """实时游戏（贪吃蛇这类，一格零点几秒）每一步都问模型来不及：交给游戏智能体在子进程里自己看画面、自己按键。
        这是后台任务：开了就返回编号，主循环接着接用户的话；打完往收件箱发完成通知。"""
        env = self._game() if self._game else None
        pid = driver.pid() if hasattr(driver, "pid") else None
        if env is None or not pid:
            return "play_game 失败：这里还不能把游戏交给游戏控制器（要在 macOS 上、设置里配好模型），只能自己一步步按键"
        if busy := self._running_jobs():
            return f"play_game 失败：{busy[0].id} 还在玩，用 wait_agent 等它，或者先 job_kill"
        rounds = max(1, min(int(d.args.get("rounds") or GAME_ROUNDS), GAME_ROUNDS_MAX))
        name = driver.app_name()
        step = self._begin(run, f"交给游戏控制器玩「{name}」（{rounds} 局）", d.think, "key")
        self._job_seq += 1
        job = Job(f"game{self._job_seq}", f"玩「{name}」，共 {rounds} 局", step)

        def work() -> None:
            try:
                job.result = self._play_game(run, driver, display, job, env, pid, name, rounds)
                job.status = "stopped" if job.stop.is_set() else "failed" if job.result.startswith("play_game 失败") else "done"
            except LiveCancelled:
                job.status, job.result = "stopped", "你点了停下"
            except Exception as e:  # noqa: BLE001 —— 后台线程：出错也要发完成通知，不能让模型一直等
                traceback.print_exc()
                job.status, job.result = "failed", f"游戏控制器出错了：{e}"
            finally:
                word = {"done": "打完了", "failed": "没玩成", "stopped": "停掉了"}.get(job.status, job.status)
                with self._lock:
                    self._notices.append(f"{job.id}（{job.title}）{word}：{job.result}")
                    self.version += 1

        job.thread = threading.Thread(target=work, daemon=True, name=job.id)
        with self._lock:
            self._jobs[job.id] = job
        job.thread.start()
        return (f"已在后台开始：任务 {job.id}，{job.title}。用 wait_agent 等它（用户插话、打完都会叫醒你）；"
                "用户要停或要做别的事，先 job_kill")

    def _running_jobs(self) -> list[Job]:
        with self._lock:
            return [j for j in self._jobs.values() if j.status == "running"]

    def _job_situation(self, done: list[str]) -> dict:
        """问模型时带上的后台任务：还在跑的（进度）、刚结束的（完成通知，也记进做过的事）。没有就不带。"""
        with self._lock:
            notices, self._notices = self._notices, []
        done.extend(notices)
        jobs = tuple(j.progress() for j in self._running_jobs())
        return {k: v for k, v in (("jobs", jobs), ("notices", tuple(notices))) if v}

    def _wait_agent(self, run: Run, timeout_ms) -> str:
        """等后台任务：用户插了话、有完成通知、点了停就回来，不反复问模型（只在这个进程里看）。"""
        try:
            ms = int(timeout_ms or WAIT_MS)
        except (TypeError, ValueError):
            ms = WAIT_MS
        began = time.monotonic()
        end = began + min(max(ms, 1000), WAIT_MAX_MS) / 1000
        self._phase(run, "act")  # 页面上：后台任务那一步在做
        while time.monotonic() < end:
            self._check()
            with self._lock:
                noticed = bool(self._notices)
            if noticed:
                return "后台任务有了结果（看完成通知）"
            if not self._inbox.empty():
                return "用户说话了"
            if not self._running_jobs():
                return "没有在跑的后台任务了"
            self._sleep(0.2)
        jobs = "；".join(j.progress() for j in self._running_jobs())
        return f"等了 {round(time.monotonic() - began)} 秒，还在跑：{jobs}"

    def _job_kill(self, job_id: str) -> str:
        job = self._jobs.get(job_id.strip())
        if job is None or job.status != "running":
            return f"job_kill 失败：没有在跑的任务 {job_id}"
        job.stop.set()
        if job.thread is not None:
            job.thread.join(5)
        return f"已停掉 {job.id}（{job.title}）"

    def _stop_jobs(self) -> None:
        for job in self._running_jobs():
            job.stop.set()
            if job.thread is not None:
                job.thread.join(5)

    def _play_game(self, run: Run, driver: Driver, display, job: Job, env: dict, pid: int, name: str, rounds: int) -> str:
        """后台线程里：开游戏控制器子进程，读它的输出更新那一步（字幕、局数、分数），停下就结束整个进程组。"""
        step = job.step
        env = {**env, "CW_GAME_PID": str(pid)}
        rect = driver.frame()
        sharing = display is not None and rect is not None and hasattr(display, "share")
        if sharing:  # 虚拟屏只有本进程录得到：直播的画面原样分一份给它，它不自己录
            env["CW_FRAMES"] = display.share(rect)
        proc = subprocess.Popen([sys.executable, *GAME_CMD, name, str(rounds)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                env={**os.environ, **env}, start_new_session=True)
        moved_at = time.monotonic()
        lines: queue.Queue[str | None] = queue.Queue()

        def pump() -> None:
            for line in proc.stdout:
                lines.put(line.rstrip("\n"))
            lines.put(None)

        threading.Thread(target=pump, daemon=True, name="game-out").start()
        scores = job.scores  # 每局得分：模型问进度时照这个答
        told, last = "", ""
        try:
            while True:
                self._check()
                if job.stop.is_set():  # job_kill
                    break
                if sharing and time.monotonic() - moved_at > 1:  # 窗口挪了：分出去的那一块跟着挪
                    moved_at = time.monotonic()
                    if (now := driver.frame()) is not None:
                        display.move_share(now)
                try:
                    line = lines.get(timeout=0.2)
                except queue.Empty:
                    continue
                if line is None:
                    break
                if not line.startswith(GAME_EVENT):  # 调试日志：只留着出错时说明，不上页面
                    if line.strip():
                        last = line.strip()
                    continue
                try:
                    ev = json.loads(line[len(GAME_EVENT):])
                except ValueError:
                    continue
                if ev.get("say"):  # 控制器翻成大白话的那句：字幕和步骤里的「想」
                    step.think = str(ev["say"])[:200]
                    step.moment, step.short = str(ev.get("moment") or ""), str(ev.get("short") or "")[:200]
                    step.facts = {k: str(ev[k])[:40] for k in ("what", "verb", "d", "score", "n") if k in ev}
                    self._touch()
                elif "doing" in ev:  # 在等模型：页面这一步显示「思考中」，答完换回来
                    step.doing = str(ev["doing"] or "")
                    self._touch()
                elif "start" in ev:  # 新的一局开始：分数等这局打完再写
                    job.playing = int(ev["start"])
                    step.name = f"玩「{name}」：第 {int(ev['start'])} 局"
                    self._touch()
                elif "round" in ev:
                    scores.append(int(ev.get("score") or 0))
                    step.name = f"玩「{name}」：第 {len(scores)} 局得了 {scores[-1]} 分"
                    self._touch()
                elif ev.get("tell"):
                    told = str(ev["tell"])
        finally:
            # 它开的学世界模型的子进程和它同一个进程组：控制器正常玩完自己退出了，那个子进程还在一直问模型，
            # 占着本地模型让助手下一句排队。所以不管它退没退，整组都结束
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGTERM)
            if proc.poll() is None:
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    with suppress(ProcessLookupError, PermissionError):
                        os.killpg(proc.pid, signal.SIGKILL)
            if sharing:  # 它停了再收回画面
                display.unshare()
            step.doing = ""
        self._touch()
        got = f"游戏控制器玩了 {len(scores)} 局，每局得分：{'、'.join(map(str, scores))}" if scores else "游戏控制器没玩完一局"
        if job.stop.is_set():
            return f"中途停掉了，{got}" + (f"。它说：{told}" if told else "")
        if not scores and not told:
            step.failed = True
            return f"play_game 失败：游戏控制器没玩起来（{last or '没有输出'}）。可以自己一步步按键试试，或者用 fail 说明"
        return got + (f"。它说：{told}" if told else "") + "。照实告诉用户玩得怎么样"

    def _kit(self, run: Run, d, driver: Driver, viewed: dict, rec) -> str:
        """程序替模型做的事：一口气做完，只回几个字。"""
        a = d.args
        if d.tool in ("grid", "route"):
            grid = kit.parse_grid(t for _, t in driver.elements())
            if not grid:
                return f"{d.tool} 失败：画面上没有格子地图（「第 N 行：…」，或者一行行一样长的字符）"
            if d.tool == "grid":
                found = {str(x): kit.find(grid, str(x)) for x in (a.get("find") or [])}
                where = "；".join(f"{k} 在 {'、'.join(f'第{r}行第{c}列' for r, c in v) or '没有'}" for k, v in found.items())
                return f"地图 {len(grid)} 行：{where}"
            me, to = str(a.get("me") or "头"), str(a.get("to") or "")
            mine = kit.find(grid, me)
            if len(mine) != 1:  # route 是让「一个」角色走过去；合成数字这类整盘一起动的游戏用不上
                return (f"route 失败：画面上「{me}」有 {len(mine)} 个，route 只能让唯一的一个角色走到目标。"
                        "整盘一起移动的游戏（方块一起滑）不能用 route，自己看局面决定按哪个方向")
            keys = kit.route(grid, me, to, [str(x) for x in a.get("avoid") or []])
            if keys is None:
                return f"route 失败：从「{me}」走不到「{to}」（被挡住了，或者画面上没有）"
            step = self._begin(run, f"走到「{to}」（{len(keys)} 步）", d.think, "key")
            for i, key in enumerate(keys):
                self._check()
                if i + 1 < len(keys):
                    driver.tap(key)
                    self._keyed(step, key)
                    self._sleep(KEY_GAP)
                else:
                    driver.press_key(key)
                    self._keyed(step, key)
            self._touch()
            if rec is not None:
                shot = rec.steps[-1].shot if rec.steps else rec.before(driver)
                if shot is not None:
                    rec.steps.extend(Recorded(f"按 {k}", shot, key=k.casefold()) for k in keys)
            return (f"走到「{to}」：按了 {' '.join(keys)}（{len(keys)} 步）。"
                    "还要去地图上别的地方，接着用 route 就行，不用自己数格子按方向键")
        if d.tool == "walk":
            return self._walk(run, d, driver, rec)
        if d.tool == "wait_for":
            text, left = str(a.get("text", "")), min(float(a.get("seconds") or 30), 60.0)
            self._begin(run, f"等「{text}」出现", d.think)
            began = time.monotonic()
            while time.monotonic() - began < left:
                self._check()
                if any(text in t for _, t in driver.elements()):
                    return f"等到「{text}」了（{time.monotonic() - began:.0f} 秒）"
                self._sleep(WAIT_POLL)
            return f"等了 {left:.0f} 秒还没出现「{text}」"
        return self._read_all(run, d, driver, viewed)

    def _walk(self, run: Run, d, driver: Driver, rec) -> str:
        """一直往一个方向走，或沿走过的路回到某一格：每按一下看一眼，到了该做决定的地方就停，不问模型。"""
        a, m = d.args, self._map
        texts = [t for _, t in driver.elements()]
        if m is not None and not m.on:
            m.look(texts)
        to = str(a.get("to") or "").replace("(", "").replace(")", "").replace("，", ",").strip()
        way = str(a.get("dir") or "").strip()[:1]
        if (to or way) and (m is None or not m.on):
            if kit.parse_grid(texts):  # 整张地图就在画面上：该用的是寻路，别让它自己数格子按方向键
                return ("walk 失败：walk 是给看不到全图、只知道面朝哪边的迷宫用的。这张地图整张都在画面上："
                        "用 grid 看清各自在哪，再用 route 一次走到目标")
            return "walk 失败：画面上没有朝向（面朝东这类字），程序记不了地图，to / dir 用不了；用 key、turn 走"
        if way and way not in walking.HEADS:
            return f"walk 失败：dir 只能是 东 / 南 / 西 / 北，实际是「{a.get('dir')}」"
        back: list[str] = []
        if to and not re.fullmatch(r"-?\d+\s*,\s*-?\d+", to):  # 写的是看到过的东西：走到它跟前进去
            got = walking.keys_to_thing(m, to)
            if got is None:
                return f"walk 失败：地图上没记着「{to}」在哪，或者沿走过的路到不了它跟前"
            back, way, to = got[0], "", f"{got[1][0]},{got[1][1]}"
        elif to:
            try:
                goal = tuple(int(x) for x in to.split(","))
            except ValueError:
                return f"walk 失败：to 要写格子，如 \"2,3\"，实际是「{to}」"
            keys = walking.keys_to(m, goal) if len(goal) == 2 else None
            if keys is None:
                return f"walk 失败：沿走过的路到不了 ({to})；只能回到去过的格子"
            back = keys
        head = m.head if m is not None else None
        if back and m is not None:  # 走回去以后的朝向：最后一段路的方向
            head = _head_after(m, back)
        turn = walking.turn_keys(head, walking.HEADS.index(way)) if way and head is not None else (
            [str(a["turn"])] if a.get("turn") else [])
        times = max(1, min(int(a.get("max") or walking.MAX_WALK), walking.MAX_WALK))
        if to and not way:
            planned_keys, label = back, f"走回 ({to})"
        else:
            key = str(a.get("key") or "Up")
            planned_keys = back + turn + [key] * times
            label = (f"走回 ({to}) 再" if to else "") + (f"往{way}走" if way else f"往前走（{key}）")
        turning = len(back) + len(turn)
        step = self._begin(run, label, d.think, "key")
        pressed, why = [], ""
        if not planned_keys:
            return f"walk：已经在 ({to}) 了，不用走；接着用 dir 写要往哪个方向走"
        for i, k in enumerate(planned_keys):
            self._check()
            before = texts
            driver.press_key(k)
            self._keyed(step, k)
            seen = dict(driver.elements())
            self._settled(driver, dict(zip(range(len(before)), before)) if False else seen)
            texts = [t for _, t in driver.elements()]
            if m is not None:
                m.pressed(k, before, texts)
            pressed.append(k)
            if i < turning:  # 先转向、或沿着走过的路回去：中途不停
                if list(texts) == list(before) and k.casefold() in walking.FORWARD:
                    why = "画面没有变化，走不动了"
                    break
                continue
            why = walking.worth_stopping(before, texts)
            if why:
                break
        self._touch()
        if rec is not None:
            shot = rec.steps[-1].shot if rec.steps else rec.before(driver)
            if shot is not None:
                rec.steps.extend(Recorded(f"按 {k}", shot, key=k.casefold()) for k in pressed)
        ahead = sum(1 for k in pressed if k.casefold() in walking.FORWARD)
        step.name = f"{label}：按了 {len(pressed)} 下"
        where = f"；现在 {m.summary().split('：', 1)[1].split('；')[0]}" if m is not None and m.on else ""
        return (f"walk：按了 {' '.join(pressed)}（前进 {ahead} 下）"
                + (f"，停下：{why}" if why else ("，到了" if to else "，按满了还没遇到岔路")) + where)

    def _read_all(self, run: Run, d, driver: Driver, viewed: dict) -> str:
        """一直往下读到头：先点开这一屏的「展开」「更多回复」「下一页」，没有了就滚一屏，滚不动又没有可点的就是到头了。"""
        direction = "up" if str(d.args.get("direction", "")).casefold() == "up" else "down"
        target = str(d.args.get("target", "")) or None
        step = self._begin(run, "从头读到尾", d.think, "scroll")
        if self._read_text is not None and (d.args.get("picture") or blind(driver.elements())):
            return self._read_long(driver, viewed, direction, target, step)
        opened: set[str] = set()
        items: dict[str, None] = {}  # 读到的每一条（同一条的字连成一行）：总数照这个数
        screens: list[list[str]] = []  # 每一屏读到的，按翻的先后
        stalls = 0
        for _ in range(READ_ALL_MAX):
            self._check()
            seen = dict(driver.elements())
            got = _entries(seen, getattr(driver, "groups", dict)())
            remember_viewed(viewed, got)
            screens.append([t for _, t in got])
            items.update((t.strip(), None) for _, t in got if t.strip() and not _FOLD.search(t))
            fold = next((r for r, t in seen.items() if _FOLD.search(t) and not _NOT_FOLD.search(t)
                         and f"{r}{t}" not in opened), None)
            if fold:
                opened.add(f"{fold}{seen[fold]}")
                try:
                    driver.click(fold)
                except LiveError:
                    continue
                self._settled(driver, seen)
                continue
            ref = next((r for r, t in seen.items() if target in (r, t)), None) if target else None
            driver.scroll(direction, 5, ref)
            if self._settled(driver, seen):
                stalls += 1
                if stalls >= 2:  # 滚了两次都不动：到头了
                    break
            else:
                stalls = 0
        else:
            step.think = "读了很多还没到头"
            self._touch()
            return f"滚动读全部：读了 {READ_ALL_MAX} 次还没到头，内容可能一直加载不完。看过的内容见上面"
        last = dict(driver.elements())
        got = _entries(last, getattr(driver, "groups", dict)())
        screens.append([t for _, t in got])
        items.update((t.strip(), None) for _, t in got if t.strip() and not _FOLD.search(t))
        page = list(dict.fromkeys(t for one in (reversed(screens) if direction == "up" else screens) for t in one))
        keep_in_order(viewed, page)
        self._touch()
        return (f"滚动读全部（{END_MARK}，点开了 {len(opened)} 处折叠，{COUNT_NOTE.format(n=len(items))}）："
                f"看过的内容都在「这件事里看过的内容」里（按页面从上到下排），照着回答{both_ends(page)}")

    def _read_long(self, driver: Driver, viewed: dict, direction: str, target: str | None, step: Step) -> str:
        """控件里读不到字的：一屏一屏滚着截图，拼成一张长图，再一次认完。中间不问模型。"""
        long = Long(down=direction == "down")
        long.add(self._still(driver))
        seen = dict(driver.elements())
        ref = next((r for r, t in seen.items() if target in (r, t)), None) if target else None
        stalls, ended = 0, False
        for _ in range(LONG_MAX):
            self._check()
            driver.scroll(direction, 5, ref)
            if long.add(self._still(driver)):
                stalls = 0
                continue
            stalls += 1
            if stalls >= 2:  # 滚了两次都没有新内容：到头了
                ended = True
                break
        step.name = "截长图读到尾"
        text = self._read_text(long.image())
        lines = [x.strip() for x in text.splitlines() if x.strip()]
        keep_in_order(viewed, lines)
        self._touch()
        if not lines:
            return "截长图读全部：什么字也没认出来。可能这一块是图片或视频，换个地方看，或者照实说读不到"
        gaps = f"，有 {long.gaps} 处没接上，那里可能漏了或重了几行" if long.gaps else ""
        if long.unsure:  # 一样的内容刷了好几屏：从画面上分不出滚了多少
            gaps += f"，有 {long.unsure} 处内容重复、接得拿不准，一共多少条可能不准（内容本身没漏）"
        if not ended:
            return (f"截长图读全部：滚了 {LONG_MAX} 屏还没到头，先读到这里（{COUNT_NOTE.format(n=len(lines))}{gaps}）。"
                    "读到的在「这件事里看过的内容」里；回答时照实说只看了前面这些")
        return (f"截长图读全部（{END_MARK}，{COUNT_NOTE.format(n=len(lines))}{gaps}）："
                f"看过的内容都在「这件事里看过的内容」里（按页面从上到下排），照着回答{both_ends(lines)}。"
                "字是从画面上认出来的，数字、人名拿不准就照实说")

    def _still(self, driver: Driver) -> np.ndarray:
        """等画面停下来再截：连着两张一样才算（刚滚完还在动、图片还在加载）。等满了就用最后一张。"""
        shot = driver.capture()
        left = LONG_STILL
        while left > 0:
            self._sleep(SETTLE_POLL)
            left -= SETTLE_POLL
            again = driver.capture()
            if again.shape == shot.shape and np.array_equal(again, shot):
                return again
            shot = again
        return shot

    def _tap(self, run: Run, d, driver: Driver, done: list[str], rec: _Recording | None) -> None:
        key = str(d.args.get("key", ""))
        step = self._begin(run, f"按 {key}", d.think, "key")
        self._check()
        try:
            driver.tap(key)
        except LiveError as e:
            step.failed, step.think = True, str(e)
            self._touch()
            done.append(f"按 {key} 失败：{e}")
            return
        step.hit = True
        self._touch()
        self._sleep(KEY_GAP)
        done.append(f"按 {key}")
        if rec:  # 按键回放不靠画面认位置，不用为它再截一张
            shot = rec.steps[-1].shot if rec.steps else rec.before(driver)
            if shot is not None:
                rec.steps.append(Recorded(step.name, shot, key=key.casefold()))

    def _agent_step(self, run: Run, d, driver: Driver, screen: Rect, variables: dict, done: list[str], seen: dict,
                    rec: _Recording | None = None) -> None:
        a = d.args
        if d.tool == "click":
            ref = str(a.get("target", ""))
            ref = next((r for r, t in seen.items() if ref in (r, t)), ref)
            label = unmark(seen.get(ref, ref)).rstrip("：")
            label = label.split("：")[0] if label.startswith("输入框") else label  # 框里的字每次不同，不进步骤名
            button, count, hold = str(a.get("button") or "left"), int(a.get("count") or 1), float(a.get("hold") or 0)
            mods = tuple(str(m) for m in a.get("modifiers") or ())
            verb = "+".join(mods) + "+" if mods else ""
            verb += "长按" if hold else "右键点" if button == "right" else "双击" if count == 2 else "点"
            step = self._begin(run, f"{verb}「{label}」", d.think, "click")
            what = f"{'点击' if verb == '点' else verb} {ref}（{label}）"
        elif d.tool in ("hover", "drag"):
            ref = str(a.get("target", ""))
            ref = next((r for r, t in seen.items() if ref in (r, t)), ref)
            to = next((r for r, t in seen.items() if str(a.get("to", "")) in (r, t)), str(a.get("to", "")))
            label = seen.get(ref, ref)
            name = f"把鼠标停在「{label}」" if d.tool == "hover" else f"拖动「{label}」到「{seen.get(to, to)}」"
            step = self._begin(run, name, d.think)
            what = f"{'悬停' if d.tool == 'hover' else '拖动'} {ref}（{label}）"
        elif d.tool == "type":
            text = str(a.get("text", ""))
            if isinstance(a.get("inputs"), dict):  # 用户中途改了内容：变量换成新的（一次连做几步时也一样）
                variables.update({k: str(v) for k, v in a["inputs"].items() if k in variables})
            step = self._begin(run, f"输入 {self._fill(text, variables)}", d.think)
            what = f"输入 {text}"
        elif d.tool == "read":
            step = self._begin(run, "读画面上的字", d.think)
            if self._read_text is None:
                step.failed, step.think = True, "这里读不了字"
                done.append("读画面失败：这里读不了字")
                return
            shot = driver.capture()
            text = self._read_text(shot)
            done.append(f"读画面上的字，读到：\n{planner.as_data(text[:READ_MAX])}" if text else "读画面上的字，什么也没读到")
            if rec:
                rec.before(driver)
                rec.gesture(step.name, shot, "read", None)
            self._touch()
            return
        elif d.tool == "press_key":
            step = self._begin(run, f"按 {a.get('key', '')}", d.think, "key")
            what = f"按 {a.get('key', '')}"
        elif d.tool == "scroll":
            step = self._begin(run, "滚动", d.think, "scroll")
            what = f"滚动 {a.get('direction', '')}"
        else:  # wait
            step = self._begin(run, "等一下", d.think)
            seconds = min(float(a.get("seconds") or 1), WAIT_MAX)
            self._sleep(seconds)
            done.append("等了一下")
            if rec:
                rec.waits(step.name, seconds)
            return
        shot = rec.before(driver) if rec else None
        try:
            if d.tool == "click":
                driver_rect = driver.rect(ref)
                self._sleep(self._mark(step, screen, driver_rect))
                self._check()
                if button == "left" and count == 1 and not hold and not mods:
                    driver.click(ref)
                else:
                    driver.click_with(ref, button, count, hold, mods)
                step.hit = True
            elif d.tool in ("hover", "drag"):
                driver_rect, to_rect = driver.rect(ref), driver.rect(to)
                self._sleep(self._mark(step, screen, driver_rect))
                self._check()
                if d.tool == "hover":
                    driver.hover(ref)
                    self._sleep(1.0)  # 等提示、菜单出来
                else:
                    driver.drag(ref, to)
            elif d.tool == "type":
                filled = self._fill(text, variables)
                gap = min(TYPE_GAP, TYPE_MAX / max(len(filled), 1))
                for ch in filled:
                    self._check()
                    driver.type_char(ch)
                    self._typed(step, ch)
                    self._sleep(gap)
                wrong = driver.read_back(filled)
                if wrong is not None:
                    raise LiveError(f"框里现在是「{wrong}」，和要输入的对不上")
            elif d.tool == "press_key":
                driver.press_key(str(a.get("key", "")))
                step.hit = True
            else:
                target = str(a.get("target", "")) or None
                target = next((r for r, t in seen.items() if target in (r, t)), None) if target else None
                driver_rect = driver.rect(target) if target else None
                driver.scroll(str(a.get("direction", "down")), int(a.get("amount") or 5), target)
                step.hit = True
        except LiveError as e:
            step.failed, step.think = True, str(e)
            self._touch()
            done.append(f"{what} 失败：{e}")
            return
        self._touch()
        gone = getattr(driver, "gone", lambda: False)
        if gone():
            done.append(f"{what}：{QUIT_NOTE}")
            return
        same = self._settled(driver, seen)
        if gone():  # 有的程序过一会儿才退出
            done.append(f"{what}：{QUIT_NOTE}")
            return
        if same and d.tool == "scroll":  # 滚不动了：这个方向的内容到头了，不是没按上
            done.append(f"{what}（{END_MARK}：再往这边滚也不会有新内容）")
        elif same and not seen:  # 前后两次都读不到控件：看不出变没变，照实说（不然模型以为没按上，会重来）
            done.append(f"{what}（{BLIND}）")
        elif same and d.tool == "click" and _RESET.fullmatch(label.strip()):
            done.append(f"{what}（{ALREADY_CLEAR}）")
        else:
            done.append(f"{what}（画面没有变化）" if same else what + new_texts(seen, getattr(self, "_after", {})))
        # 没起作用的不录：回放时不该再做一遍。提交一类的按钮例外：成功了常常没有提示，不录它流程就少了最要紧的一步
        if rec and shot is not None and (not same or (d.tool == "click" and _SUBMIT_LIKE.search(label or ""))):
            if d.tool == "click" and (button != "left" or count != 1 or hold or mods):
                rec.gesture(step.name, shot, "click", driver_rect, button=button, count=count, hold=hold, modifiers=list(mods))
            elif d.tool in ("hover", "drag"):
                rec.gesture(step.name, shot, d.tool, driver_rect, to_rect if d.tool == "drag" else None)
            elif d.tool == "scroll":
                rec.gesture(step.name, shot, "scroll", driver_rect, direction=str(a.get("direction", "down")),
                            amount=int(a.get("amount") or 5))
            elif d.tool == "click":
                # 输入框按位置点：里面的字每次都不一样，一大块空白按图也认不出来
                rec.click(step.name, shot, driver_rect, by_image=not label.startswith("输入框"))
            elif d.tool == "type":
                rec.steps.append(Recorded(f"输入 {text}", shot, text=text))
            elif d.tool == "press_key":
                rec.steps.append(Recorded(step.name, shot, key=str(a.get("key", "")).casefold()))

    @staticmethod
    def _fill(text: str, variables: dict) -> str:
        for k, v in variables.items():
            text = text.replace(f"{{{k}}}", v)
        return text

    def _keyed(self, step: Step, key: str) -> None:
        with self._lock:
            step.keys.append(key)
            self.version += 1

    def _typed(self, step: Step, ch: str) -> None:
        with self._lock:
            step.typed += ch
            self.version += 1

    def _mark(self, step: Step, screen: Rect, r: Rect | None) -> float:
        """标出这一步要去的地方；开着「显示操作效果」时算好光标游过去的路线一起交给页面。返回到位前要等几秒。"""
        if r is None:
            return 0.0
        sx, sy, sw, sh = screen
        wait, keys = MOVE_TIME, None
        if self._motion():
            here = (r[0] - sx + r[2] / 2, r[1] - sy + r[3] / 2)
            g = self._glider
            if g is None or g.bounds != (0.0, 0.0, float(sw), float(sh)):
                g = self._glider = glide.Glider((0.0, 0.0, float(sw), float(sh)))
            if g.pos is None:  # 刚出现：从目标左下一点游进来
                m = glide.MARGIN
                g.pos = (min(max(here[0] - sw * 0.04, m), sw - m), min(max(here[1] + sh * 0.05, m), sh - m))
            route = g.to(here)
            keys = [(x / sw, y / sh, round(t, 3)) for x, y, t in route.keyframes(GLIDE_KEYS)]
            wait = route.duration
        with self._lock:
            step.box = ((r[0] - sx) / sw, (r[1] - sy) / sh, r[2] / sw, r[3] / sh)
            step.at = (step.box[0] + step.box[2] / 2, step.box[1] + step.box[3] / 2)
            step.glide = keys
            self.version += 1
        return wait

    def _open(self, run: Run, screen: Rect, target: Target) -> None:
        sx, sy, sw, sh = screen
        self._begin(run, "打开计算器", "先把计算器打开")
        target.open()
        step = self._begin(run, "放到虚拟屏", "搬到直播这块屏幕上，不占你的屏幕")
        win = target.move_to(sx + sw * 0.4, sy + sh * 0.2)
        with self._lock:
            step.at = ((win[0] - sx + win[2] / 2) / sw, (win[1] - sy + 14) / sh)
            self.version += 1
        self._sleep(PRESS_GAP)

    def _verify(self, run: Run, screen: Rect, target: Target, parts: tuple[str, str, str]) -> str:
        step = self._begin(run, "读取结果", "从屏幕上读出结果，确认算对了")
        shown, where = target.read()
        self._mark(step, screen, where)
        self._sleep(PRESS_GAP)
        if not same_number(shown, expected(*parts)):  # 只看屏幕真的显示了什么
            raise LiveError(f"按完了，但屏幕上显示的是「{shown or '空'}」，算得不对", "计算器可能没收到按键。再试一次。")
        return shown

    def _build(self, run: Run, screen: Rect, target: Target, parts: tuple[str, str, str]) -> dict:
        """没有能复用的：边做边录，确认算对了才保存。算式是变量，下次换内容就能复用。"""
        self._begin(run, f"新建流程「{FLOW_NAME}」", "接下来的每一步都录下来；算式会变，存成变量")
        self._open(run, screen, target)
        geo = target.geometry()
        reference = target.capture()
        scale = reference.shape[1] / geo.width
        x, y, w, h = target.locate("7")  # 页面锚点：数字键一直在、不会变
        anchor = (x - geo.x, y - geo.y, w, h)

        def press(label: str, key: str, think: str) -> Recorded:
            step = self._begin(run, label, think, "click")
            rx, ry, rw, rh = target.locate(key)
            self._sleep(self._mark(step, screen, (rx, ry, rw, rh)))
            self._check()
            shot = target.capture()
            lx, ly = rx - geo.x, ry - geo.y
            crop = shot[round(ly * scale):round((ly + rh) * scale), round(lx * scale):round((lx + rw) * scale)].copy()
            target.press(key)
            step.hit = True
            self._touch()
            self._sleep(PRESS_GAP)
            return Recorded(label, shot, (lx, ly, rw, rh), crop)

        recorded = [press("按 AC", "全部清除", "先清空，免得接着上次的算")]
        expr = "".join(parts)
        typing = self._begin(run, f"输入 {expr}", f"这是变化的部分，存成 {{{VARIABLE}}}")
        shot = target.capture()
        for ch in expr:
            self._check()
            target.type_char(ch)
            self._typed(typing, ch)
            self._sleep(TYPE_GAP)
        recorded.append(Recorded(f"输入 {{{VARIABLE}}}", shot, text=f"{{{VARIABLE}}}"))
        recorded.append(press("按 =", "等于", "按等号出结果"))
        shown = self._verify(run, screen, target, parts)
        self._begin(run, "保存流程", "算对了才保存，下次填上算式就能复用")
        flow_id = self._library.save_built(FLOW_NAME, target.app_name(), geo, reference, anchor, recorded)
        return {"result": shown, "flow_id": flow_id,
                "note": f"算出来是 {shown}。流程已保存，下次填上新的算式直接回放，不用再让模型操作。"}

    def _reuse(self, run: Run, screen: Rect, target: Target, flow_id: str, parts: tuple[str, str, str]) -> dict:
        """有能复用的：填上变量，回放存下来的步骤，不需要模型。"""
        expr = "".join(parts)
        all_labels = [label.replace(f"{{{VARIABLE}}}", expr) for label in self._library.labels(flow_id)]
        labels, total = iter(all_labels), len(all_labels)
        self._open(run, screen, target)
        current: dict = {"n": 0}

        def begin(action: str) -> Step:
            current["n"] += 1
            note = f"{REPLAY_MARK}{FLOW_NAME}" + (f" · {current['n']}/{total}" if current["n"] <= total else "")
            step = self._begin(run, next(labels, "下一步"), note, action)
            current["step"] = step
            return step

        def aim(x: float, y: float) -> float:
            return self._mark(begin("click"), screen, (x - 20, y - 20, 40, 40))

        def pressed() -> None:
            current["step"].hit = True
            self._touch()
            self._sleep(PRESS_GAP)

        def typing(ch: str) -> None:
            step = current.get("step")
            if step is None or step.action == "click":  # 一步里打很多字，只记一次
                step = begin("")
            self._typed(step, ch)

        io = BackgroundIO(target, aim, pressed, typing, sleep=self._sleep)
        status, reason = self._library.replay(flow_id, {VARIABLE: expr}, io, _Gate(self._cancel, self._cancel_error))
        if status == "cancelled":
            raise LiveCancelled
        if status != "ok":
            raise LiveError(f"回放没成功：{reason}", "打开这个流程看看哪一步出了问题。")
        shown = self._verify(run, screen, target, parts)
        return {"result": shown, "flow_id": flow_id,
                "note": f"算出来是 {shown}。复用了流程「{FLOW_NAME}」，只填了算式，没有用模型。"}
