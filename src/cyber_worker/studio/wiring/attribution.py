"""把出处核对（engine/attribution）接到助手上：给它模型和读网页的，记一行用了多久、改了哪几句。"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import replace
from datetime import datetime

from cyber_worker.engine import attribution
from cyber_worker.engine.cite import Sources
from cyber_worker.engine.ports.web import WebUnavailable

log = logging.getLogger(__name__)
KEEP = 300  # 记录留最近多少行


class Attribution:
    def __init__(self, app, live) -> None:
        self.app, self.live = app, live
        self.path = app.config.paths.user_data / "logs" / "attribution.jsonl"

    def observe(self, answer: str, sources: Sources, own: str = "") -> str:
        """只在后台对一遍、记下来，不改回答：还在量准不准。"""
        copy = Sources([replace(s) for s in sources.items])  # 核对时会打开网页补全来源，别动正在用的那份
        threading.Thread(target=self.corrected, args=(answer, copy, own), daemon=True, name="attribution").start()
        return answer

    def corrected(self, answer: str, sources: Sources, own: str = "") -> str:
        """对不上来源的说法当场改掉或去掉，返回能交的回答（还带着出处编号）。"""
        began = time.monotonic()
        found, fixed = self.check(answer, sources, own)
        self._note({"at": datetime.now().isoformat(timespec="seconds"), "sec": round(time.monotonic() - began, 1),
                    "checked": len(attribution.checkable(answer, own)),
                    "found": [{"kind": f.kind, "text": f.claim.text, "fix": f.fix} for f in found],
                    "answer": answer, "sources": {s.n: s.url for s in sources.items}, "own": own})
        return fixed

    def check(self, answer: str, sources: Sources, own: str = "") -> tuple[list[attribution.Finding], str]:
        """核对一次：（对不上的，改好的回答）。"""
        if self.app.llm is None:
            return [], answer
        found = attribution.verify(self.app.llm, answer, sources, own, self._read)
        return found, (attribution.apply(answer, found) if found else answer) or answer

    def _read(self, url: str) -> str:
        web = self.live.web
        try:
            return web.fetch(url, max_chars=attribution.PAGE_MAX).text if web is not None else ""
        except WebUnavailable:
            return ""

    def _note(self, row: dict) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            old = self.path.read_text(encoding="utf-8").splitlines()[-KEEP + 1:] if self.path.exists() else []
            self.path.write_text("\n".join([*old, json.dumps(row, ensure_ascii=False)]) + "\n", encoding="utf-8")
        except OSError:
            log.warning("attribution log not written", exc_info=True)
