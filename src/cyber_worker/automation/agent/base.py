"""助手的基础类型：报错、它操作的东西（虚拟屏、程序、工作流库）的接口。"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from cyber_worker.automation.io.base import WindowGeometry

Rect = tuple[float, float, float, float]  # 屏幕坐标（点）：x, y, 宽, 高


VARIABLE = "算式"


class LiveError(RuntimeError):
    """任务做不下去。message 说发生了什么，hint 说怎么办。"""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class ProgramInUse(LiveError):
    """要打开的程序用户自己正开着：不另开，先问能不能借。是正常情况，不算打开失败。"""


class WindowGone(LiveError):
    """正在用的窗口没了。message 是写给模型看的：它去问用户，不直接当成整件事失败。"""


class LiveModelDown(LiveError):
    """模型服务暂时答不了（正在重启、卡住，或这件事里本来连得上、现在断了）：等它恢复再接着做，不算这件事失败。"""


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
    """工作流库。"""

    def find(self, name: str) -> str | None: ...  # 按名字找工作流，返回 workflow_id
    def save_built(self, name: str, app: str, geo: WindowGeometry, reference: np.ndarray, anchor: Rect,
                   steps: list[Recorded], *, variables: tuple[str, ...] = (VARIABLE,), description: str = "") -> str: ...
    def labels(self, workflow_id: str) -> list[str]: ...  # 工作流每一步给人看的字（不含延迟）
    def backstage(self, name: str) -> tuple[str, str] | None: ...  # 能在虚拟屏里回放的工作流：（workflow_id, 程序名）
    def discard(self, workflow_id: str) -> None: ...  # 这次没办成：刚存的工作流不留
    def note_replay(self, workflow_id: str, ok: bool) -> None: ...  # 记回放成败，老失败的就不再用
    def operations(self, said: str = "") -> list: ...  # 模型能复用的现有工作流（名字、说明、变量）；said 里点了名的，停用了也给
    def run_workflow(self, name: str, inputs: dict[str, str], cancelled: threading.Event, task: str = "") -> tuple[str, str]:
        """回放现有工作流（和点「执行」一样排队）。返回（ok / cancelled / 别的, 原因或读到的内容）。"""
        ...
    def replay(self, workflow_id: str, variables: dict[str, str], io, gate, task: str = "") -> tuple[str, str]:
        """填上变量，回放存下来的步骤。task：在做哪件事（run.id）。返回（ok / cancelled / 别的, 原因）。"""
        ...
