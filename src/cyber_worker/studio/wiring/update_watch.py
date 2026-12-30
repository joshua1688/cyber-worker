"""自动检查更新的值守：启动时查一次，之后每天一次；查到新版本时助手在聊天里说一句，带「更新」按钮，同一个版本只说一次。"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from cyber_worker.engine.ports.memory import RecordStore
from cyber_worker.studio import updates

log = logging.getLogger(__name__)
CHECK_EVERY = 24 * 3600.0  # 秒：隔多久查一次
TICK = 600.0  # 秒：隔多久醒一次（到点没有、没连上的重试、手上有活时没说的补上）；电脑睡过去再醒来也不会错过
SAID_NOTES = 3  # 说的时候最多带几条「改了什么」
ACTION = {"command": "update.install", "title": "更新"}


def announcement(release: dict) -> str:
    notes = "；".join(str(n).rstrip("。；;. ") for n in (release.get("notes") or [])[:SAID_NOTES])
    changed = f"，这次改了：{notes}" if notes else ""
    return f"有新版本 {release['version']} 了{changed}。想更新跟我说一声就行"


class UpdateWatch:
    def __init__(self, st, current: Callable[[], str], publish: Callable[[object], object], store: RecordStore | None,
                 find: Callable[[str], updates.Release | None] = updates.latest, now: Callable[[], float] = time.time) -> None:
        self._st, self._current, self._publish, self._store = st, current, publish, store
        self._find, self._now = find, now
        self._checked = 0.0

    def tick(self) -> None:
        """关了自动检查就不查也不说。"""
        if not self._st.app.config.studio.update_check:
            return
        if self._now() - self._checked >= CHECK_EVERY:
            try:
                found = self._find(self._current())
            except updates.UpdateUnavailable:
                return  # 没连上：下一轮再查
            self._checked = self._now()
            fresh = found.as_dict() if found is not None else None
            if fresh != self._st.update:
                self._st.update = fresh
                self._publish(self._st)
        self._tell()

    def _tell(self) -> None:
        release, live = self._st.update, self._st.live
        if not release or live is None or live.busy() or release["version"] == self._told():
            return
        if self._store is not None:
            self._store.save([{"version": release["version"]}])
        live.mention(announcement(release), ACTION)

    def _told(self) -> str:
        return str(next(iter(self._store.load()), {}).get("version", "")) if self._store is not None else ""

    def start(self) -> None:
        def loop() -> None:
            while True:
                try:
                    self.tick()
                except Exception:  # 查更新出什么错都不影响别的，下一轮再来
                    log.exception("update watch")
                time.sleep(TICK)
        threading.Thread(target=loop, name="update-check", daemon=True).start()
