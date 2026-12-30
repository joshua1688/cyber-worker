"""监控：替你盯着群消息、好友动态，有新的就读下来，和上次对齐，只交出新的。

什么时候去读：有信号的（框了未读数那一块）变了才读，两次至少隔 MIN_GAP；没信号的每 every_minutes 读一次；
「一直读」的（一直开着的窗口，只截图）每 every_seconds 读一次；
读失败了隔 FAIL_GAP 再试，不一直失败下去。要动鼠标的（先点开再读），该读了你却还在用电脑，就这一轮先不读，
记下「等你停手」（states）给界面看，不去执行器里干等：不挡住你自己点的「执行」，也不卡住别的监控；
你停手够久了才进执行器。你自己点的「现在读一次」只等几秒，和「执行」一样。等的时候可以取消（cancel）。

哪些是新的（align）：把这次读到的「谁：说了什么」和记住的按画面顺序比一遍，没见过的就是新的；
不管新内容出现在上面还是下面。第一次只记下现在的，不算新的。
"""

from __future__ import annotations

import logging
import math
import re
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from difflib import SequenceMatcher

from cyber_worker.engine.ports.monitor import (
    MonitorRun,
    MonitorSpec,
    MonitorStore,
    Piece,
    ReadCancelled,
    Reading,
    VoiceUnheard,
    WatchPort,
)

SEEN = 300  # 记住这么多条见过的「谁：说了什么」（按画面顺序）：没见过的才算新的
SIMILAR = 0.8  # 认错一两个字（「阿紫」认成「可紫」）：这么像、又在该在的位置上，就算同一段
MIN_GAP = timedelta(minutes=1)  # 有信号的两次读取至少隔这么久
LIVELY_GAP = timedelta(seconds=10)  # 正和对方一来一回聊着的：看得勤，不让人干等
FAIL_GAP = timedelta(minutes=10)  # 读失败了隔这么久再试
TICK = 5.0  # 后台多久看一遍（秒）：「一直读」最快也就这么快

log = logging.getLogger(__name__)


def token(p: Piece) -> str:
    """对齐时比较的样子：谁 + 说了什么（张三说「好的」和李四说「好的」是两条）；图片都一样；
    字去掉空格、不分大小写（认字时空格认得不稳）。"""
    said = "[图片]" if p.kind == "image" else "".join(p.text.split()).casefold()
    return f"{''.join(p.who.split()).casefold()}：{said}" if p.who else said


def similar(a: str, b: str) -> bool:
    """两段字是不是同一段、只是认错了一两个字（短的必须一模一样：「好的」和「好」不是一回事）。"""
    return a == b or (min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= SIMILAR)


REORDER = 6  # 说的话至少这么多个字：换了位置（按热度排的评论）也认得出是同一条；短的（「好的」）只按顺序认


VOICE_NOTE_TOKEN = re.compile(r"：\[语音\d+秒\]$")


def said_len(t: str) -> int:
    return len(t.split("：", 1)[-1])


