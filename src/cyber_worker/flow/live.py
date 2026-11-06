"""助手的任务：先找能复用的流程，有就填上变量直接回放，没有才新建、边做边录、保存。全程在虚拟屏里，页面看直播。

流程 = 固定的步骤 + 会变的 {变量}。存下来的步骤就是回放时真正执行的步骤，编辑器里看到的也是它们。

这里不碰任何平台接口：虚拟屏、被操作的程序由外面传进来（macOS 的实现在 io/mac_live.py），
流程库也由外面传进来（studio/library.py）。还没接模型，所以现在只会用计算器做算术；
接上模型后，换掉「看懂指令」和「新建时怎么操作」，找流程、录步骤、回放这条路不变。
"""

from __future__ import annotations

import queue
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, DivisionByZero, InvalidOperation
from typing import Protocol

import numpy as np

from cyber_worker.engine.lessons import worth_learning
from cyber_worker.flow import kit
from cyber_worker.flow import walk as walking
from cyber_worker.flow.io.base import CalibrationError, WindowGeometry
from cyber_worker.flow.vision.auto_anchor import pick_stable_region
from cyber_worker.flow.vision.template import find_all

Rect = tuple[float, float, float, float]  # 屏幕坐标（点）：x, y, 宽, 高

FLOW_NAME = "计算器算术"
FRAME_GAP = 1 / 25  # 两帧之间至少隔多久
MOVE_TIME = 0.12  # 先告诉页面目标在哪，光标滑过去这么久，到位了才真的按
PRESS_GAP = 0.15  # 按完一下留点时间，看得清
TYPE_GAP = 0.06  # 打字时两个字符之间
TYPE_MAX = 1.5  # 一段字的打字动画最多这么久：再长就打快点，只是看着，不影响对错
LINGER = 0.5  # 做完以后虚拟屏再留多久，让最后一帧是结果
NOT_PLAIN = {"enter", "return", "回车", "esc", "escape"}
QUIT_NOTE = "做完程序就退出了，多半是这一下让它关的。画面看不到了，不要再点，按这件事本来会怎样判断做没做成"
_FOLD = re.compile(r"展开|点击查看|查看更多|更多回复|条回复|加载更多|下一页")
_NOT_FOLD = re.compile(r"收起|上一页")
READ_ALL_MAX = 120  # 读全部最多做多少下（点开 + 滚动）
WAIT_POLL = 0.3
_SUBMIT_LIKE = re.compile(r"发送|发布|发表|提交|注册|报名|领取|保存|好友|下单|确定|确认|send|submit", re.I)
THOUGHTS, THOUGHT_CHARS = 3, 240  # 带给下一步的前几步判断：几条、每条多长
SINGLE_PRESSES = 4  # 连着单按这么多下（多是游戏），提醒一次可以一次规划几步
BATCH_HINT = ("已经一下一下做了好几次。规则清楚、接下来几步都确定时（前面的路看得到、推出了好几个安全的格子），"
              "用 steps 一次连着做完，做到下一个要重新判断的地方为止；看不清才一步一步试")
HOLD_NOTE = "要发出去之前，用户又说了话：这一步先没做。先看用户补充的话，按新的要求重新决定"
END_MARK = "到头了"  # 滚不动时告诉模型的话；planner 认这个字
COUNT_NOTE = "一共读到 {n} 段（同一条的字算一段，标题、按钮也算）"
_COUNTED = re.compile(r"一共读到 (\d+) 段")
_TOTAL = re.compile(r"(?:一共|总共|共计|共有|全部|所有|共)\s*(\d+)\s*(?:条|个|篇|则|楼)")
HISTORY = 6  # 记住最近几轮对话，「再来一个」才听得懂
AGENT_STEPS = 60  # 模型一次任务最多问几次：读长评论要翻很多次；原地打转由 _Stuck 拦
VIEWED_MAX = 12000  # 看过的内容最多留多少字给模型
# 卡住了先提醒（换路、问用户、交出已有的），阶梯最后一级才叫停
SAME_LADDER = (3, 6, 9)  # 同一个动作连着几次
NO_CHANGE_LADDER = (3, 6, 9)  # 连着几步画面没变
FAIL_LADDER = (2, 4, 8)  # 连着失败几次
ANSWER_WAIT = 600.0  # 问了用户，最多等多久
MISSES_OFF = 2  # 回放连着失败几次就不再用
MAX_QUESTIONS = 3  # 一件事最多问用户几次
MAX_BATCH = 12  # 一次多步最多几步
LOOKALIKE = 0.9  # 按钮和窗口里别处像到这个分数，就分不清是哪一个
KEY_GAP = 0.05  # 连按时两下之间：给程序一点时间处理，不等画面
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


