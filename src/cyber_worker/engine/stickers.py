"""表情包库（sticker library）：按意思粗筛出几张候选，交给写回复的那次提问一起挑。

库在 user_data/stickers：图片 + index.json（每张图建索引时读到的字框、模型认的表情 / 梗 / 什么时候用）。
发的那一刻只做两件快事：句子向量粗筛 POOL 张（几毫秒），把它们写成几行字给模型看。
认不准的梗、模型判定不该进库的、太小看不清的图不参加。向量算一次存在 vecs.npz，图库变了才重算。
"""
from __future__ import annotations

import json
import random
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np

from cyber_worker.engine.ports.embed import EmbedUnavailable, TextEmbedder

INDEX = "index.json"
VECS = "vecs.npz"
POOL = 16  # 交给模型挑的候选张数（8 张时一半以上「字不能改」又接不上，实测 8 句只发 2–3 张；16 张发 4 张、挑得更准）
RECENT = 10  # 最近发过的这么多张不再进候选：同一张图连着发很假
TINY = 120  # 最长边小于这么多像素的图看不清，不用
OFFER_MAX = 0.9  # 「表情」最高一档也不是每句都带候选


def offer_rate(emoji: int) -> float:
    """「表情」一档（1–10）管多常用：这句回话带不带表情包候选的概率。最低一档从来不发。"""
    return OFFER_MAX * (max(1, min(10, emoji)) - 1) / 9


SOLO_MAX = 0.2      # 「表情」最高、话量居中时，一句能不能只发图的机会
SOLO_REST = 3       # 只发过一张图以后，这么多句都带字
QUICK_REPLY = 6     # 用户只回了这么几个字（哈哈、行吧）：更像随手一来一回，机会翻倍


def solo_rate(emoji: int, talk: int, said: str) -> float:
    """这句可以只发一张图、不带字的机会：「表情」越高越常，「话量」越低越爱用图打发。问句要用字答，不给。"""
    said = said.strip()
    if said.endswith(("?", "？")) and said.strip("?？"):
        return 0.0
    rate = SOLO_MAX * (max(1, min(10, emoji)) - 1) / 9 * (1.5 - (max(1, min(10, talk)) - 1) / 9)
    return rate * 2 if len(said) <= QUICK_REPLY else rate


def solo_turn(emoji: int, talk: int, said: str, recent: list[bool], roll: Callable[[], float] = random.random) -> bool:
    """这句能不能只发图。recent：最近几句是不是只发了图（按先后）；刚只发过图的，接下来几句都带字。"""
    return not any(recent[-SOLO_REST:]) and roll() < solo_rate(emoji, talk, said)


def doc(it: dict) -> str:
    """一张图拿来比意思的那段话：类别、脸、能用的场景、表情、原字、梗。"""
    fits = it.get("fits")
    fits = " ".join(fits) if isinstance(fits, list) else str(fits or "")
    return " ".join(str(x) for x in (it.get("cat", ""), it.get("face", ""), fits, it.get("mood", ""), it.get("text", ""),
                                     it.get("meme", ""), it.get("meaning", ""), it.get("use", "")) if x)


def usable(it: dict) -> bool:
    return bool(it.get("mood")) and it.get("ok") is not False and (bool(it.get("sure")) or not it.get("meme"))


def how(it: dict) -> str:
    if not it.get("editable", True):
        return "字不能改，只能原样发"
    return "套梗：保留句式改几个字" if it.get("gag") == "字" else "字随便换"


