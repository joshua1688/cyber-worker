"""监控用的接口：决策层只知道「有哪些监控、去读一次、读到了什么、以前读到哪了」，不知道窗口、截图、工作流步骤。

实现：adapters/monitors.py（哪些工作流开了自动运行、信号、跑读的工作流）、infra/sqlite/monitor_store.py（读取记录）。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

VOICE_NOTE = re.compile(r"\[语音 (\d+) 秒\]")  # 一条语音消息读出来的样子：画面上只看得见它有多长
PICTURE = re.compile(r"\[(?:图片|表情)\]")  # 读画面时图、小表情写成的样子


class VoiceUnheard(Exception):
    """语音没听成，消息说原因。need：要用户点头才听得了的是哪件事（model 语音识别没下载、aloud 会从喇叭放出来）；
    空 = 过一会儿可以再试。"""

    def __init__(self, reason: str, need: str = "") -> None:
        super().__init__(reason)
        self.need = need


@dataclass(frozen=True)
class Piece:
    """读到的一条：谁说了什么（who + text）；没有头像的地方（群公告）只有字，who 为空。"""

    kind: str  # text / image
    text: str
    who: str | None = None
    heard: tuple[str, ...] = ()  # 里面每条语音听出来说的什么，按顺序；没听过是空的
    pics: tuple[bytes, ...] = field(default=(), compare=False, repr=False)  # 里面的图（JPEG），不存库
    seen: tuple[str, ...] = ()  # 每张图画的是什么（「表情包：委屈的熊猫」），按顺序；没看过是空的

    @property
    def voices(self) -> tuple[int, ...]:
        """这一条里的语音各有几秒。"""
        return tuple(int(n) for n in VOICE_NOTE.findall(self.text))

    @property
    def unheard(self) -> bool:
        return len(self.heard) < len(self.voices)

    @property
    def said(self) -> str:
        """说了什么：听过的语音换成听出来的话（「[语音] 周六有空吗」），没听过的照写有几秒；
        看过的图换成画的是什么（「[表情包：委屈的熊猫]」）。"""
        heard = iter(self.heard)
        text = VOICE_NOTE.sub(lambda m: f"[语音] {t}" if (t := next(heard, "")) else m.group(0), self.text.strip())
        seen = iter(self.seen)
        return PICTURE.sub(lambda m: f"[{t}]" if (t := next(seen, "")) else m.group(0), text) if self.seen else text

    def shown(self) -> dict:
        """存库、给页面看的样子。"""
        return {"kind": self.kind, "text": self.said, "who": self.who}

    def line(self) -> str:
        """给人看的一行：「龙卷风：里面加了钢筋」。"""
        return f"{self.who}：{self.said}" if self.who else self.said


@dataclass(frozen=True)
class MonitorSpec:
    key: str  # 「应用/编号」，全局唯一：qq/hiking
    app: str
    name: str  # 「周末徒步群 · 新消息」
    workflow: str  # 用哪个工作流去读（工作流名）
    inputs: dict[str, str]  # 填进工作流的变量：{"群名": "周末徒步群"}
    signal: bool  # 有信号（框了一块，变了才去读）；没有就按 every_minutes 定时去读
    every_minutes: int
    paused: bool
    every_seconds: int | None = None  # 「一直读」：每隔几秒（只读一直开着的窗口，不动鼠标）


@dataclass(frozen=True)
class Reading:
    """去读一次的结果：跑读的工作流，拿到它的「读取」步骤读到的东西。"""

    ok: bool
    reason: str = ""  # 没读成时的原因（找不到群、窗口没开…），带怎么修
    run_id: str | None = None
    pieces: list[Piece] = field(default_factory=list)


@dataclass(frozen=True)
class MonitorRun:
    """监控的一次读取记录。"""

    at: str  # ISO 时间
    ok: bool
    reason: str = ""
    run_id: str | None = None
    first: bool = False  # 第一次（或暂停后恢复）：只记下现在的内容，不算新的
    new: list[Piece] = field(default_factory=list)
    matched: str = ""  # 和上次对上的那一段（「收到」）；没对上是空的
    gap: bool = False  # 没对上：可能一屏装不下了，前面还有没读到的
    screen: list[Piece] = field(default_factory=list)  # 这次画面上读到的全部，按画面顺序（不存库）
    tail: list[str] = field(default_factory=list)  # 这次读完以后的「最后几段」：下次拿它来对齐


class ReadCancelled(Exception):
    """你取消了这一次读取（还在等你停手的时候点了「取消这次」）。"""


WaitReport = Callable[[float], None]  # 还要等你停手几秒（0 = 开始读了）；可以抛 ReadCancelled 取消


class WatchPort(Protocol):
    def monitors(self) -> list[MonitorSpec]: ...

    def idle_wait(self, m: MonitorSpec) -> float:
        """要读 m 还得等你停手几秒：工作流要动鼠标的，你在用电脑就得等；只截图的、你已经停手了的是 0。"""

    def blocked(self, m: MonitorSpec) -> str:
        """现在读不了 m 的原因（手机锁着屏、开着别的应用）；能读是空的。读不了就先不读，不算一次失败。"""

    def signal_changed(self, m: MonitorSpec) -> bool:
        """信号那一块和上次读完时比变了（未读数出来了）。只截图，不动鼠标。"""

    def read(self, m: MonitorSpec, idle: float | None = None, on_wait: WaitReport | None = None) -> Reading:
        """用 m 的工作流去读一次，等它读完。要动鼠标的进执行器排队，等你停手 idle 秒（None = 设置里的「空闲多久后继续」；
        你自己点的读取只等几秒，和「执行」一样）；on_wait 报还要等多久。"""

    def hear(self, m: MonitorSpec, lengths: tuple[int, ...], aloud: bool = False) -> list[str]:
        """点开对方发来的这几条语音（各有几秒，从上到下，画面上最靠下的那几条），听完转成文字，一条一句；
        没人说话的是空的。aloud：用户同意了从电脑喇叭放出来。听不了抛 VoiceUnheard。"""

    def settle(self, m: MonitorSpec) -> None:
        """读完以后记住信号那一块现在的样子：之后再变才算有新的。"""


class MonitorStore(Protocol):
    def last(self, key: str) -> MonitorRun | None:
        """最近一次读取（成功、失败都算）。"""

    def tail(self, key: str) -> list[str] | None:
        """最近一次读成功以后记下的「最后几段」；从没读成过、或者暂停后清掉了是 None。"""

    def add(self, key: str, run: MonitorRun) -> None: ...

    def forget(self, key: str) -> None:
        """忘掉读到哪了（暂停后恢复、换了设置）：下次读只记下现在的内容。"""
