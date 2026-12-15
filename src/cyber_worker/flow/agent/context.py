"""执行上下文：一件事做到现在的状态（TaskState），和模型这一次决定交给工具的东西（Turn）。

主循环和工具都只改 TaskState，不再各自留一份局部变量；工具要结束这件事就 turn.end(结果)，
要把这一步换成另一个决定（给看卡片顺手带了回答 → 交差）就设 turn.redo。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any


@dataclass
class TaskState:
    """一件事从开始到结束的状态。"""

    held: dict  # 这件事开着的东西（虚拟屏、帧泵、留着的程序……）
    stop: threading.Event
    done: list[str]  # 做过的事（= run.trace）：结果写在这里，下一步交给模型
    viewed: dict[str, None] = field(default_factory=dict)  # 这件事里看过的字：翻走的也还记得
    steers: list[str] = field(default_factory=list)  # 用户中途补充的话
    driver: Any = None  # 操作的程序
    screen: Any = None  # 虚拟屏范围
    ready: bool = False  # 程序打开了、可以操作
    unshown: bool = False  # 留着的屏还没给用户看（第一次在屏上动手时才开直播窗）
    building: str | None = None  # 正在新建的流程名
    variables: dict = field(default_factory=dict)  # 流程变量
    description: str = ""  # 新建流程的一句说明
    rec: Any = None  # 边做边录的流程（_Recording）
    saved_flow: str = ""  # 这件事存下的流程
    used_flow: str = ""  # 这件事回放成功的流程
    acted: bool = False  # 真看过 / 做过：画面上的不是上次留下的
    asked: list[str] = field(default_factory=list)  # 问过用户的问题
    once: set[str] = field(default_factory=set)  # 交差前的核对，每样只退回一次
    # 用户刚选了模型推荐的那条路（第一个选项）：(选项, 当时做过几步)；一步没照着做就收尾时退回一次
    pick: tuple[str, int] | None = None

    def ignored_pick(self, steps: int) -> str:
        """用户选了推荐的做法，之后一步都没做：返回退回给模型的话（只退一次），否则空。"""
        if self.pick is None or steps > self.pick[1] or not self.first("follow_pick"):
            return ""
        return (f"用户刚选了你推荐的「{self.pick[0]}」，你还一步没照着做就要收尾。先照「{self.pick[0]}」去做；"
                "真做了不成，再照实说是哪一步、怎么不成的（没试过的不能说试过）")

    def first(self, check: str) -> bool:
        """这项核对第一次碰到：记下，返回 True（退回一次）；已经退回过就放行。"""
        if check in self.once:
            return False
        self.once.add(check)
        return True


@dataclass
class Turn:
    """一次决定的执行上下文：工具要用的东西都在这里，不用传一长串参数。"""

    run: Any  # 这件事（Run）
    d: Any  # 模型这一步的决定（tool / args / think）
    task: TaskState
    seen: tuple  # 这一步画面上的控件：(编号, 字) 对；要查就 dict(seen)
    typed_check: Any = None  # (一步) -> 要输入的内容可疑、先没做就 True（主循环的打字核对）
    result: dict | None = None  # 设了：这件事到此结束，主循环把它交出去
    redo: Any = None  # 设了：这一步换成这个决定再分派一次

    def end(self, result: dict) -> None:
        self.result = result

    @property
    def args(self) -> dict:
        return self.d.args

    # 下面这些直接读写 TaskState：老的工具照旧用 turn.driver、turn.done……
    driver = property(lambda self: self.task.driver)
    screen = property(lambda self: self.task.screen)
    done = property(lambda self: self.task.done)
    held = property(lambda self: self.task.held)
    stop = property(lambda self: self.task.stop)
    viewed = property(lambda self: self.task.viewed)
    variables = property(lambda self: self.task.variables)
    rec = property(lambda self: self.task.rec)
    building = property(lambda self: self.task.building)
    steers = property(lambda self: self.task.steers)

    @property
    def acted(self) -> bool:
        return self.task.acted

    @acted.setter
    def acted(self, value: bool) -> None:
        self.task.acted = self.task.acted or value

    @property
    def recording(self):
        """新建流程时才录：没在新建就是 None。"""
        return self.task.rec if self.task.building else None
