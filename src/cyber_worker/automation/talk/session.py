"""一次语音对话：一直在听，你停顿就先认字、先想先合成（扣着不放），确定你说完了马上出声；它在说时你开口就让你说。

三条线程：收声音的（feed 只入队）、听的（_listen，断句和识别）、每轮回答一条（Turn）。状态都在 _lock 里改。
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import numpy as np

from cyber_worker.engine.ports.talk import Emit
from cyber_worker.engine.spoken import Part
from cyber_worker.engine.turn_taking import DOUBT, TurnTaker, backchannel, echo_of, hold_for

log = logging.getLogger(__name__)

RATE = 16_000
FRAME = 512               # 一次看多少个采样（32 毫秒）
LEAD = int(0.5 * RATE / FRAME)   # 帧：开口前的这一点也带上，第一个字的声母常常很轻
LONGEST = int(60 * RATE / FRAME)  # 帧：一口气说这么久，只认最近的这些
UNHEARD = 0.4             # 秒：这一轮它才放出这么一点你又接着说了，算你上一句没说完，两句并成一句重新想
AFTER_TALK = 0.8          # 秒：都安静这么久了，才说干活那边的消息
SETTLE = 1.5              # 秒：声音都交给页面了却没再报放到哪：当放完了
SLOW = 2.5                # 秒：放出来以后这么久还没想出第一句（模型正忙），先应一声
HOLD_ON = "稍等，我想想。"
SORRY = "刚才没连上，你再说一遍。"


@dataclass
class Turn:
    """它的一轮回答。放出来（released）以前页面什么都不知道，作废了不留痕迹。"""
    id: int
    said: str
    stop: threading.Event = field(default_factory=threading.Event)
    waiting: list[Part] = field(default_factory=list)
    clauses: list[tuple[str, float]] = field(default_factory=list)  # 每句字和它从第几秒开始放
    sent: float = 0.0       # 秒：交给页面的声音
    played: float = 0.0
    released: bool = False
    finished: bool = False  # 都想好、合成好了
    acted: bool = False     # 已经交去干活
    notice: bool = False    # 念的是干活那边的消息，聊天里已经有了
    ended_at: float = 0.0   # 你说完的时刻
    first: bool = False
    moved: float = 0.0      # 页面上次报进度的时刻
    due: float = 0.0        # 到这个时刻还没有第一句，先应一声；0 = 不用
    filler: float = 0.0     # 秒：先应的那一声多长，不算回答

    @property
    def text(self) -> str:
        return "".join(t for t, _ in self.clauses)

    def heard(self) -> str:
        """真正放出来的那些字：被打断的那句按放了多少估。"""
        out = ""
        for i, (text, start) in enumerate(self.clauses):
            end = self.clauses[i + 1][1] if i + 1 < len(self.clauses) else self.sent
            if self.played <= start:
                break
            share = min(1.0, (self.played - start) / (end - start)) if end > start else 1.0
            out += text[:max(1, round(len(text) * share))]
        return out


class TalkSession:
    def __init__(self, *, speech_prob: Callable[[np.ndarray], float], transcribe: Callable[[np.ndarray], str],
                 respond: Callable[[str, threading.Event, bool], Iterator[Part]], act: Callable[[str, str, str], str],
                 record: Callable[[str, str], object], read: Callable[[str, threading.Event], Iterator[Part]], emit: Emit,
                 out_rate: int, finished: Callable[[np.ndarray], float], clock: Callable[[], float] = time.monotonic) -> None:
        """respond(你说的, stop, 是不是打断它插进来的) 想怎么回，不能有副作用；
        act(你说的, 应的一句, 要做什么) 真去做，返回要马上说的一句（没有是空）；
        record(你说的, 它说的) 记进聊天；read(一段字, stop) 照着念；
        finished(你这句的声音) 听语气说完了的可能性（0–1）。"""
        self._prob, self._transcribe, self._respond, self._act = speech_prob, transcribe, respond, act
        self._record, self._read, self._emit, self._out_rate, self._clock = record, read, emit, out_rate, clock
        self._finished = finished
        self._lock = threading.RLock()
        self._frames: queue.Queue[np.ndarray | None] = queue.Queue()
        self._rest = np.zeros(0, np.float32)
        self._taker = TurnTaker()
        self._lead: deque[np.ndarray] = deque(maxlen=LEAD)
        self._voice: deque[np.ndarray] = deque(maxlen=LONGEST)
        self._before = ""             # 上一句没说完、并过来的
        self._draft: Turn | None = None
        self._now: Turn | None = None  # 放出来的那一轮
        self._ducked = False
        self._cut_in = False          # 正在说的这句是打断它插进来的
        self._count = 0
        self._notices: deque[str] = deque()
        self._quiet_since = clock()
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._listen, daemon=True, name="talk-listen")
        self._thread.start()

    # ---- 外面叫的 ----
    def feed(self, pcm: bytes) -> None:
        self._rest = np.concatenate([self._rest, np.frombuffer(pcm[:len(pcm) // 2 * 2], "<i2").astype(np.float32) / 32768])
        while len(self._rest) >= FRAME:
            self._frames.put(self._rest[:FRAME])
            self._rest = self._rest[FRAME:]

    def played(self, turn: int, seconds: float) -> None:
        with self._lock:
            now = self._now
            if now is not None and now.id == turn:
                now.played = max(now.played, min(seconds, now.sent))
                now.moved = self._clock()

    def notice(self, text: str) -> None:
        if text.strip():
            self._notices.append(text.strip())

    def close(self) -> None:
        self._closed.set()
        self._frames.put(None)
        with self._lock:
            self._drop_draft()
            self._cut(quietly=True)

    # ---- 听 ----
    def _listen(self) -> None:
        while (frame := self._frames.get()) is not None:
            if self._closed.is_set():
                return
            try:
                self._hear(frame)
            except Exception:
                log.exception("语音对话：这一段没处理好")
                self._forget()

    def _hear(self, frame: np.ndarray) -> None:
        heard = self._taker.feed(self._prob(frame), FRAME / RATE)
        if self._taker.talking or heard == "end":
            self._voice.append(frame)
        else:
            self._lead.append(frame)
        if heard:
            getattr(self, f"_on_{heard}")()
        if not self._taker.talking:
            self._settle()

    def _on_start(self) -> None:
        self._voice.clear()
        self._voice.extend(self._lead)  # 开口那几帧也在里面
        self._lead.clear()
        with self._lock:
            if self._speaking():
                self._ducked = True
                self._emit({"type": "duck", "on": True})
            else:
                self._emit({"type": "hearing"})

    def _on_long(self) -> None:
        """它在说，你说了一阵还没停：不等你停就先看看是不是真要插话。"""
        if self._ducked and self._means_it(self._words()):
            self._give_way()

    def _on_pause(self) -> None:
        words = self._words()
        if self._ducked:
            if not self._means_it(words):
                self._forget()  # 应一声、咳嗽、它自己的回声：接着说它的
                return
            self._give_way()
        if not words:
            self._taker.hold = DOUBT
            return
        finished = self._finished(np.concatenate(self._voice))
        with self._lock:
            said = self._before + words
            self._taker.hold = hold_for(said, finished)
            self._emit({"type": "heard", "text": said, "final": False})
            if self._draft is None or self._draft.said != said:
                self._drop_draft()
                cut_in = self._cut_in
                self._draft = self._begin(said, lambda said, stop: self._respond(said, stop, cut_in))

    def _on_resume(self) -> None:
        with self._lock:
            self._drop_draft()

    def _on_end(self) -> None:
        self._voice.clear()
        self._quiet_since = self._clock()
        with self._lock:
            draft, self._draft, self._before, self._cut_in = self._draft, None, "", False
            if draft is None:
                self._emit({"type": "listening"})
                return
            draft.ended_at = self._clock() - self._taker.hold
            self._emit({"type": "heard", "text": draft.said, "final": True})
            self._release(draft)

    def _words(self) -> str:
        return self._transcribe(np.concatenate(self._voice)).strip() if self._voice else ""

    def _means_it(self, words: str) -> bool:
        now = self._now
        return bool(words) and not backchannel(words) and not (now is not None and echo_of(words, now.text))

    def _forget(self) -> None:
        """刚才那点声音不算。"""
        self._taker.reset()
        self._voice.clear()
        with self._lock:
            self._drop_draft()
            if self._ducked:
                self._ducked = False
                self._emit({"type": "duck", "on": False})

    # ---- 说 ----
    def _speaking(self) -> bool:
        now = self._now
        return now is not None and not (now.finished and now.played >= now.sent - 0.05)

    def _begin(self, said: str, make: Callable[[str, threading.Event], Iterator[Part]], notice: bool = False) -> Turn:
        self._count += 1
        turn = Turn(self._count, said, notice=notice)
        threading.Thread(target=self._make, args=(turn, make), daemon=True, name=f"talk-{turn.id}").start()
        return turn

    def _make(self, turn: Turn, make: Callable[[str, threading.Event], Iterator[Part]]) -> None:
        try:
            for part in make(turn.said, turn.stop):
                self._put(turn, part)
        except Exception:
            log.exception("语音对话：这一轮没想出来")
            if not turn.stop.is_set() and not turn.text:
                self._put(turn, Part(SORRY))
        with self._lock:
            turn.finished = True
            if turn.released and not turn.stop.is_set():
                self._emit({"type": "answered", "turn": turn.id})

    def _put(self, turn: Turn, part: Part) -> None:
        with self._lock:
            if turn.stop.is_set():
                return
            if turn.released:
                self._deliver(turn, part)
            else:
                turn.waiting.append(part)

    def _release(self, turn: Turn) -> None:
        self._now, turn.released, turn.moved = turn, True, self._clock()
        turn.due = 0.0 if turn.notice else turn.moved + SLOW
        self._emit({"type": "thinking", "turn": turn.id, "notice": turn.notice})
        for part in turn.waiting:
            self._deliver(turn, part)
        turn.waiting = []
        if turn.finished:
            self._emit({"type": "answered", "turn": turn.id})

    def _hold_on(self, turn: Turn) -> None:
        """只有声音，不进聊天、不算回答。合成的工夫里答案来了就不说了。"""
        try:
            sound = b"".join(p.sound for p in self._read(HOLD_ON, turn.stop))
        except Exception:
            log.exception("语音对话：先应一声没念出来")
            return
        with self._lock:
            if sound and not (turn.stop.is_set() or turn.clauses or turn.finished or turn.acted):
                turn.filler = len(sound) / 2 / self._out_rate
                turn.sent += turn.filler
                turn.moved = self._clock()
                self._emit((turn.id, sound))

    def _deliver(self, turn: Turn, part: Part) -> None:
        if part.text:
            turn.clauses.append((part.text, turn.sent))
            self._emit({"type": "say", "turn": turn.id, "text": part.text})
        if part.sound:
            if not turn.first:
                turn.first = True
                if turn.ended_at:
                    log.info("语音对话：说完 → 出声 %.2f 秒", self._clock() - turn.ended_at)
            turn.sent += len(part.sound) / 2 / self._out_rate
            turn.moved = self._clock()
            self._emit((turn.id, part.sound))
        if part.intent:
            turn.acted = True
            threading.Thread(target=self._do, args=(turn, part.intent), daemon=True, name="talk-act").start()

    def _do(self, turn: Turn, intent: str) -> None:
        try:
            self.notice(self._act(turn.said, turn.text, intent))
        except Exception as e:
            log.exception("语音对话：没派出去")
            self.notice(str(e) or "这件事没派出去，再说一遍试试。")

    def _drop_draft(self) -> None:
        if self._draft is not None:
            self._draft.stop.set()
            self._draft = None

    def _give_way(self) -> None:
        """让你说：停下来，才开口就被接上的那轮不算，和你现在说的并成一句。"""
        with self._lock:
            self._ducked = False
            now = self._now
            merge = now is not None and not (now.acted or now.notice) and now.played < now.filler + UNHEARD
            if merge and now is not None:
                self._before = now.said
                now.clauses = []
            self._cut_in = now is not None and not merge
            self._cut(quietly=merge)
            self._emit({"type": "hearing"})

    def _cut(self, quietly: bool = False) -> None:
        """停掉正在说的，记下你真正听到的。quietly：不通知页面留下半句（并掉、关掉了）。"""
        now, self._now = self._now, None
        if now is None:
            return
        now.stop.set()
        self._emit({"type": "stop", "turn": now.id, "drop": quietly})
        self._keep(now, now.heard())

    def _keep(self, turn: Turn, heard: str) -> None:
        if heard and not turn.acted and not turn.notice:  # 派了活的，那件事自己会进聊天
            threading.Thread(target=self._record, args=(turn.said, heard), daemon=True, name="talk-record").start()

    def _settle(self) -> None:
        """没人在说话的时候：这一轮放完了就记下来；安静够久了说一条攒着的消息。"""
        with self._lock:
            now, at = self._now, self._clock()
            if now is not None:
                if now.due and at >= now.due and not (now.clauses or now.finished or now.acted):
                    now.due = 0.0
                    threading.Thread(target=self._hold_on, args=(now,), daemon=True, name="talk-hold").start()
                stuck = now.finished and at - now.moved > SETTLE + max(0.0, now.sent - now.played)
                if self._speaking() and not stuck:
                    return
                self._now, self._ducked, self._quiet_since = None, False, at
                self._keep(now, now.text)
                self._emit({"type": "listening"})
            if self._notices and self._draft is None and at - self._quiet_since >= AFTER_TALK:
                turn = self._begin(self._notices.popleft(), self._read, notice=True)
                self._release(turn)