def replay_note(name: str, inputs: dict) -> str:
    """记一次回放，写明这次填了什么：模型靠它分清这次做没做，同样的内容不做第二遍。"""
    filled = "，".join(f"{k}={v}" for k, v in inputs.items())
    return f"回放流程「{name}」（{filled}）"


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
    box: Rect | None = None  # 画面上的目标框（0–1）
    sec: float | None = None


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
    live: bool = False  # 虚拟屏开了：页面这时才出现直播窗，只是聊天、问问题不开
    error: str = ""
    hint: str = ""
    said: list[str] = field(default_factory=list)  # 这次任务用户说的所有话：记忆只从这里记
    trace: list[str] = field(default_factory=list)  # 这次做过的每一步和结果：整理经验用

    def snapshot(self) -> dict:
        end = self.ended if self.ended is not None else time.monotonic()
        return {
            "id": self.id, "text": self.text, "status": self.status, "live": self.live,
            "sec": round(end - self.began), "result": self.result, "note": self.note, "flow_id": self.flow_id,
            "error": self.error, "hint": self.hint,
            "steps": [{"name": s.name, "think": s.think, "action": s.action, "hit": s.hit, "failed": s.failed, "typed": s.typed,
                       "keys": list(s.keys),
                       "at": s.at, "box": s.box, "sec": s.sec} for s in self.steps],
        }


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

    def __init__(self, target: Target, on_aim: Callable[[float, float], None], on_press: Callable[[], None],
                 on_type: Callable[[str], None] = lambda ch: None, sleep: Callable[[float], None] = time.sleep,
                 on_key: Callable[[str], None] = lambda combo: None) -> None:
        self._target, self._on_aim, self._on_press, self._on_type = target, on_aim, on_press, on_type
        self._on_key = on_key
        self._down: str | None = None  # 按住的是哪个键
        self._mods: list[str] = []  # 流程里按住的修饰键（Ctrl+点击）
        self._last_click: tuple[tuple[float, float], float] | None = None
        self._sleep = sleep
        self._at = (0.0, 0.0)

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
        self._on_aim(*at)
        self._sleep(MOVE_TIME)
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
            self._on_aim(*self._at)
            self._need("hover_at")(*self._at)

    def scroll(self, dy: int, dx: int = 0) -> None:
        self._on_aim(*self._at)
        self._need("scroll_at")(*self._at, -dy, -dx)  # 流程里正数向下；系统的滚轮事件正数向上

    def mouse_down(self, button: str = "left") -> None:
        self._on_aim(*self._at)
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


def unseen_numbers(answer: str, read: list[str]) -> list[str]:
    """回答里的数（两位以上）在读到的内容里有没有。算出来的结果要显示在屏幕上才算。"""
    material = "".join(read).replace(",", "").replace(" ", "")
    return [n for n in dict.fromkeys(_NUMBER.findall(answer)) if n.replace(",", "") not in material]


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


