"""把梗库接到助手上：闲聊时检索；库里没有的后台去查；每天搜一次最近流行的。"""

from __future__ import annotations

import datetime
import logging
import threading
import time

from cyber_worker.engine.fuzzy import normalize
from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.engine.ports.web import WebUnavailable
from cyber_worker.engine.voice.meme_learn import TREND_MAX, NotCovered, look_up, trending
from cyber_worker.engine.voice.memes import MemeBook

log = logging.getLogger(__name__)
CHECKED = "checked"  # RecordStore 里另一份：上次搜流行梗是哪天、查过哪些句子
TRIED_KEPT = 300
PAUSE = 20.0  # 一句一句隔开搜，免得搜索引擎嫌太勤
FIRST_WAIT = 300  # 开机先让别的事做完
EVERY = 3600  # 隔多久看一次今天搜过没有
ERRORS = (LLMUnavailable, LLMError, LLMTooLong, WebUnavailable)


class MemeKit:
    def __init__(self, app, live) -> None:
        """live()：助手（用它的上网查和后台排队）；还没起来返回 None。"""
        self.app, self.live = app, live
        self.book = MemeBook(app.meme_store)
        self._asked: set[str] = set()  # 这次开机查过的，查不到也不反复查

    def unknown(self, said: str) -> None:
        """像是梗、库里又没有：后台查出处记下来，这一句照常先回。"""
        key, live = normalize(said), self.live()
        if live is None or live.web is None or key in self._asked:
            return
        self._asked.add(key)
        threading.Thread(target=self._look_up, args=(live.web, said), daemon=True, name="meme-lookup").start()

    def _look_up(self, web, said: str) -> None:
        try:
            got = self.book.learn(look_up(self.app.llm, web, said))
            log.info("meme lookup: %d learned", got)
        except ERRORS as e:
            self._asked.discard(normalize(said))  # 没连上：下次再说到还查
            log.info("meme lookup failed: %s", e)

    def refresh(self) -> None:
        """今天还没看过就看一次最近流行什么，新的逐句查出处；中途连不上的，下一轮接着查。"""
        live, store, today = self.live(), self.app.meme_store, datetime.date.today()
        if store is None or live is None or live.web is None or self.app.llm is None or not self.app.llm.model:
            return
        seen: dict = next(iter(store.load(CHECKED)), {})
        if seen.get("day") == today.isoformat():
            return
        tried, day = list(seen.get("tried") or []), seen.get("day", "")
        try:
            lines = trending(self.app.llm, live.web, f"{today.year}年{today.month}月")
            fresh = [x for x in dict.fromkeys(lines) if normalize(x) not in tried and not self.book.find(x)]
            for i, line in enumerate(fresh[:TREND_MAX]):
                if i:
                    time.sleep(PAUSE)
                try:
                    self.book.learn(look_up(self.app.llm, live.web, line))
                except NotCovered:
                    continue  # 不记成查过，明天再查
                tried.append(normalize(line))
            day = today.isoformat()
        except ERRORS as e:
            log.info("meme refresh stopped: %s", e)
        store.save([{"day": day, "tried": tried[-TRIED_KEPT:]}], CHECKED)

    def keep_fresh(self, stop: threading.Event) -> None:
        """后台线程：每天补一次。排在助手空闲时做，不挡你说话。"""
        def loop():
            wait = FIRST_WAIT
            while not stop.wait(wait):
                wait = EVERY
                if (live := self.live()) is not None:
                    live._background("meme-refresh", self.refresh)
        threading.Thread(target=loop, daemon=True, name="meme-fresh").start()
