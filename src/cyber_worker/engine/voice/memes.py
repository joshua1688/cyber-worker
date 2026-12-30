"""梗库（meme knowledge base）：台词、对暗号、网络流行句的出处、场景和接法。

用户抛梗时按这句话检索出对得上的几条，附在这一问里给模型（retrieval-augmented）：本地模型认得出「在抛梗」，
却常把出处记错，角色就演歪了。检索按字面、读音（谐音、错字）和整句相似度，只给候选，对不对得上由模型判断。
自带的在 memes.jsonl；碰到不认识的、定期搜来的（meme_learn）存在 RecordStore 里，和自带的一起查。
"""

from __future__ import annotations

import datetime
import json
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

from rapidfuzz import fuzz

from cyber_worker.engine.fuzzy import normalize, syllables
from cyber_worker.engine.ports.memory import RecordStore

BUILTIN = Path(__file__).parent / "memes.jsonl"
SAID_MAX = 40  # 比这长的话不是在抛一句梗，不检索
HITS = 3  # 最多附几条
BACK = 2  # 往前看几轮：接着演的那几句自己不带台词
SHORT = 4  # 不到这么多个音的不比相似
LONG = 8  # 台词到这么长：夹在长句子里也算
SHARE = 0.55  # 短台词要占整句的大半才算，免得「你没事吧，听说……」这类平常话也撞上
NEAR = 88  # 整句读音相似度到这个算说错了一两个字
LEARNED_MAX = 1000  # 学来的最多留这么多条，满了先丢最早的


@dataclass(frozen=True)
class Meme:
    lines: tuple[str, ...]  # 抛梗的那句，几种说法
    source: str  # 出自哪里
    scene: str  # 原场景里谁对谁说
    next: str  # 下一句，或者该以谁的身份怎么接

    def line(self) -> str:
        return f"「{self.lines[0]}」：出自{self.source}。{self.scene}。接法：{self.next}"


def parse(raw: dict) -> Meme | None:
    """一条记录读成 Meme；缺台词、出处、接法的不要。"""
    lines = tuple(s for x in raw.get("lines") or () if len(normalize(s := str(x).strip())) >= 2)
    source, scene, reply = (" ".join(str(raw.get(k) or "").split()) for k in ("source", "scene", "next"))
    return Meme(lines, source, scene, reply) if lines and source and reply else None


def builtin() -> list[Meme]:
    rows = (json.loads(x) for x in BUILTIN.read_text(encoding="utf-8").splitlines() if x.strip())
    return [m for r in rows if (m := parse(r))]


def closeness(said: str, line: str) -> float:
    """用户这句和一句台词有多像（0–100）；不像是 0。"""
    q, c = normalize(said), normalize(line)
    if not q or not c:
        return 0
    if q == c:
        return 100
    qs, cs = syllables(said), syllables(line)
    if qs == cs:
        return 97
    if len(cs) >= LONG or len(cs) >= SHARE * len(qs):
        if c in q:
            return 95
        n = len(cs)
        if any(qs[i:i + n] == cs for i in range(len(qs) - n + 1)):
            return 92  # 前后多几个字（「妈的二等兵干」）
    if len(qs) >= SHORT and len(qs) >= SHARE * len(cs) and q in c:
        return 90  # 只说了大半句
    if min(len(qs), len(cs)) >= SHORT:
        near = fuzz.ratio(" ".join(qs), " ".join(cs))
        return 0.9 * near if near >= NEAR else 0
    return 0


class MemeBook:
    def __init__(self, store: RecordStore | None = None) -> None:
        self.store = store
        self._lock = threading.Lock()
        self._builtin = builtin()
        self._learned = [m for r in (store.load() if store else ()) if (m := parse(r))]

    def find(self, said: str) -> list[Meme]:
        """和这句对得上的，最像的在前。"""
        if len(normalize(said)) > SAID_MAX:
            return []
        scored = [(max(closeness(said, x) for x in m.lines), m) for m in (*self._builtin, *self._learned)]
        return [m for s, m in sorted(scored, key=lambda p: -p[0]) if s][:HITS]

    def for_turn(self, said: str, history: tuple = ()) -> tuple[list[Meme], list[Meme]]:
        """（这句对得上的，前几轮正在演的）。"""
        now = self.find(said)
        before: list[Meme] = []
        for words, _ in list(history)[-BACK:]:
            before += [m for m in self.find(str(words))[:1] if m not in now and m not in before]
        return now, before

    def learn(self, memes: list[Meme]) -> int:
        """学来的存下；台词已经有的不重复存。返回新存了几条。"""
        with self._lock:
            known = {normalize(x) for m in (*self._builtin, *self._learned) for x in m.lines}
            fresh = []
            for m in memes:
                keys = {normalize(x) for x in m.lines}
                if not keys & known:
                    fresh.append(m)
                    known |= keys
            if fresh:
                self._learned = [*self._learned, *fresh][-LEARNED_MAX:]
                if self.store:
                    at = datetime.date.today().isoformat()
                    rows = [*self.store.load(), *({**asdict(m), "lines": list(m.lines), "at": at} for m in fresh)]
                    self.store.save(rows[-LEARNED_MAX:])
            return len(fresh)


def block(now: list[Meme], before: list[Meme]) -> list[str]:
    """附在这一问里的几行。"""
    out = []
    if now:
        out += ["可能对得上的梗（读音、意思对得上才算）：", *(f"- {m.line()}" for m in now)]
    if before:
        out += ["前几句抛过的梗（还在接着演就继续当那个角色）：", *(f"- {m.line()}" for m in before)]
    return out
