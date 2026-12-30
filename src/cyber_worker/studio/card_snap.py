"""推送机器人的卡片截图：有图形积木（数字、条形图、表格、时间线）的卡片，用助手窗口同一套画法（snap.html → showCard）
在后台网页里画出来、截成 PNG，聊天软件里看到的和助手窗口一模一样。截过的同一张卡片直接用（body_of 会问两次）。"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cyber_worker.automation.media import headless

WAIT = 12           # 一张卡片最多等几秒（图多的卡片要等图加载）
KEEP = 2 * 86400    # 截图留多久（推送发完就没用了）
SCRIPT = Path(__file__).with_name("static") / "snap-noop.js"  # 外壳要一个脚本：画和报位置都在 snap.html 里


class CardSnap:
    def __init__(self, base_url: str, out_dir: Path, helper: Callable[[], str | None],
                 theme: Callable[[], str] = lambda: "dark"):
        self.base_url = base_url
        self.out_dir = Path(out_dir)
        self.helper = helper
        self.theme = theme
        self.cards: dict[str, dict] = {}  # 正在画的：snap.html 按编号来取
        self._lock = threading.Lock()     # 一次画一张

    def card(self, key: str) -> dict | None:
        return self.cards.get(key)

    def __call__(self, card: dict) -> str | None:
        path = self.helper()
        if not headless.available(path):
            return None
        theme = self.theme()
        key = hashlib.sha1(json.dumps([card, theme], sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]
        out = self.out_dir / f"{key}.png"
        if out.is_file():
            return str(out)
        with self._lock:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            self._prune()
            self.cards[key] = card
            try:
                url = f"{self.base_url}/snap?theme={theme}#{key}"
                rows = headless.run(url, SCRIPT, WAIT, path, snap_to=str(out))
                try:
                    for row in rows:
                        if row and ("snapped" in row or "error" in row):
                            break
                finally:
                    getattr(rows, "close", lambda: None)()  # 外壳随即收掉
            finally:
                self.cards.pop(key, None)
        return str(out) if out.is_file() else None

    def _prune(self) -> None:
        cut = time.time() - KEEP
        for f in self.out_dir.glob("*.png"):
            if f.stat().st_mtime < cut:
                f.unlink(missing_ok=True)
