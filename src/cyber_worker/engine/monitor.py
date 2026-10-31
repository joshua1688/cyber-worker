"""监控：替你盯着群消息、好友动态，有新的就读下来，和上次对齐，只交出新的。

什么时候去读：有信号的（框了未读数那一块）变了才读，两次至少隔 MIN_GAP；没信号的每 every_minutes 读一次；
「一直读」的（一直开着的窗口，只截图）每 every_seconds 读一次；
读失败了隔 FAIL_GAP 再试，不一直失败下去。要动鼠标的（先点开再读），该读了你却还在用电脑，就这一轮先不读，
记下「等你停手」（states）给界面看，不去执行器里干等：不挡住你自己点的「执行」，也不卡住别的监控；
你停手够久了才进执行器。你自己点的「现在读一次」只等几秒，和「执行」一样。等的时候可以取消（cancel）。

哪些是新的（align）：把读到的按时间排好（新内容在上面的倒过来），找上次记下的「最后几段」在这次的哪里，
后面的就是新的。按顺序对齐，重复的「好的」「哈哈」也分得清；第一次只记下现在的，不算新的。
位置不固定的（按热度排的评论，新的会插在中间）不看位置：记住见过的，没见过的就算新的（unseen）。
"""

from __future__ import annotations

import logging
import math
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
    WatchPort,
)

TAIL = 10  # 记住最后几段，下次拿来对齐
SEEN = 300  # 位置不固定（new_at: any）时记住见过的这么多段：没见过的才算新的
MIN_MATCH = 3  # 至少对上这么多段才算对上（上次记下的不到这么多就要全对上）
MATCH_SHARE = 0.6  # 上次记下的里面至少有这么多（按顺序）在这次也找得到，才算对上：认字时偶尔多一段、少一段、换个位置不要紧
SIMILAR = 0.8  # 认错一两个字（「阿紫」认成「可紫」）：这么像、又在该在的位置上，就算同一段
MIN_GAP = timedelta(minutes=1)  # 有信号的两次读取至少隔这么久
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


def unseen(seen: list[str] | None, reading: Reading, at: str) -> MonitorRun:
    """位置不固定：这次读到的里面，以前没见过的就是新的（认错一两个字的算见过）。记住的是见过的，最近的放后面。"""
    pieces = list(reading.pieces)
    tokens = [token(p) for p in pieces]
    if not seen:
        return MonitorRun(at, True, run_id=reading.run_id, first=True, tail=list(dict.fromkeys(tokens))[-SEEN:])
    known = set(seen)
    new = [p for p, t in zip(pieces, tokens, strict=True)
           if t not in known and not any(similar(t, s) for s in seen)]
    now = set(tokens)
    tail = [s for s in seen if s not in now] + list(dict.fromkeys(tokens))  # 这次还看得见的挪到最后，最先忘掉的是早就看不见的
    return MonitorRun(at, True, run_id=reading.run_id, new=new, tail=tail[-SEEN:])


def align(tail: list[str] | None, reading: Reading, at: str) -> MonitorRun:
    """tail：上次记下的最后几段（按时间先后）；None = 第一次。返回这次的记录：新的是哪几段、和上次对上的是哪一段。"""
    if reading.new_at == "any":
        return unseen(tail, reading, at)
    pieces = list(reading.pieces if reading.new_at == "bottom" else reversed(reading.pieces))  # 按时间先后
    tokens = [token(p) for p in pieces]
    if not tail:  # 第一次，或者上次什么都没读到：没东西可对，只记下
        return MonitorRun(at, True, run_id=reading.run_id, first=True, tail=tokens[-TAIL:])
    if not tokens:  # 什么都没读到（窗口还没画出来）：不算新的，也别把记下的冲掉
        return MonitorRun(at, True, run_id=reading.run_id, tail=tail)
    need = min(MIN_MATCH, len(tail))
    # 按顺序找上次记下的那几段在这次的哪里：不要求一段不差地连着（真窗口里认字偶尔多出、漏掉一段，
    # 左右两边差不多高的两段偶尔换个位置），大半按顺序找得到就算对上，最后一段对上的后面才是新的
    blocks = [b for b in SequenceMatcher(None, tail, tokens, autojunk=False).get_matching_blocks() if b.size]
    hit = sum(b.size for b in blocks)
    if hit >= need and hit >= MATCH_SHARE * len(tail):
        p = blocks[-1].b + blocks[-1].size
        # 上次记下的、排在最后一处对上之后的那几段，这次就该紧跟着出现：认错了一两个字也算是它们，不当成新的。
        # 只认「该在这个位置的那一段」，真新来的、碰巧和旧的像的消息排在后面，不会被吞掉
        for old in tail[blocks[-1].a + blocks[-1].size:]:
            if p < len(tokens) and similar(tokens[p], old):
                p += 1
            else:
                break
        return MonitorRun(at, True, run_id=reading.run_id, new=pieces[p:], matched=pieces[p - 1].line(),
                          tail=tokens[-TAIL:])
    # 中间对不上，再看开头是不是正好接着上次的结尾（旧的滚出去了大半，只剩两三段）：位置卡在开头，比中间找两段可靠
    for k in range(min(len(tail), len(tokens)), 1, -1):
        if tokens[:k] == tail[-k:]:
            return MonitorRun(at, True, run_id=reading.run_id, new=pieces[k:], matched=pieces[k - 1].line(),
                              tail=tokens[-TAIL:])
    # 和上次一段都对不上：多半是新的太多，一屏装不下了。看得见的都算新的，标一下前面可能漏了
    return MonitorRun(at, True, run_id=reading.run_id, new=pieces, gap=True, tail=tokens[-TAIL:])


class MonitorLoop:
    """后台一遍遍看所有监控，该读的去读一次，记下结果；on_run(key, 记录) 用来通知界面（以后也通知决策层）。"""

    def __init__(self, watch: WatchPort, store: MonitorStore, *, now: Callable[[], datetime] = datetime.now,
                 on_run: Callable[[str, MonitorRun], None] | None = None) -> None:
        self.watch = watch
        self.store = store
        self.now = now
        self.on_run = on_run
        self.paused = False  # 「全部暂停」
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

    def due(self, m: MonitorSpec, now: datetime) -> bool:
        if m.paused or self.paused or now < self._snooze.get(m.key, now):
            return False
        last = self.store.last(m.key)
        if last is None:
            return True
        elapsed = now - datetime.fromisoformat(last.at)
        if not last.ok:
            return elapsed >= FAIL_GAP
        if m.every_seconds:  # 「一直读」：只截图不动鼠标，可以读得很勤
            return elapsed >= timedelta(seconds=m.every_seconds)
        if m.signal:  # 有变化时：变了就去；一直没看出变化，every_minutes 到了也去看一次（保底）
            return elapsed >= MIN_GAP and (elapsed >= timedelta(minutes=m.every_minutes) or self.watch.signal_changed(m))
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
        if self.on_run:
            self.on_run(m.key, run)
        return run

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

        def loop() -> None:
            while not self._stop.wait(interval):
                self.tick()

        self._thread = threading.Thread(target=loop, name="monitor-loop", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
