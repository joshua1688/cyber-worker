"""发表情包：库按意思粗筛、后台换字；模型没下好先问一次。"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from cyber_worker.automation.vision import meme_caption
from cyber_worker.bootstrap import App
from cyber_worker.engine import react
from cyber_worker.engine.stickers import SOLO_REST, StickerBook, offered, solo_turn
from cyber_worker.infra import models
from cyber_worker.infra.text.bge import Bge

STICKERS = "stickers"  # 表情包库：user_data/stickers（图片 + index.json），做好的图在 .made 里


class StickerKit:
    """表情包：库（按意思粗筛）+ 后台换字。库和按意思找的模型都在本机才发；缺了就只发字（模型要先问过用户再下）。"""

    def __init__(self, app: App) -> None:
        self.app = app
        self._book: StickerBook | None = None
        self._solos: list[bool] = []  # 最近几句闲聊是不是只发了图
        self._jobs: meme_caption.CaptionJobs | None = None

    @property
    def root(self) -> Path:
        return self.app.user_data / STICKERS

    @property
    def ocr(self):
        return getattr(getattr(self.app, "runner", None), "ocr", None)

    @property
    def jobs(self) -> meme_caption.CaptionJobs:
        if self._jobs is None:
            self._jobs = meme_caption.CaptionJobs(self.root / ".made", self.ocr)
        return self._jobs

    def book(self) -> StickerBook | None:
        if not (self.root / "index.json").is_file() or not models.ready(self.app.user_data / "models", "bge"):
            return None
        if self._book is None:
            self._book = StickerBook(self.root, Bge(models.folder(self.app.user_data / "models", "bge")), meme_caption.size,
                                     lambda path, boxes: meme_caption.editable(path, boxes, self.ocr))
        return self._book

    def wait(self, key: str, timeout: float) -> Path | None:
        return self.jobs.wait(key, timeout)

    ASKED = "models_asked.json"  # 问过要不要下模型的功能：每个只在聊天里问一次

    def ask_first(self) -> bool:
        """这句本该带表情包，但表情包图片（资源包）或按意思找的模型还没下：第一次在聊天里问一声（只问一次）。"""
        if (self.root / "index.json").is_file() and models.ready(self.app.user_data / "models", "bge"):
            return False
        path = self.app.user_data / self.ASKED
        try:
            asked = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            asked = {}
        if asked.get("stickers") or not offered(_emoji(self.app)):
            return False
        with suppress(OSError):
            path.write_text(json.dumps({**asked, "stickers": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
        return True

    def finder(self) -> Callable[[str], list[dict]] | None:
        """这句回话能不能配表情包看「表情」一档；能配就给一个找图的：模型说要什么表情、写什么字，按这个意思在库里排。
        不按用户的话找：那样挑出来的图都在学用户说话（你说「懂个屁」，它配「你懂个卵」）。"""
        book = self.book()
        if book is None or not offered(_emoji(self.app)):
            return None
        return book.pool

    def solo(self, said: str) -> bool:
        """这句可不可以只发一张图、不带字。"""
        return solo_turn(_tier(self.app, "emoji"), _tier(self.app, "talk"), said, self._solos)

    def answered(self, words: str, sticker: dict | None) -> None:
        """回完一句闲聊：记下是不是只发了图。"""
        self._solos = [*self._solos, bool(sticker) and not words][-SOLO_REST:]

    def react(self, line: str, said: str, persona: str) -> tuple[str, dict | None]:
        """助手要说的一句话（不是闲聊的那条路，比如干活时回你插的话）：按「表情」那一档轮到了才问要不要配图，
        配了就放好位置、后台换字。没轮到、没模型、没库都原样返回。"""
        find = self.finder()
        if find is None or self.app.llm is None or not getattr(self.app.llm, "model", ""):
            return line, None
        text, pick = react.sticker_for(self.app.llm, line, said, persona, find)
        return text, (self.send(pick) if pick else None)

    def send(self, pick: dict) -> dict:
        """在后台换字，页面去 /api/stickers/made/<key> 取。"""
        item = pick["item"]
        if self._book is not None:
            self._book.sent(item["file"])
        key = self.jobs.make(self.root / item["file"], pick["text"], item.get("boxes") or [], item.get("text") or "")
        return {"src": f"/api/stickers/made/{key}", "alt": pick["text"] or item.get("text") or "表情包"}


def _emoji(app: App) -> int:
    return _tier(app, "emoji")


def _tier(app: App, row: str) -> int:
    """个性里的一格（1–10），没设是 5。"""
    p = (app.persona_store.load() or [{}])[0] if app.persona_store is not None else {}
    try:
        return max(1, min(10, int(p.get(row) or 5)))
    except (TypeError, ValueError):
        return 5
