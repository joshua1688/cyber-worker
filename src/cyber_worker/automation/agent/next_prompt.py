"""做完一件事以后，在后台猜用户的下一句（engine/next_prompt），猜好了推给页面：一条写进输入框，几条给选项。

只跟着刚做完的这一件：用户又说话了、又有帮手在干活，就作废。连着几次没人用就少猜，用了一次就恢复。"""

from __future__ import annotations

import threading
from collections.abc import Callable

from cyber_worker.engine import choice
from cyber_worker.engine.next_prompt import NextPrompt, same_request
from cyber_worker.engine.ports.llm import LLMCancelled

IGNORED_MAX = 4  # 连着这么多次没用：开始少猜
EVERY = 3        # 少猜的时候，每几件事猜一次


class NextPrompts:
    # 用到的 LiveRunner 的东西
    _lock: threading.Lock
    _history: list[tuple[str, str]]
    _transcript: list[dict]
    _sources: dict[str, str]
    _busy: Callable[[], list]
    _persist: Callable[[], None]
    _upkeep: Callable[..., Callable[[], None]]
    _ask_aside: Callable[..., NextPrompt | None]

    def _next_init(self) -> None:
        # (最近几轮, 做的过程) → 猜的下一句；工作室接上模型
        self.predict_next: Callable[[tuple, tuple], NextPrompt | None] | None = None
        self.on_next: Callable[[dict], None] | None = None  # 猜好了：推给页面（工作室接上 hub）
        self._next_offer: dict | None = None  # 现在摆着的 {id, suggest, options}：页面重开时照着画
        self._next_turn = 0      # 用户说了几句：猜的时候他又说话了，这次就作废
        self._next_ignored = 0   # 连着几次给了没用
        self._next_rested = 0    # 少猜的时候已经歇了几件

    def next_offer(self) -> dict | None:
        return self._next_offer

    def _heed_next(self, text: str) -> str:
        """用户说话了：摆着的线索收掉，记下用没用。回的是选项的序号就换成那一句。"""
        with self._lock:
            offer, self._next_offer = self._next_offer, None
            self._next_turn += 1
            if offer is None:
                return text
            options = [{"title": o} for o in offer["options"]]
            at = choice.pick(text, options) if options and choice.by_number(text) else None
            if at is not None:
                text = offer["options"][at]
            used = any(same_request(text, x) for x in (offer["suggest"], *offer["options"]) if x)
            self._next_ignored = 0 if used else self._next_ignored + 1
            self._next_rested = 0
        return text

    def _drop_next(self) -> None:
        with self._lock:
            self._next_offer = None
            self._next_turn += 1

    def _offer_next(self, run_id: str, text: str, trace: list[str]) -> None:
        """刚做完 run_id 这件：后台猜一次。聊天软件里说的不猜（那边没有输入框可写）。"""
        if self.predict_next is None or text in self._sources:
            return
        with self._lock:
            if self._next_ignored >= IGNORED_MAX and self._next_rested < EVERY - 1:
                self._next_rested += 1
                return
            self._next_rested = 0
            turn, history = self._next_turn, tuple(self._history)
        if self._busy():
            return
        threading.Thread(target=self._upkeep(self._guess_next, run_id, turn, history, tuple(trace)),
                         daemon=True, name="next-prompt").start()

    def _guess_next(self, run_id: str, turn: int, history: tuple, trace: tuple) -> None:
        try:
            got = self._ask_aside(self.predict_next, history, trace) if self.predict_next is not None else None
        except LLMCancelled:  # 你已经说了下一句：不用猜了
            return
        if got is None:  # 没答上来（连不上、超时）：不记，和「想过了、没有下一步」分得开
            return
        offer = {"id": run_id, "suggest": got.suggest, "options": list(got.options)}
        with self._lock:
            for e in self._transcript:  # 跟着这件事存下来（空的也存）：事后看猜得准不准
                if e.get("kind") == "run" and e["run"].get("id") == run_id:
                    e["run"]["next"] = {"suggest": got.suggest, "options": list(got.options)}
            fresh = bool(got) and turn == self._next_turn
        self._persist()
        if not fresh or self._busy():
            return
        with self._lock:
            if turn != self._next_turn:
                return
            self._next_offer = offer
        if self.on_next is not None:
            self.on_next(offer)
