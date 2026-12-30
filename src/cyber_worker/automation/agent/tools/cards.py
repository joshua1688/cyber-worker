"""牌类：比大小、出完牌赢的（斗地主、跑得快）交给程序自己打：认牌桌、按规则和搜索出牌、点牌。

每手都问模型来不及出牌倒计时：这是后台任务，模型只管开始、等它打完、听用户的话。
"""

from __future__ import annotations

import re
import threading
import traceback
from collections.abc import Callable
from typing import Any

from cyber_worker.automation.agent.base import Driver, LiveCancelled
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import Job, Run
from cyber_worker.automation.cards.player import CardPlayer, summary
from cyber_worker.automation.cards.seen import TextTable, VisionTable
from cyber_worker.automation.cards.suits import suit_book
from cyber_worker.automation.workers import short_of
from cyber_worker.engine.cards.rules import RuleSet, known
from cyber_worker.engine.cards.rules.base import KIND_WORDS
from cyber_worker.engine.cards.rules.book import apply, entries_of

CARD_ROUNDS, CARD_ROUNDS_MAX = 1, 10
CARDS_AS_TEXT = 5  # 控件里能读出这么多张牌：牌写成了文字，不用截图认


def written_rules(raw: dict, name: str) -> RuleSet | None:
    """模型写的规则：缺的用常见说法补上，整副牌写错（张数不够发）就不用。"""
    try:
        rules = RuleSet.from_json({**raw, "name": name})
    except (TypeError, ValueError):
        return None
    if not rules.deck:
        rules.deck = tuple(sorted([r for r in range(3, 16) for _ in range(4)] + [16, 17]))
    if len(rules.deck) < rules.players * rules.hand_size or not rules.kinds:
        return None
    return rules


def table_for(driver: Driver, ocr, suits=None):
    """牌写成控件文字就读控件，否则截图认（suits = 这款游戏的花色本）。都不行 None。"""
    try:
        texts = [t for _r, t in driver.elements()]
    except Exception:  # noqa: BLE001 —— 读不到控件就当没有
        texts = []
    cards = [t for t in texts if re.fullmatch(r"[♠♥♣♦](?:10|[2-9AJQK])(?:（选中）)?|[大小]王(?:（选中）)?", t.strip())]
    if len(cards) >= CARDS_AS_TEXT:
        return TextTable(driver)
    if ocr is None or not hasattr(driver, "capture"):
        return None
    return VisionTable(driver, ocr, suits)


class CardTools:
    """LiveRunner 的一部分（mixin）：牌类游戏自己打。"""

    ocr_engine: Any
    rule_book: Any
    thing_book: Any
    version: int
    _lock: Any
    _w: Any
    _icons: dict[str, str]
    _job_seq: int
    _jobs: dict[str, Job]
    _notices: list[str]
    _begin: Callable[..., Any]
    _touch: Callable[[], None]
    _bound: Callable[..., Callable[[], None]]
    _running_jobs: Callable[[], list[Job]]
    _sleep: Callable[[float], None]

    def _start_cards(self, run: Run, d, driver: Driver) -> str:
        if busy := self._running_jobs():
            return f"play_cards 失败：{busy[0].id} 还在跑，用 wait_agent 等它，或者先 job_kill"
        name = driver.app_name()
        table = table_for(driver, self.ocr_engine, suit_book(self.thing_book, name))
        if table is None:
            return "play_cards 失败：画面上认不出牌桌（这里还不能截图认牌）。用 fail 照实说"
        rules = known(name) or known(str(d.args.get("game") or ""))
        if rules is None and isinstance(d.args.get("rules"), dict):  # 模型照规则写的一份
            rules = written_rules(d.args["rules"], str(d.args.get("game") or name))
        book = self.rule_book
        if rules is not None and book is not None:  # 规则本里你改过的、以前游戏拒过的，照着打
            rules = apply(rules, book.offer(name, entries_of(rules)))
        rounds = max(1, min(int(d.args.get("rounds") or CARD_ROUNDS), CARD_ROUNDS_MAX))
        with self._lock:
            me = self._w
            me.kind, me.icon = "game", self._icons.get("game", me.icon)
            if me.auto_short:
                me.short = short_of(name)
        how = rules.name if rules else "游戏自带的提示"
        step = self._begin(run, f"开始打「{name}」（{rounds} 局）", d.think, "click")
        self._job_seq += 1
        job = Job(f"cards{self._job_seq}", f"打「{name}」，共 {rounds} 局（按{how}出牌）", step)
        job.unit, job.on_screen = "手", True

        def say(text: str) -> None:
            job.step.think = text[:200]
            self._touch()

        def work() -> None:
            status = "failed"
            try:
                player = CardPlayer(table, rules, say, job.stop.is_set, sleep=self._card_sleep(job),
                                    on_refused=self._learn_refused(name))
                logs = player.play(rounds)
                job.scores = [g.plays for g in logs]
                job.result = summary(logs) if logs else "一局都没打完"
                status = "stopped" if job.stop.is_set() else "done"
            except LiveCancelled:
                status, job.result = "stopped", "你点了停下"
            except Exception as e:  # noqa: BLE001 —— 后台线程：出错也要发完成通知
                traceback.print_exc()
                job.result = f"打牌时停下了：{e}"
            finally:
                word = {"done": "打完了", "failed": "没打成", "stopped": "停掉了"}.get(status, status)
                with self._lock:
                    job.status = status
                    self._notices.append(f"{job.id}（{job.title}）{word}：{job.result}")
                    self.version += 1

        job.thread = threading.Thread(target=self._bound(self._w, work), daemon=True, name=job.id)
        with self._lock:
            self._jobs[job.id] = job
        job.thread.start()
        return (f"已在后台开始：任务 {job.id}，{job.title}。程序会等它，用户插话、打完都会叫醒你；"
                "用户要停或要做别的事，先 job_kill")

    def _learn_refused(self, program: str) -> Callable[[str], None]:
        """游戏不认的牌型记进规则本（游戏的真实反应，你改过的不动）：下回开局就不出了。"""
        def learn(kind: str) -> None:
            if self.rule_book is None:
                return
            try:
                self.rule_book.set_option(program, "kinds", KIND_WORDS.get(kind, kind), False, by="seen")
            except (KeyError, ValueError):
                pass
        return learn

    def _card_sleep(self, job: Job):
        def nap(seconds: float) -> None:
            if job.stop.wait(seconds):
                raise LiveCancelled()
            while job.paused:  # 你接手操作：等你交还
                if job.stop.wait(0.3):
                    raise LiveCancelled()
        return nap


@tool("play_cards", window=True)
def _do_play_cards(rt, c: Turn) -> None:
    c.done.append(rt._start_cards(c.run, c.d, c.driver))
    c.acted = True
