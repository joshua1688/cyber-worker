"""花色样子存进「画面上的东西」（engine/things.ThingBook）：一种花色一条，每个样子一张小图。

记忆窗口里能看到每款游戏认下来的花色；认错了改名字（♠ 改成 ♣）或把某个样子单独拿出来再改名，
下回开局照你改的认。存的样子在 looks[].memo.glyph 里，界面不显示。
"""

from __future__ import annotations

import base64
import contextlib
import hashlib

import cv2
import numpy as np

from cyber_worker.automation.vision.cards.glyphs import GLYPH, SUITS, SuitBook

KIND = "花色"  # ThingBook 的细类型，归在「没用的」


def _pic(crop: np.ndarray) -> str:
    if crop.size == 0:
        return ""
    scale = max(1.0, 48 / max(crop.shape[:2]))
    big = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    ok, png = cv2.imencode(".png", big)
    return "data:image/png;base64," + base64.b64encode(png.tobytes()).decode() if ok else ""


def load(book, program: str) -> dict[str, list[np.ndarray]]:
    """记着的样子：按条目的名字（你改过名就按你改的）分到各花色。"""
    looks: dict[str, list[np.ndarray]] = {}
    for item in book.items(program):
        name = (item.get("name") or "").strip()
        if name not in SUITS:
            continue
        for lk in item.get("looks", ()):
            g = (lk.get("memo") or {}).get("glyph")
            if isinstance(g, list) and len(g) == GLYPH * GLYPH:
                looks.setdefault(name, []).append(np.array(g, np.float32).reshape(GLYPH, GLYPH))
    return looks


def suit_book(book, program: str) -> SuitBook:
    """这款游戏的花色本：先装上记着的样子，新认准的写回去。book 为 None 时只在这一局里记。"""
    if book is None:
        return SuitBook()
    try:
        looks = load(book, program)
    except Exception:  # noqa: BLE001 —— 记忆读不出来：从头认，不耽误打牌
        looks = {}

    def keep(suit: str, g: np.ndarray, crop: np.ndarray) -> None:
        sig = "suit:" + hashlib.sha1(g.round(2).tobytes()).hexdigest()[:12]
        with contextlib.suppress(Exception):  # 写不进记忆不耽误打牌；已有这种花色的一条：新样子并进去
            book.learn(program, sig, by="seen", kind=KIND, name=suit, pic=_pic(crop),
                       memo={"glyph": g.round(3).flatten().tolist()}, family=_family(book, program, suit))

    return SuitBook(looks, on_new=keep)


def _family(book, program: str, suit: str) -> str | None:
    """这种花色已经有的一条里随便一个样子的 sig（并进同一条）。"""
    for item in book.items(program):
        if (item.get("name") or "").strip() == suit and item.get("looks"):
            return item["looks"][0].get("sig")
    return None
