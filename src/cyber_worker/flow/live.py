"""助手的任务：先找能复用的流程，有就填上变量直接回放，没有才新建、边做边录、保存。全程在虚拟屏里，页面看直播。

流程 = 固定的步骤 + 会变的 {变量}。存下来的步骤就是回放时真正执行的步骤，编辑器里看到的也是它们。

这里不碰任何平台接口：虚拟屏、被操作的程序由外面传进来（macOS 的实现在 io/mac_live.py），
流程库也由外面传进来（studio/library.py）。还没接模型，所以现在只会用计算器做算术；
接上模型后，换掉「看懂指令」和「新建时怎么操作」，找流程、录步骤、回放这条路不变。
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, DivisionByZero, InvalidOperation
from typing import Protocol

import numpy as np

from cyber_worker.flow.io.base import CalibrationError, WindowGeometry

Rect = tuple[float, float, float, float]  # 屏幕坐标（点）：x, y, 宽, 高

FLOW_NAME = "计算器算术"
FRAME_GAP = 1 / 25  # 两帧之间至少隔多久
MOVE_TIME = 0.5  # 先告诉页面目标在哪，光标滑过去这么久，到位了才真的按
PRESS_GAP = 0.45  # 按完一下留点时间，看得清
TYPE_GAP = 0.18  # 打字时两个字符之间
LINGER = 1.5  # 做完以后虚拟屏再留多久，让最后一帧是结果

VARIABLE = "算式"
OPS = {"+": "加", "-": "减", "*": "乘", "×": "乘", "x": "乘", "X": "乘", "/": "除", "÷": "除"}
_EXPR = re.compile(r"(\d+(?:\.\d+)?)\s*([+\-*/×÷xX])\s*(\d+(?:\.\d+)?)")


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


class Library(Protocol):
    """流程库。"""

    def find(self, name: str) -> str | None: ...  # 按名字找流程，返回 flow_id
    def save_built(self, name: str, app: str, geo: WindowGeometry, reference: np.ndarray, anchor: Rect,
                   steps: list[Recorded]) -> str: ...
    def labels(self, flow_id: str) -> list[str]: ...  # 流程每一步给人看的字（不含延迟）
    def replay(self, flow_id: str, variables: dict[str, str], io, gate) -> tuple[str, str]:
        """填上变量，回放存下来的步骤。返回（ok / cancelled / 别的, 原因）。"""
        ...


Tools = tuple[Display, Target]


@dataclass
class Step:
    name: str
    think: str
    action: str = ""  # click：要按一下
    hit: bool = False  # 真的按下去了：页面这时才放波纹和音效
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
    error: str = ""
    hint: str = ""

    def snapshot(self) -> dict:
        end = self.ended if self.ended is not None else time.monotonic()
        return {
            "id": self.id, "text": self.text, "status": self.status,
            "sec": round(end - self.began), "result": self.result, "note": self.note, "flow_id": self.flow_id,
            "error": self.error, "hint": self.hint,
            "steps": [{"name": s.name, "think": s.think, "action": s.action, "hit": s.hit, "at": s.at,
                       "box": s.box, "sec": s.sec} for s in self.steps],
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
                 on_type: Callable[[], None] = lambda: None, sleep: Callable[[float], None] = time.sleep) -> None:
        self._target, self._on_aim, self._on_press, self._on_type = target, on_aim, on_press, on_type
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

    def click(self, button: str) -> None:
        if button != "left":
            raise CalibrationError("虚拟屏回放现在只会左键点击")
        self._on_aim(*self._at)
        self._sleep(MOVE_TIME)
        self._target.press_at(*self._at)
        self._on_press()

    def type_char(self, ch: str) -> None:
        self._on_type()
        self._target.type_char(ch)

    def __getattr__(self, name: str):
        def refuse(*_a, **_k):
            raise CalibrationError(f"虚拟屏回放现在只会点击和打字，还不支持这个动作（{name}）")

        return refuse


class LiveRunner:
    """同一时间只跑一个任务。页面轮询 state() 和 frame()，version 变了才取。"""

    def __init__(self, make: Callable[[], Tools] | None, library: Library | None = None, *,
                 sleep: Callable[[float], None] = time.sleep, cancel_error: type[Exception] = LiveCancelled) -> None:
        self._make = make
        self._library = library
        self._sleep = sleep
        self._cancel_error = cancel_error
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._run: Run | None = None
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

    def start(self, text: str) -> str:
        if self._make is None or self._library is None:
            raise LiveError("这台电脑还不能直播", "虚拟屏直播目前只支持 macOS，Windows 版之后会加上。")
        with self._lock:
            if self._run and self._run.status == "running":
                raise LiveBusy
            self._cancel.clear()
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
            running = bool(self._run and self._run.status == "running")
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

    def _pump(self, display: Display, stop: threading.Event) -> None:
        while not stop.is_set():
            shot = display.frame()
            if shot is not None and shot != self._frame:
                self._frame = shot
                self.frame_version += 1
            stop.wait(FRAME_GAP)

    def _work(self, run: Run) -> None:
        display = target = pump = None
        stop_frames = threading.Event()
        ending: dict = {"status": "done"}
        try:
            step = self._begin(run, "查找现成流程", "先看看有没有能复用的流程")
            flow_id = self._library.find(FLOW_NAME)
            step.name = f"找到现成流程「{FLOW_NAME}」" if flow_id else "没有现成流程，要新建"
            self._touch()
            parts = parse_sum(run.text)
            if parts is None:
                raise LiveError("现在还没接模型，只会用计算器做算术", "试试：打开计算器算一下 1+1")
            display, target = self._make()
            screen = display.start()
            pump = threading.Thread(target=self._pump, args=(display, stop_frames), daemon=True, name="live-frames")
            pump.start()
            ending.update(self._reuse(run, screen, target, flow_id, parts) if flow_id
                          else self._build(run, screen, target, parts))
            self._sleep(LINGER)
        except LiveCancelled:
            ending = {"status": "stopped"}
        except LiveError as e:
            ending = {"status": "failed", "error": str(e), "hint": e.hint}
        except Exception as e:  # noqa: BLE001 —— 后台线程，任何错误都要让页面知道，不能一直转圈
            ending = {"status": "failed", "error": f"出错了：{e}", "hint": "再试一次；还不行就把这句话告诉开发者。"}
        for quiet in (lambda: target and target.close(), stop_frames.set,
                      lambda: pump and pump.join(1), lambda: display and display.stop()):
            try:
                quiet()
            except Exception:  # noqa: BLE001, S110 —— 收尾出错不能盖住任务本身的结果
                pass
        self._end(run, ending.pop("status"), **ending)  # 收尾干净了才告诉页面结束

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
        self._begin(run, f"输入 {expr}", f"这是变化的部分，存成 {{{VARIABLE}}}")
        shot = target.capture()
        for ch in expr:
            self._check()
            target.type_char(ch)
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

        def typing() -> None:
            step = current.get("step")
            if step is None or step.action == "click":  # 一步里打很多字，只记一次
                begin("")

        io = BackgroundIO(target, aim, pressed, typing, sleep=self._sleep)
        status, reason = self._library.replay(flow_id, {VARIABLE: expr}, io, _Gate(self._cancel, self._cancel_error))
        if status == "cancelled":
            raise LiveCancelled
        if status != "ok":
            raise LiveError(f"回放没成功：{reason}", "打开这个流程看看哪一步出了问题。")
        shown = self._verify(run, screen, target, parts)
        return {"result": shown, "flow_id": flow_id,
                "note": f"算出来是 {shown}。复用了流程「{FLOW_NAME}」，只填了算式，没有用模型。"}