def remember_viewed(viewed: dict[str, None], screen) -> None:
    """记下这件事里看过的字（按看到的先后，重复的不记）。"""
    for _, text in screen:
        if len(text.strip()) >= 2:
            viewed.setdefault(text.strip())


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

    def __init__(self) -> None:
        self.same, self.flat, self.bad = 0, 0, 0
        self.last = ""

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
        levels = [self._level(self.same, SAME_LADDER), self._level(self.flat, NO_CHANGE_LADDER),
                  self._level(self.bad, FAIL_LADDER)]
        return self.STOP if self.STOP in levels else self.NUDGE if self.NUDGE in levels else ""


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
                 review: Callable[..., int] | None = None) -> None:
        self._read_text = read_text  # 认字：控件读不到的程序（比如微信）靠它看画面
        self._make = make
        self._agent_tools, self._plan = agent, plan  # 模型操作用的程序和规划（engine/planner），由外面传进来
        self._judge, self._learn = judge, learn  # 办没办成（只从办成的里学）、从用户的话里记东西
        self._tidy = tidy  # 录下的步骤哪些值得存：走错的、下次不对的不进流程
        self._lessons = lessons  # 走过弯路的：整理成这个程序的经验，下次少犯错
        self._review = review  # 模型自己写的内容放进待审队列，用户点了才发
        self._inbox: queue.Queue[str] = queue.Queue()  # 任务进行中用户说的话
        self._persona = ""
        self._history: list[tuple[str, str]] = []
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
            return self._run.snapshot() if self._run else None

    def frame(self) -> bytes | None:
        return self._frame

    def say(self, text: str, persona: str = "") -> tuple[str, bool]:
        """用户说了一句话：任务进行中就交给它（插话、回答问题），否则开始新任务。返回（任务 id, 是不是交给了进行中的）。"""
        with self._lock:
            run = self._run
            active = bool(run and run.status in ACTIVE and self._plan is not None)
        if active:
            self._inbox.put(text)
            return run.id, True
        return self.start(text, persona), False

    def start(self, text: str, persona: str = "") -> str:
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
            self._run = Run(uuid.uuid4().hex, text)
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

    def _finish_step(self, run: Run) -> None:
        if run.steps and run.steps[-1].sec is None:
            run.steps[-1].sec = round(time.monotonic() - self._step_began, 1)

    def _show(self, run: Run, held: dict, stop: threading.Event, display: Display, target) -> Rect:
        """开虚拟屏、开始往页面送画面。"""
        held.update(display=display, target=target)
        screen = display.start()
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
        held: dict = {}  # 用到才开的虚拟屏、程序、取画面的线程，收尾时都要关
        stop_frames = threading.Event()
        ending: dict = {"status": "done"}
        try:
            parts = parse_sum(run.text)
            if self._plan is not None and self._agent_tools is not None:  # 做什么、开什么程序都由模型按这句话决定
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
            if held:
                self._sleep(LINGER)
        except LiveCancelled:
            did = "、".join(s.name for s in run.steps[-5:] if not s.failed)
            ending = {"status": "stopped", "note": f"已停下。停之前做了：{did}" if did else "已停下，还没做什么。"}
        except LiveError as e:
            ending = {"status": "failed", "error": str(e), "hint": e.hint}
        except Exception as e:  # noqa: BLE001 —— 后台线程，任何错误都要让页面知道，不能一直转圈
            ending = {"status": "failed", "error": f"出错了：{e}", "hint": "再试一次；还不行就把这句话告诉开发者。"}
        for quiet in (lambda: "target" in held and held["target"].close(), stop_frames.set,
                      lambda: "pump" in held and held["pump"].join(1), lambda: "display" in held and held["display"].stop()):
            try:
                quiet()
            except Exception:  # noqa: BLE001, S110 —— 收尾出错不能盖住任务本身的结果
                pass
        answer = ending.get("note") or ending.get("error") or ("已停下" if ending["status"] == "stopped" else "")
        self._history = [*self._history, (run.text, answer)][-HISTORY:]
        if self._learn and ending["status"] == "done":
            threading.Thread(target=self._learn, args=(run.said or [run.text],), daemon=True, name="live-learn").start()
        if self._lessons and ending["status"] in ("done", "failed") and worth_learning(run.trace):
            goal = "；".join(run.said or [run.text])
            threading.Thread(target=self._lessons, args=(goal, list(run.trace)), daemon=True, name="live-lessons").start()
        self._end(run, ending.pop("status"), **ending)  # 收尾干净了才告诉页面结束

    def _agent(self, run: Run, held: dict, stop: threading.Event) -> dict:
        """模型一步一步决定，这里照做并把结果（含失败）告诉它：走一步看一步，错了它换办法。
        步数和重复次数的上限在这里，不靠模型自觉。"""
        done: list[str] = run.trace  # 同一份：收尾时整理经验
        viewed: dict[str, None] = {}  # 这件事里看过的字：翻走的也还记得
        before: set[str] = set()  # 上一步画面上的编号：这一步新出现的要标出来
        building, variables, driver, screen = None, {}, None, None
        operations = tuple(self._library.operations())
        looked = False  # 「查流程」这一步：真要动手才显示，打个招呼不用
        rec = _Recording()  # 这次新建走过的每一步：存下来就是用户在应用页看到的流程
        stuck = _Stuck()
        steers: list[str] = []
        saved_flow, used_flow, checked, ready, description = "", "", False, False, ""
        acted = False  # 提醒过「还没操作过」
        asked: list[str] = []
        totaled = False  # 核对过总数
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

        for _ in range(AGENT_STEPS):
            self._check()
            steers += self._take_steers()
            run.said = [run.text, *steers]
            seen = tuple(driver.elements()) if driver and ready else ()
            remember_viewed(viewed, seen)
            refs = {r for r, _ in seen}
            fresh = frozenset(refs - before) if before else frozenset()  # 第一眼全是新的，不用标
            before = refs
            d = self._plan(run.text, building, variables, tuple(done), seen, operations, tuple(self._history),
                           steers=tuple(steers), persona=self._persona,
                           note="；".join(x for x in (driver.screen_note(), self._map.summary()) if x) if seen else "",
                           viewed=off_screen(viewed, seen), groups=getattr(driver, "groups", dict)() if seen else {},
                           fresh=fresh, thoughts=tuple(thoughts[-THOUGHTS:]))
            self._check()
            if d is None:
                raise LiveError("模型没有给出能做的下一步", "换个说法再试一次。")
            a = d.args
            advice = stuck.after(d.tool, str(a), done[-1] if done else "")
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
                        display, driver = self._agent_tools()
                        screen = self._show(run, held, stop, display, driver)
                    try:
                        driver.open(app)
                        driver.move_to(screen[0] + screen[2] * 0.1, screen[1] + screen[3] * 0.1)
                        ready = True
                        status, detail = self._replay_backstage(run, screen, driver, flow_used, app, inputs)
                    except LiveError as e:
                        status, detail = "failed", str(e)
                    self._library.note_replay(flow_used, status in ("ok", "held"))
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
                done.append(f"{replay_note(name, inputs)}：做完了" + (f"，读到：{detail}" if detail else ""))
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
                driver, screen, ready = self._open_program(run, target, d.think, done, held, stop, driver, screen, ready)
                continue
            if d.tool == "calc":
                try:
                    got = kit.calc(str(a.get("expr", "")), a.get("numbers"), str(a.get("op") or "sum"))
                    done.append(f"算：{a.get('expr') or a.get('op')} = {got}")
                except (ValueError, KeyError, SyntaxError, ZeroDivisionError, TypeError) as e:
                    done.append(f"算 失败：{e}")
                continue
            if driver is None or not ready:  # 没打开成功就没有窗口可操作
                done.append(f"{d.tool} 失败：还没有打开任何程序。上一个打不开就换一个，或者用 fail 说明")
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
                batch = (a.get("list") or [])[:MAX_BATCH]
                for i, one in enumerate(batch):
                    if _submits(one, planned) and not self._inbox.empty():
                        done.append(HOLD_NOTE)
                        break
                    if made_up(one):
                        break
                    sub = _Sub(str(one.get("tool", "")), one.get("args") or {}, d.think,
                               i + 1 < len(batch) and _plain_key(one) and _plain_key(batch[i + 1]))
                    self._act(run, sub, driver, screen, variables, done, planned, rec if building else None)
                    if (done[-1].endswith("（画面没有变化）") and sub.tool == "click") or "失败" in done[-1]:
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
        raise LiveError(f"走了 {AGENT_STEPS} 步还没做完", "这件事可能太复杂，拆小一点再试。")

    def _replay_backstage(self, run: Run, screen: Rect, driver: Driver, flow_id: str, app: str, inputs: dict) -> tuple[str, str]:
        """在虚拟屏里回放存好的步骤，不用模型。每一步在思考链上照常显示。"""
        try:
            labels = iter(self._fill(label, inputs) for label in self._library.labels(flow_id))
        except LiveError as e:
            return "failed", str(e)
        current: dict = {}

        def begin(action: str = "") -> Step:
            current["step"] = self._begin(run, next(labels, "下一步"), "回放这一步，不用想", action)
            return current["step"]

        def aim(x: float, y: float) -> None:
            self._mark(begin("click"), screen, (x - 20, y - 20, 40, 40))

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
            if dict(driver.elements()) != seen:
                return False
            self._sleep(SETTLE_POLL)
            left -= SETTLE_POLL
        return dict(driver.elements()) == seen

    def _open_program(self, run: Run, target: str, think: str, done: list[str], held: dict, stop: threading.Event,
                      driver, screen, ready) -> tuple:
        step = self._begin(run, f"打开 {target}", think)
        try:
            if driver is None:
                display, driver = self._agent_tools()  # 先记下：打开失败时下一步还能再开，收尾也关得到
                screen = self._show(run, held, stop, display, driver)
            try:
                driver.open(target)
            except LiveError:
                full = said_names(target, [run.text, *run.said])  # 用户说「练习扫雷」，模型只写了「扫雷」
                if not full:
                    raise
                target = full[0]
                driver.open(target)
                step.name = f"打开 {target}"
            driver.move_to(screen[0] + screen[2] * 0.1, screen[1] + screen[3] * 0.1)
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
                return got

    def _wait_answer(self, run: Run, question: str) -> str | None:
        """问了用户：任务不结束，等他回答。等太久就算了（返回 None）。"""
        with self._lock:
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

    def _kit(self, run: Run, d, driver: Driver, viewed: dict, rec) -> str:
        """程序替模型做的事：一口气做完，只回几个字。"""
        a = d.args
        if d.tool in ("grid", "route"):
            grid = kit.parse_grid(t for _, t in driver.elements())
            if not grid:
                return f"{d.tool} 失败：画面上没有「第 N 行」这样的格子地图"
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
            return f"走到「{to}」：按了 {' '.join(keys)}（{len(keys)} 步）"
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
        opened: set[str] = set()
        items: dict[str, None] = {}  # 读到的每一条（同一条的字连成一行）：总数照这个数
        stalls = 0
        for _ in range(READ_ALL_MAX):
            self._check()
            seen = dict(driver.elements())
            got = _entries(seen, getattr(driver, "groups", dict)())
            remember_viewed(viewed, got)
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
        remember_viewed(viewed, got)
        items.update((t.strip(), None) for _, t in got if t.strip() and not _FOLD.search(t))
        self._touch()
        return (f"滚动读全部（{END_MARK}，点开了 {len(opened)} 处折叠，{COUNT_NOTE.format(n=len(items))}）："
                "看过的内容都在「这件事里看过的内容」里，照着回答")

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
            done.append(f"读画面上的字，读到：{text[:READ_MAX]}" if text else "读画面上的字，什么也没读到")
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
                self._mark(step, screen, driver_rect)
                self._sleep(MOVE_TIME)
                self._check()
                if button == "left" and count == 1 and not hold and not mods:
                    driver.click(ref)
                else:
                    driver.click_with(ref, button, count, hold, mods)
                step.hit = True
            elif d.tool in ("hover", "drag"):
                driver_rect, to_rect = driver.rect(ref), driver.rect(to)
                self._mark(step, screen, driver_rect)
                self._sleep(MOVE_TIME)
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
        else:
            done.append(f"{what}（画面没有变化）" if same else what)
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

    def _mark(self, step: Step, screen: Rect, r: Rect | None) -> None:
        if r is None:
            return
        sx, sy, sw, sh = screen
        with self._lock:
            step.box = ((r[0] - sx) / sw, (r[1] - sy) / sh, r[2] / sw, r[3] / sh)
            step.at = (step.box[0] + step.box[2] / 2, step.box[1] + step.box[3] / 2)
            self.version += 1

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
            self._mark(step, screen, (rx, ry, rw, rh))
            self._sleep(MOVE_TIME)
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
        labels = iter(label.replace(f"{{{VARIABLE}}}", expr) for label in self._library.labels(flow_id))
        self._open(run, screen, target)
        current: dict = {}

        def begin(action: str) -> Step:
            step = self._begin(run, next(labels, "下一步"), "回放这一步", action)
            current["step"] = step
            return step

        def aim(x: float, y: float) -> None:
            self._mark(begin("click"), screen, (x - 20, y - 20, 40, 40))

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
