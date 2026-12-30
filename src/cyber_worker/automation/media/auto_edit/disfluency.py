"""话里多余的部分（disfluency）：字级别只剪卡壳（嗯、呃），按规则；整句只有口头禅的按规则删；
说错重来（retake）程序先挑候选，再让模型看前后文确认（故意重复、修辞上的接话要留）。

句中的「啊」、结巴不剪：「啊」是语气的一部分，它和结巴都是和前后的字连着念的，怎么切都容易留半个音、
或者切坏旁边的字，剪坏了还不如不剪。
"""
from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

HESITATION = set("嗯呃额")        # 卡壳声：一律剪
PUNCT = set("，。？！、,.?!|… ")
FILLER_ONLY = re.compile(r"(嗯哼|嗯|啊|呃|额|哦|噢|唉|哎|诶|那个|就是|然后|[，。、！？!?,.…\s])+")
LEAD_LOOK = 0.2    # 切口开头最多往前找多远
RISE_DB = 3.0      # 和上一个字连着念、中间没有安静处时：音量在 RISE_SPAN 里升高这么多，算这个字开始了
RISE_SPAN = 0.04
TAIL_LOOK = 0.06   # 紧跟着下一个字时，结尾最多往前找多远
EDGE = 0.03        # 切口可以越过识别给的时间一点点
MAX_TAIL = 0.9     # 后面是停顿时，结尾最多找到这个字之后多远
VALLEY_DB = 3.0    # 比最低处高不到这么多 dB 都算一样安静
GAP_DB = 6.0       # 两个字之间比周围低这么多才算有安静处
MIN_CUT = 0.06     # 比这短的不切
RETAKE_SIMILAR = 0.75  # 这句像后面那句开头的程度：超过就是说错重来的候选
RETAKE_LOOK = 2        # 跟后面几句比

RETAKE_ASK = """下面是一段视频的文字稿（语音识别出来的，可能有错字）。标了【？】的那句，程序觉得它可能是「说错了马上重说」：
说话人没说好，紧接着又说了一遍更完整的，剪辑时要删掉没说好的那一遍。
但也可能是故意的：为了强调重复一遍、修辞上的接话（上一句的结尾是下一句的开头）、反问、口癖，这种要保留。
看前后文判断。只回 JSON：{"retake": true 或 false, "why": "一句话理由"}"""


@dataclass(frozen=True)
class Cut:
    start: float
    end: float
    kind: str    # hesitation（卡壳）/ filler_only（整句口头禅）/ retake（说错重来）
    text: str    # 剪掉的那个字标【】的上下文，或者那一整句


def _snippet(words: list[tuple[float, str]], i: int) -> str:
    left = "".join(w for _, w in words[max(0, i - 12):i] if w != "|")
    right = "".join(w for _, w in words[i + 1:i + 10] if w != "|")
    return f"{left}【{words[i][1]}】{right}"


