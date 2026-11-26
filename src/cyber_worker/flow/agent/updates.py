"""步骤更新：开始一步、目标、做法、进度、操作声、提醒页面刷新"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import suppress

from cyber_worker.engine import choice
from cyber_worker.flow.agent.base import (
    LiveCancelled,
    LiveError,
)
from cyber_worker.flow.agent.common import (
    _on_screen,
)
from cyber_worker.flow.agent.state import (
    OPS_KEEP,
    Run,
    Step,
)
from cyber_worker.flow.media import library
from cyber_worker.flow.workers import SHORT_MAX, Worker

MOVE_GAP = 0.04  # 按着挪的位置最多每这么多秒记一条（中间的只留最新的）


WHY_MAX = 40  # 换掉的策略记下的结果最多几个字（之后每一步告诉模型）


class RunUpdates:
    """LiveRunner 的一部分（mixin）：步骤更新：开始一步、目标、做法、进度、操作声、提醒页面刷新"""

    def _emit(self, kind: str, **payload) -> None:
        """发一条通知事件；没接推送或推送出错都不影响任务本身。"""
        if self.notify is not None:
            with suppress(Exception):
                self.notify(kind, payload)

    def _card(self, w: Worker) -> dict:
        last = w.run.steps[-1].name if w.run and w.run.steps else ""
        return {"id": w.id, "kind": w.kind, "short": w.short, "title": w.title, "icon": w.icon,
                "status": w.run.status if w.run else "", "progress": last, "focus": w.id == self._focus,
                "seen": w.seen, "side": w.side,
                "run": w.run.snapshot() if w.run and w.id != self._focus else None}

    def _rename(self, busy: list[Worker], names: dict) -> None:
        """总管给简称是截原话的帮手起了名字（帮手栏出现时才用得上：两个以上帮手在干）：换上，以后不再改。"""
        with self._lock:
            for w in busy:
                name = str(names.get(w.id) or "").strip()[:SHORT_MAX]
                if w.auto_short and name:
                    w.short, w.auto_short = name, False
                    self.version += 1

    def _tell(self, worker: Worker, text: str) -> str:
        """交给这个帮手：干活时是插话，它问了问题时是回答。"""
        run = worker.run
        with self._lock:
            run.told += 1
            asked = run.status == "waiting"
            at = choice.pick(text, run.options) if asked and run.options else None
            # 只回了个序号（「1」「选二」）：聊天里写选的那一项，单看记录也看得懂；说了别的话就照原话
            self.answered_as = run.options[at]["title"] if at is not None and choice.by_number(text) else text
            run.talk.append({"you": text, "at": len(run.steps), "heard": False, "reply": "",
                             "when": round(time.monotonic() - run.began, 1),  # 过程记录：录像里哪一刻说的
                             "answer": asked,  # answer：回答它问的问题，照常进聊天框
                             "q": run.note if asked else "",  # 答的哪个问题：刷新、别处打开时照记录画「问题 → 你的回答」
                             "shown": self.answered_as})
            worker.last_activity = time.monotonic()
            self.version += 1
        worker.inbox.put(text)
        return run.id

    # ---------- 任务线程 ----------
    def _touch(self) -> None:
        with self._lock:
            self._w.last_activity = time.monotonic()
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
            run.marks = []  # 画面要动了：标注不追着跑，淡出
            self.version += 1
        self._step_began = time.monotonic()
        return step

    def _objective(self, run: Run, d) -> None:
        """模型给的目标、小清单：写到卡片上。第一次定不算「更新」，之后改了页面播「目标更新」。"""
        goal, parts, part_done = getattr(d, "goal", ""), getattr(d, "parts", ()), getattr(d, "part_done", None)
        if not (goal and goal != run.objective) and not parts and part_done is None:
            return
        with self._lock:
            if goal and goal != run.objective:
                run.objective = goal
                run.objective_n += 1
            if parts and not run.parts:
                run.parts = [{"text": t, "done": False} for t in parts]
            if part_done is not None and 1 <= part_done <= len(run.parts):
                run.parts[part_done - 1]["done"] = True
            self.version += 1

    def _strategy(self, run: Run, d, done: list) -> bool:
        """模型报的策略：和现在用的不一样就是换了一种（返回 True，卡片的「第 N 次尝试」也算一次，见 _Attempts）；
        换掉的那种记下最近的结果，之后每一步告诉模型，别绕回去原样再来。同一种反复失败不算换，归 _Stuck 管。"""
        name = getattr(d, "strategy", "")
        if not name or (run.strategies and library.loose(name) == library.loose(run.strategies[-1]["name"])):
            return False
        with self._lock:
            had = bool(run.strategies)
            if had and done:
                run.strategies[-1]["why"] = " ".join(str(done[-1]).split())[:WHY_MAX]
            run.strategies.append({"name": name, "why": ""})
            self.version += 1
        return had  # 第一次报的不算换

    def _speed(self, run: Run, state: str, tps: float | None) -> None:
        """模型的速度（engine.ports.llm.meter_on 报来的）：卡片最底下一行。pre = 读提示速度，tps = 出字速度，
        都留着上一次的；state = read（在读提示）/ out（在出字）/ idle（问完了）。"""
        speed = dict(run.speed)
        if state in ("read", "pre"):
            if tps is not None:
                speed["pre"] = tps
            if state == "read":
                speed["state"] = "read"
        else:
            speed["state"] = state
            if tps is not None:
                speed["tps"] = tps
        if speed != run.speed:
            with self._lock:
                run.speed = speed
                self.version += 1

    def _progress(self, run: Run, progress: dict | None) -> None:
        """工具报进度（卡片上的进度行）：变了才通知页面。"""
        if run.progress == progress:
            return
        with self._lock:
            run.progress = progress
            self.version += 1

    def _op(self, run: Run, kind: str, info: dict) -> None:
        """记一个真实操作（驱动每做一下就报一下）：直播页面和录像按它一下一声。
        按着挪（move）不出声，只带光标在画面上的位置（0–1）：光标跟着走，长按挪开了就换成拖动。"""
        if kind == "move":
            self._moved(run, float(info.get("x", 0.0)), float(info.get("y", 0.0)))
            return
        with self._lock:
            run.ops_n += 1
            run.ops.append({"n": run.ops_n, "kind": kind, "t": time.monotonic(),
                            **{k: v for k, v in info.items() if k in ("label", "text", "dy", "dx", "button")}})
            del run.ops[:-OPS_KEEP]
            self.version += 1

    def _moved(self, run: Run, x: float, y: float) -> None:
        screen = run.screen
        if not screen or not screen[2] or not screen[3]:
            return
        fx, fy = _on_screen(screen, x, y)
        now = time.monotonic()
        with self._lock:
            last = run.ops[-1] if run.ops else None
            run.ops_n += 1
            o = {"n": run.ops_n, "kind": "move", "t": now, "x": round(fx, 5), "y": round(fy, 5)}
            if last is not None and last["kind"] == "move" and now - last["t"] < MOVE_GAP:
                run.ops[-1] = {**o, "t": last["t"]}  # 挪得太密：只留最新的位置（换新编号，页面才知道又动了）
            else:
                run.ops.append(o)
                del run.ops[:-OPS_KEEP]
            self.version += 1

    def _wire(self, run: Run, driver) -> None:
        """让驱动的每个真实操作都记到这件事上（换了驱动、换了一件事都重新接）。"""
        if driver is not None and hasattr(driver, "on_op"):
            driver.on_op = lambda kind, info, run=run: self._op(run, kind, info)

    def _quietly(self, fn: Callable[[], None]) -> None:
        """标注线：停下（取消）就不再标，不把错误抛到别的线程里。"""
        with suppress(LiveCancelled, LiveError, self._cancel_error):
            fn()

    def _phase(self, run: Run, phase: str) -> None:
        """在等模型还是在动手：变了才通知页面。"""
        if run.phase != phase:
            with self._lock:
                run.phase = phase
                self.version += 1

    def _finish_step(self, run: Run) -> None:
        if run.steps and run.steps[-1].sec is None:
            run.steps[-1].sec = round(time.monotonic() - self._step_began, 1)