def align(memory: list[str] | None, reading: Reading, at: str) -> MonitorRun:
    """memory：记住的「谁：说了什么」，按画面上的顺序；None / 空 = 第一次（只记下，不算新的）。

    各平台都把最新的放在一个固定的地方（聊天在最底下，动态、按最新排的评论在最上面），框住的就是那一块：
    不用管新的在上面还是下面，把这次读到的和记住的按画面顺序比一遍，对上的是旧的，对不上的就是新的。
    - 按顺序比，重复的分得清：上次「几点到 好的 好的」，这次多出来的两个「好的」才是新的；
      以前有人说过「好的」，今天又有人说，接在后面的照样是新的
    - 插在中间的也认得出（按热度排的评论）；够长的话换了位置也认得出是同一条；认错一两个字的算同一条
    - 往回翻露出来的旧消息还在记忆里，不算新的
    - 一条都对不上：多半新的太多、一屏装不下，看得见的都算新的，标一下中间可能漏了（gap）"""
    pieces = list(reading.pieces)
    tokens = [token(p) for p in pieces]
    if not memory:
        return MonitorRun(at, True, run_id=reading.run_id, first=True, screen=pieces, tail=tokens[-SEEN:])
    if not tokens:  # 什么都没读到（窗口还没画出来）：不算新的，也别把记住的冲掉
        return MonitorRun(at, True, run_id=reading.run_id, tail=memory)
    # 语音只看得见几秒：不单独对，跟着挨着的话一起对上
    sm = SequenceMatcher(lambda t: bool(VOICE_NOTE_TOKEN.search(t)), memory, tokens, autojunk=False)
    seen, used = [False] * len(tokens), [False] * len(memory)
    for b in sm.get_matching_blocks():
        for k in range(b.size):
            seen[b.b + k] = used[b.a + k] = True
    # 没按顺序对上的：认错一两个字（「阿紫」认成「可紫」），或者够长、只是换了位置的，算记住的那一条
    for j, t in enumerate(tokens):
        if seen[j] or VOICE_NOTE_TOKEN.search(t):  # 语音只看得见几秒：两条不一样的长得一样，只按顺序认
            continue
        for i, m in enumerate(memory):
            if not used[i] and (similar(t, m) and min(len(t), len(m)) >= 4) and (t != m or said_len(t) >= REORDER):
                seen[j] = used[i] = True
                break
    new = [p for p, s in zip(pieces, seen, strict=True) if not s]
    # 记住的：把这次的并进去，保持画面顺序；太长了只留这次看得见的附近
    merged: list[tuple[str, bool]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            merged += [(t, True) for t in tokens[j1:j2]]
        else:
            merged += [(m, False) for m in memory[i1:i2]] + [(t, True) for t in tokens[j1:j2]]
    if len(merged) > SEEN:
        now = [k for k, (_, here) in enumerate(merged) if here]
        lo, hi = now[0], now[-1] + 1
        while hi - lo < SEEN:
            if lo > 0:
                lo -= 1
            if hi < len(merged) and hi - lo < SEEN:
                hi += 1
        merged = merged[lo:hi]
    return MonitorRun(at, True, run_id=reading.run_id, new=new, gap=not any(seen), screen=pieces, tail=[t for t, _ in merged])


class MonitorLoop:
    """后台一遍遍看所有监控，该读的去读一次，记下结果；on_run(key, 记录) 用来通知界面（以后也通知决策层）。"""

    def __init__(self, watch: WatchPort, store: MonitorStore, *, now: Callable[[], datetime] = datetime.now,
                 on_run: Callable[[str, MonitorRun], None] | None = None) -> None:
        self.watch = watch
        self.store = store
        self.now = now
        self.on_run = on_run
        self._afresh: set[str] = set()  # 要从头看一遍的：不等画面变化，能读了就读
        self.paused = False  # 「全部暂停」
        self.lively: Callable[[MonitorSpec], bool] = lambda m: False  # 这段聊天正聊得来：看得勤一点（代聊接上）
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()  # 同一时刻只读一个（「现在读一次」和后台不会撞上）
        # 正在等 / 正在读的：key → {"queued": True} / {"wait": 秒, "mine": 你自己点的} / {"reading": True}
        self.states: dict[str, dict] = {}
        self.on_state: Callable[[str, dict | None], None] | None = None
        self._cancel: dict[str, threading.Event] = {}
        self._snooze: dict[str, datetime] = {}  # 后台等你停手时你点了「取消这次」：这么久以内不再自动读

    def _set(self, key: str, state: dict | None) -> None:
        if self.states.get(key) == state:
            return
        if state is None:
            self.states.pop(key, None)
        else:
            self.states[key] = state
        if self.on_state:
            self.on_state(key, state)

    def read_afresh(self, key: str) -> None:
        """忘掉读到哪了，尽快从头看一遍（这时候读不了就等能读了再读）。"""
        self.store.forget(key)
        self._afresh.add(key)

    def due(self, m: MonitorSpec, now: datetime) -> bool:
        if m.paused or self.paused or now < self._snooze.get(m.key, now):
            return False
        last = self.store.last(m.key)
        if last is None or (last.ok and m.key in self._afresh):
            return True
        elapsed = now - datetime.fromisoformat(last.at)
        if not last.ok:
            return elapsed >= FAIL_GAP
        if m.every_seconds:  # 「一直读」：只截图不动鼠标，可以读得很勤
            return elapsed >= timedelta(seconds=m.every_seconds)
        if m.signal:  # 有变化时：变了就去；一直没看出变化，every_minutes 到了也去看一次（保底）
            gap = LIVELY_GAP if self.lively(m) else MIN_GAP
            return elapsed >= gap and (elapsed >= timedelta(minutes=m.every_minutes) or self.watch.signal_changed(m))
        return elapsed >= timedelta(minutes=m.every_minutes)

    def tick(self) -> list[tuple[str, MonitorRun]]:
        """看一遍：该读的读一次，返回这一遍读了哪些。"""
        out = []
        for m in self.watch.monitors():
            if m.key in self._cancel:  # 已经有一次在等 / 在读（你点的「现在读一次」）：别再排一次
                continue
            try:
                if not self.due(m, self.now()):
                    if self.states.get(m.key, {}).get("mine") is False:  # 不该读了（暂停了…）：别再显示在等
                        self._set(m.key, None)
                    continue
                if why := self.watch.blocked(m):
                    self._set(m.key, {"blocked": why, "mine": False})
                    continue
                wait = self.watch.idle_wait(m)
                if wait > 0:  # 要动鼠标，你还在用电脑：这一轮先不读，下一轮再看
                    self._set(m.key, {"wait": math.ceil(wait), "mine": False})
                    continue
                run = self.read_now(m)
                if run is not None:
                    out.append((m.key, run))
            except Exception:  # 一个监控出错，别的照样看
                log.exception("监控「%s」出错", m.key)
        return out

    def read_now(self, m: MonitorSpec, idle: float | None = None) -> MonitorRun | None:
        """去读一次（后台到点了，或者你点了「现在读一次」：idle = 等你停手几秒）。取消了返回 None。"""
        cancel = threading.Event()
        self._cancel[m.key] = cancel
        mine = idle is not None

        def on_wait(remaining: float) -> None:
            if cancel.is_set():
                raise ReadCancelled()
            self._set(m.key, {"reading": True} if remaining <= 0 else {"wait": math.ceil(remaining), "mine": mine})

        self._set(m.key, {"queued": True, "mine": mine})
        try:
            with self._lock:
                if cancel.is_set():
                    raise ReadCancelled()
                reading = self.watch.read(m, idle, on_wait)
                at = self.now().isoformat(timespec="seconds")
                if not reading.ok:
                    run = MonitorRun(at, False, reading.reason, reading.run_id)
                else:
                    run = align(self.store.tail(m.key), reading, at)
                    self.watch.settle(m)
                self.store.add(m.key, run)
        except ReadCancelled:
            return None
        finally:
            if self._cancel.get(m.key) is cancel:
                del self._cancel[m.key]
            self._set(m.key, None)
        if run.ok:
            self._afresh.discard(m.key)
        if self.on_run:
            self.on_run(m.key, run)
        return run

    def hear(self, m: MonitorSpec, lengths: tuple[int, ...], aloud: bool = False) -> list[str]:
        """听这段聊天里对方发来的语音（WatchPort.hear）。和读画面排着来：一边读一边点会乱。"""
        with self._lock:
            if why := self.watch.blocked(m):
                raise VoiceUnheard(why)
            got = self.watch.hear(m, lengths, aloud)
            self.watch.settle(m)  # 听过以后红点没了：不算画面变了
            return got

    def cancel(self, key: str) -> str | None:
        """取消这次：你点的、还在等的那次不读了（"read"）；后台在等你停手的，FAIL_GAP 以内不再自动读（"snoozed"）。
        没在等返回 None。"""
        ev = self._cancel.get(key)
        if ev is not None:
            ev.set()
            return "read"
        if key in self.states:
            self._snooze[key] = self.now() + FAIL_GAP
            self._set(key, None)
            return "snoozed"
        return None

    def start(self, interval: float = TICK) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        wake = getattr(self.watch, "wake", None)  # 关心的那块一变就叫醒（按区域订阅），不用等满一轮

        def loop() -> None:
            while not self._stop.is_set():
                if wake is not None:
                    wake.wait(interval)
                    wake.clear()
                elif self._stop.wait(interval):
                    break
                if self._stop.is_set():
                    break
                self.tick()

        self._thread = threading.Thread(target=loop, name="monitor-loop", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        wake = getattr(self.watch, "wake", None)
        if wake is not None:
            wake.set()