class StickerBook:
    """size：读图片长宽（不在 engine 里碰图片）；editable：这张图的字能不能换（建一次，存回 index.json）。"""

    def __init__(self, root: Path, embedder: TextEmbedder, size: Callable[[Path], tuple[int, int]],
                 editable: Callable[[Path, list], bool] | None = None) -> None:
        self.root, self.embedder, self._size, self._editable = Path(root), embedder, size, editable
        self._lock = threading.Lock()
        self._items: list[dict] = []
        self._vecs: np.ndarray | None = None
        self._stamp: float | None = None
        self._sent: list[str] = []  # 最近发过的图（file），新的在后

    def sent(self, file: str) -> None:
        self._sent = [*[f for f in self._sent if f != file], file][-RECENT:]

    def available(self) -> bool:
        return (self.root / INDEX).is_file()

    def _load(self) -> tuple[list[dict], np.ndarray]:
        """图库有变化才重新读、重新算向量。"""
        stamp = (self.root / INDEX).stat().st_mtime
        with self._lock:
            if stamp == self._stamp and self._vecs is not None:
                return self._items, self._vecs
            every = json.loads((self.root / INDEX).read_text(encoding="utf-8"))
            items, changed = [], False
            for it in every:
                path = self.root / it["file"]
                if not usable(it) or not path.is_file():
                    continue
                try:
                    if max(self._size(path)) < TINY:
                        continue
                except OSError:
                    continue
                if "editable" not in it and self._editable is not None:
                    try:
                        it["editable"], changed = bool(self._editable(path, it.get("boxes") or [])), True
                    except (OSError, ValueError):  # 图坏了（GIF 截断）：跳过这一张，别让整个库挑不出图（实测一张坏图就一张不发）
                        continue
                items.append(it)
            if changed:
                (self.root / INDEX).write_text(json.dumps(every, ensure_ascii=False, indent=1), encoding="utf-8")
                stamp = (self.root / INDEX).stat().st_mtime
            vecs = self._vectors(items)
            self._items, self._vecs, self._stamp = items, vecs, stamp
            return items, vecs

    def _vectors(self, items: list[dict]) -> np.ndarray:
        path = self.root / VECS
        files = [it["file"] for it in items]
        if path.is_file():
            got = np.load(path, allow_pickle=False)
            if list(got["files"]) == files:
                return got["vecs"]
        vecs = self.embedder.texts([doc(it) for it in items]) if items else np.zeros((0, 1), np.float32)
        np.savez(path, files=np.array(files), vecs=vecs)
        return vecs

    def pool(self, context: str, k: int = POOL) -> list[dict]:
        """跟这段对话意思最近的 k 张。模型没下好、库是空的都返回 []（这次就不带表情包）。"""
        if not self.available() or not context.strip():
            return []
        try:
            items, vecs = self._load()
            if not items:
                return []
            q = self.embedder.texts([context], query=True)[0]
        except (EmbedUnavailable, OSError, ValueError, KeyError):
            return []
        fresh = [i for i in (vecs @ q).argsort()[::-1] if items[i]["file"] not in self._sent]
        return [items[i] for i in fresh[:k]]


def lines(pool: list[dict]) -> str:
    """候选写给模型看：脸、原字、梗、别用的场合、字能不能改。"""
    return "\n".join(
        f"{n}. 脸：{it.get('face', '')}｜原字「{it.get('text') or '无'}」"
        f"{('｜梗：' + it['meme']) if it.get('meme') else ''}｜别用：{it.get('avoid', '')}｜{how(it)}"
        for n, it in enumerate(pool, 1))


HURT = frozenset({"难过", "受挫", "害怕"})  # 用户这种情绪下，只能发安慰类的图
COMFORT = frozenset({"安慰", "加油", "求抱抱", "爱你", "想你"})


# 骂人、损人的类别（图库标的 cat / mood）：温顺的个性不发这些。提示词里写了「温顺的不挑骂人的」，模型照样挑（实测）
HARSH = frozenset({"嘲讽", "鄙视", "阴阳怪气", "生气", "愤怒", "威胁", "暴揍", "滚开", "嫌弃", "闭嘴", "你礼貌吗"})


def gentle(item: dict) -> bool:
    return item.get("cat") not in HARSH and item.get("mood") not in HARSH


def fits_feel(item: dict, feel: str) -> bool:
    """用户难过、受挫、害怕时只放行安慰类的图：提示词里写了不发，模型照样会挑嘲讽、黑色幽默的（实测）。"""
    return feel not in HURT or item.get("cat") in COMFORT


def offered(emoji: int, rng: random.Random | None = None) -> bool:
    return (rng or random).random() < offer_rate(emoji)
