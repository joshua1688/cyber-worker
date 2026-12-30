"""助手窗里的聊天记录：记一条、按页取、清空和撤销、改已经留下的卡片。"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cyber_worker.automation.agent import recall as run_recall
from cyber_worker.automation.agent import transcript_search
from cyber_worker.automation.agent.chat_log import PAGE, PAGE_MAX, RECENT, ChatLog, stamped
from cyber_worker.automation.agent.loop import HISTORY
from cyber_worker.automation.media import library

QUOTE_LEAD = 3  # 跳到引用的原话时，它上面再带几条


def _order(entries: list[dict]) -> list[dict]:
    return sorted(entries, key=lambda e: e["at"])


def _move(cards: list[dict], swaps: dict[str, str], old: Path, new: Path) -> None:
    """卡片里指着旧位置的换成新的。「旧名 → 新名」那种设置卡片是记录，不改。"""
    for card in cards:
        if card.get("kind") == "settings":
            continue
        for row in card.get("items") or [] if card.get("kind") == "files" else []:
            if row.get("path") == str(old):
                row["name"] = new.stem
        library.swap_paths(card, swaps)


class Transcript:
    # 用到的 LiveRunner 的东西
    _lock: threading.Lock
    _history: list[tuple[str, str]]
    _workers: dict
    _queued: list
    _video_queue: list
    _last_was_task: bool
    _prev: dict | None
    _next_offer: dict | None
    _next_turn: int
    version: int
    video_dir: Path | None
    _busy: Callable[[], list]
    _closing: bool
    _points: dict[str, dict]
    _claim_points: Callable[[set[str]], dict[str, dict]]

    def _transcript_init(self) -> None:
        self._transcript: list[dict] = []  # 最近的记录（做完的任务、它主动说的话……），按你说话的先后
        self.chat_log: ChatLog | None = None  # 存全部记录：重启后接着用，往上翻也从这里取（工作室给）
        self.on_kept: Callable[[str], None] | None = None  # 聊天里有新的了（参数是哪一种）：推给开着的页面，手机和电脑一起更新
        self._points = {}
        self._cleared: tuple | None = None  # 刚清空的聊天记录（撤销用，只留最近一次）

    def transcript(self) -> list[dict]:
        """最近的记录，按先后：{"kind": "run", "run": 做完时的样子} / {"kind": "reach", "text": 它主动说的话}……
        还在干的帮手占好自己的位置（kind active）：页面接上它时卡片放在这里，不排到最后。"""
        with self._lock:
            live = [{"kind": "active", "id": w.run.id, "at": w.run.began} for w in self._busy()]
            return _order([*self._transcript, *live])

    def waiting_words(self) -> list[dict]:
        """说了、还排着队没轮到的话：每一页都标「排队中」。"""
        with self._lock:
            return [{"text": text, "video": video} for video, waiting in ((False, self._queued), (True, self._video_queue))
                    for text, _ in waiting]

    def transcript_page(self, before: str = "", limit: int = PAGE) -> tuple[list[dict], bool]:
        """一页记录（早的在前）和还有没有更早的。before 空 = 最新的一页（带上正在干的），否则是那一条之前的。"""
        limit = max(1, min(limit, PAGE_MAX))
        if before:
            if self.chat_log is not None:
                return self.chat_log.page(before, limit)
            with self._lock:
                at = next((i for i, e in enumerate(self._transcript) if e["id"] == before), 0)
                return self._transcript[max(0, at - limit):at], at > limit
        items = self.transcript()
        kept = [e for e in items if e["kind"] != "active"]
        shown = {e["id"] for e in kept[-limit:]}
        more = len(kept) > limit
        if not more and kept and self.chat_log is not None:
            more = bool(self.chat_log.page(kept[0]["id"], 1)[0])
        return [e for e in items if e["kind"] == "active" or e["id"] in shown], more

    def transcript_days(self, skip: str = "") -> dict[str, str]:
        """聊过的日子（YYYY-MM-DD，本地时间）→ 那天最早一条的编号，早的在前。skip：这一种（kind）不算。"""
        if self.chat_log is not None:
            rows = self.chat_log.firsts(skip)
        else:
            with self._lock:
                rows = [(e["id"], e["when"]) for e in self._transcript if e["kind"] != skip]
        days: dict[str, str] = {}
        for entry, when in rows:
            days.setdefault(time.strftime("%Y-%m-%d", time.localtime(when)), entry)
        return days

    def transcript_until_quote(self, before: str, words: str) -> tuple[list[dict], bool] | None:
        """从引用的原话（before 之前离得最近的一处）到 before 之间的全部记录，和还有没有更早的。没找到返回 None。"""
        wanted = transcript_search.normalize(words)
        if not (before and wanted):
            return None
        got: list[dict] = []
        more = True
        while more:
            items, more = self.transcript_page(before, PAGE_MAX)
            if not items:
                break
            got = items + got
            hit = next((i for i in range(len(items) - 1, -1, -1) if transcript_search.says(items[i], wanted)), None)
            if hit is not None:
                start = max(0, hit - QUOTE_LEAD)
                return got[start:], more or start > 0
            before = items[0]["id"]
        return None

    def _keep(self, entry: dict, at: float | None = None) -> str:
        """记一条进聊天记录，返回它的编号。at：按你说话的先后排（一件事按开始的时候算，不按做完的时候），默认现在。"""
        entry = stamped(entry, at)
        with self._lock:
            self._transcript = _order([*self._transcript, entry])[-RECENT:]
        self._persist()
        self._tell_pages(entry["kind"])
        return entry["id"]

    def keep_entry(self, entry: dict) -> str:
        """往聊天里放一条（不是哪件事的结果）：开着的页面都会画出来。"""
        return self._keep(entry)

    def link_workflow(self, run, workflow_id: str) -> None:
        """交差以后才存好的工作流：编号补到这件事和它的聊天记录上，页面在回答下面给出链接。"""
        with self._lock:
            run.workflow_id = workflow_id
            for e in self._transcript:
                if (e.get("run") or {}).get("id") == run.id:
                    e["run"]["workflow_id"] = workflow_id
            self.version += 1
        self._persist()

    def _tell_pages(self, kind: str) -> None:
        if self.on_kept is not None:
            self.on_kept(kind)

    def _persist(self) -> None:
        """聊天记录、最近几轮、正在做的事写到硬盘（接了 chat_log 时）。"""
        if self.chat_log is None or self._closing:  # 正在退出：存着的「正在做」留给下次接着做
            return
        with self._lock:
            transcript = json.loads(json.dumps(self._transcript, ensure_ascii=False, default=str))  # 拷一份再慢慢写
            history = list(self._history)
            active = [{"id": w.run.id, "text": w.run.text,
                       "task": bool(w.run.task or w.run.steps or w.run.live)} for w in self._busy()]
        self.chat_log.save(transcript, history, active)

    def restore_chat(self) -> None:
        """启动时读回上次的聊天记录（上次做到一半的事变成一句提醒）。"""
        if self.chat_log is None:
            return
        self._points = self._claim_points(self.chat_log.active())
        transcript, history = self.chat_log.load(self._points)
        with self._lock:
            self._transcript = _order([*transcript, *self._transcript])[-RECENT:]
            self._history = [*history, *self._history][-HISTORY:]
            self.version += 1
        self._persist()  # 打断的那件已经说过了：不再每次启动都说

    def can_restore_chat(self) -> bool:
        return self._cleared is not None

    def clear_chat(self, force: bool = False) -> bool:
        """清空聊天记录：窗口里的、硬盘上的、模型记得的最近几轮一起清（两边一致）。手上有活时不清，返回 False
        （force：已经答应了、正在交差的那件事清的，这期间刚来的新活不拦）。
        清掉的留一份，clear_undo 能原样放回（只留最近一次）。记忆、经验不在这里，不受影响。"""
        with self._lock:
            if not force and (self._busy() or self._queued or self._video_queue):
                return False
            self._cleared = (self._transcript, self._history, self._last_was_task, self._prev)
            self._transcript, self._history, self._last_was_task, self._prev = [], [], False, None
            self._next_offer = None
            self._next_turn += 1
            self.version += 1
        if self.chat_log is not None:
            self.chat_log.clear()
        self._persist()
        return True

    def clear_undo(self) -> bool:
        """撤销刚才的清空：放回清掉的，清空以后新说的接在后面。没有可撤销的返回 False。"""
        with self._lock:
            kept = self._cleared
            if kept is None:
                return False
            self._cleared = None
            transcript, history, last_task, prev = kept
            self._transcript = _order([*transcript, *self._transcript])[-RECENT:]
            self._history = [*history, *self._history][-HISTORY:]
            if not self._history[len(history):]:  # 清空以后还没说过话：接着说的话照原来那样接上
                self._last_was_task, self._prev = last_task, prev
            self.version += 1
        if self.chat_log is not None:
            self.chat_log.undo_clear()
        self._persist()
        return True

    def _older(self, text: str) -> list[dict]:
        """内存里已经没有的、含这段字的旧记录。"""
        if self.chat_log is None:
            return []
        with self._lock:
            recent = {e["id"] for e in self._transcript}
        return [e for e in self.chat_log.containing(text) if e["id"] not in recent and e.get("run")]

    def mark_card(self, card_id: str, **fields) -> None:
        """改一张结果卡片（「设置改了」点了撤销）：正在做的、做完留在聊天记录里的都改，刷新后还是这样。"""
        def mark(cards: list[dict]) -> None:
            for c in cards:
                if c.get("id") == card_id:
                    c.update(fields)
        with self._lock:
            for w in self._workers.values():
                if w.run is not None:
                    mark(w.run.cards)
            for e in self._transcript:
                mark((e.get("run") or {}).get("cards") or [])
            self.version += 1
        self._persist()
        if older := self._older(card_id):
            for e in older:
                mark(e["run"].get("cards") or [])
            self.chat_log.rewrite(older)  # type: ignore[union-attr]

    def video_moved(self, old: Path, new: Path) -> None:
        """视频库里的一个视频改了名、换了文件夹：聊天里的卡片还指着旧位置，跟着改，照样点得开。"""
        if self.video_dir is None:
            return
        swaps = library.moved_paths(Path(self.video_dir), old, new)
        with self._lock:
            for w in self._workers.values():
                if w.run is not None:
                    _move(w.run.cards, swaps, old, new)
            for e in self._transcript:
                _move((e.get("run") or {}).get("cards") or [], swaps, old, new)
            self.version += 1
        self._persist()
        if older := self._older(old.stem):
            for e in older:
                _move(e["run"].get("cards") or [], swaps, old, new)
            self.chat_log.rewrite(older)  # type: ignore[union-attr]

    def recall(self, run_id: str) -> str:
        """某件事的一句说明（目标、做成没有、为什么、最后几步）：聊天软件里引用到它时给助手看。"""
        with self._lock:
            for w in self._workers.values():
                if w.run is not None and w.run.id == run_id:
                    return run_recall.describe(w.run.snapshot())
            for e in reversed(self._transcript):
                r = e.get("run")
                if r and r.get("id") == run_id:
                    return run_recall.describe(r)
        return next((run_recall.describe(e["run"]) for e in self._older(run_id) if e["run"].get("id") == run_id), "")