def word_cuts(words: list[tuple[float, str]], db: np.ndarray, hop: float) -> list[Cut]:
    """单独成一截的卡壳（嗯、呃：前面或后面挨着停顿、标点）按每个字的时间剪掉；夹在话里的不剪。
    识别给的时间只是大概（拖长的「啊」尾音常比下一个标点的时间长一截，剪了会留半个「啊」），所以切口在附近的声音里找：
    开头在上一个字和这个字之间、离这个字最近的安静处；结尾在这个字之后、下一个字开始以前、刚安静下来的那一点。"""
    def level(t: float) -> float:
        return float(db[int(np.clip(t / hop, 0, len(db) - 1))]) if len(db) else 0.0

    def quiet_point(lo: float, hi: float, last: bool) -> float:
        """[lo, hi] 里声音最低的地方（差不多低的取最后一个 / 第一个）。"""
        grid = np.arange(lo, max(lo, hi) + 1e-9, hop)
        levels = np.array([level(g) for g in grid])
        near = np.flatnonzero(levels <= levels.min() + VALLEY_DB)
        return float(grid[near[-1] if last else near[0]])

    def start_point(lo: float, hi: float) -> float:
        """这个字从哪开始：中间有安静处就是那里；和上一个字连着念（niú-a）就找音量突然升高的那一刻（识别给的时间常晚一点）。"""
        grid = np.arange(lo, max(lo, hi) + 1e-9, hop)
        levels = np.array([level(g) for g in grid])
        if levels.min() <= np.median(levels) - GAP_DB:  # 真有一下安静（换气、停顿）
            return quiet_point(lo, hi, last=True)
        span = max(1, round(RISE_SPAN / hop))
        rises = [k for k in range(len(grid) - span) if levels[k + span] - levels[k] >= RISE_DB]
        return float(grid[rises[-1]]) if rises else hi - EDGE  # 都看不出来：就用识别给的时间

    def onset(k: int, step: int) -> float | None:
        """往前 / 往后最近的一个真字（不是标点、段尾）开始的时间。"""
        k += step
        while 0 <= k < len(words):
            if words[k][1] not in PUNCT:
                return words[k][0]
            k += step
        return None

    out: list[Cut] = []
    for i, (t, w) in enumerate(words):
        if w in PUNCT:
            continue
        if w not in HESITATION:
            continue
        lone = (words[i - 1][1] in PUNCT if i else True) or (i + 1 >= len(words) or words[i + 1][1] in PUNCT)
        if not lone:  # 夹在话里（「当然呃怎么」）：和前后的字连着念，切不干净，不剪
            continue
        before, after = onset(i, -1), onset(i, 1)
        lo = t - LEAD_LOOK if before is None else max(t - LEAD_LOOK, (before + t) / 2)
        a = start_point(lo, t + EDGE)
        nxt_t = words[i + 1][0] if i + 1 < len(words) else t + 0.2
        if after is not None and abs(after - nxt_t) < 1e-6:  # 紧跟着下一个字：只在它开头附近找，不切进去
            b = quiet_point(nxt_t - TAIL_LOOK, nxt_t + EDGE, last=False)
        else:  # 后面是标点、停顿：尾音可能拖过标点的时间，找到真安静下来为止
            hi = min(after if after is not None else t + MAX_TAIL, t + MAX_TAIL)
            b = quiet_point(nxt_t - EDGE, hi, last=False)
        if b - a >= MIN_CUT:
            out.append(Cut(round(a, 3), round(b, 3), "hesitation", _snippet(words, i)))
    return out


def _norm(text: str) -> str:
    return re.sub(r"[^\w]", "", text)


def filler_only(sentences: list[dict]) -> list[Cut]:
    """整句只有「嗯、啊、那个、就是、然后」的。"""
    return [Cut(s["start"], s["end"], "filler_only", s["text"]) for s in sentences
            if s.get("text") and not FILLER_ONLY.sub("", s["text"])]


def retake_candidates(sentences: list[dict]) -> list[int]:
    """像「说错了马上重说」的句子：它像后面一两句的开头，而后面那句更完整。"""
    out = []
    for i, s in enumerate(sentences):
        text = _norm(s.get("text") or "")
        if len(text) < 4:
            continue
        for nxt in sentences[i + 1:i + 1 + RETAKE_LOOK]:
            later = _norm(nxt.get("text") or "")
            if len(later) > len(text) and difflib.SequenceMatcher(None, text, later[:len(text) + 2]).ratio() >= RETAKE_SIMILAR:
                out.append(i)
                break
    return out


def retake_context(sentences: list[dict], i: int) -> str:
    """交给模型看的前后文：前三句、这句（标【？】）、后三句。"""
    near = sentences[max(0, i - 3):i + 4]
    return "\n".join(("【？】" if s is sentences[i] else "") + (s.get("text") or "") for s in near)


def retakes(sentences: list[dict], ask: Callable[[str, str], dict | None] | None) -> list[Cut]:
    """说错重来：候选交给 ask(系统提示, 前后文) 确认；没有模型、问不到都当不是（宁可不删）。"""
    if ask is None:
        return []
    out = []
    for i in retake_candidates(sentences):
        try:
            got = ask(RETAKE_ASK, retake_context(sentences, i))
        except Exception:  # noqa: BLE001 —— 问不到模型：这句留着
            got = None
        if got and got.get("retake"):
            s = sentences[i]
            out.append(Cut(s["start"], s["end"], "retake", s["text"]))
    return out
