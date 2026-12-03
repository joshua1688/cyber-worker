"""压到目标时长（extractive video summarization）：按内容重要性删整句，凑到目标时长。

每一段的去留由模型裁决（arbiter.py，换成 1 / 3 / 5 分）；挑哪些删由程序做：
从分最低的删起（同分先删占时间长的），开头、结尾那几句是交代和结论，不删；
删到剩下的不超过目标的 1 + MILD 为止，最后的差额交给整体轻微加速（最多 TEMPO_MAX，声音保持音调）。
只在句子之间下刀：语音识别按逗号断开的小分句先合成整句（units），一句连同它后面的停顿一起删，不切半句话；
停顿被识别成句号断出来的几个字（「最好的。帮助。」）并进前一句，和前一句一起留或一起删。
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import pairwise

from .disfluency import Cut
from .plan import CUT_LEAD, LEAD, Plan

KIND = "condense"            # 剪辑记录里的类别：按重要性删的
TEMPO_MAX = 1.2              # 整体加速最多到几倍（再快说话就不舒服了）
TEMPO_MIN = 1.02             # 差额小于这个就不加速
MILD = 0.1                   # 删到剩下不超过目标的多少，剩下的差额靠加速
KEEP_EDGES = 2               # 开头、结尾各几句不删
QUIET_MAX = 4.0              # 用户给的是上限时，没人说话的部分最多快进到几倍（录屏快进看着自然；说话的部分仍按 TEMPO_MAX）
QUIET_MIN = 1.5              # 不说话的一段至少这么长才单独快进，更短的跟着说话的部分走
QUIET_PAD = 0.3              # 说话前后各留这么多原速，不把话头话尾快进掉
BREAK_GAP = 0.7              # 两个分句之间停这么久，算前一句说完了
FRAGMENT_CHARS = 4           # 不到这么多字的一段不单独成句：多半是停顿被识别成句号、断出来的半句话
SHORT_CHARS = 6              # 不到这么多字的短句不单独删：省不到一秒，可能是前后句断出来的一截
UNIT_MAX = 30.0              # 一整句最长多少秒（一直不停顿的长段也要能分开删）

_FINAL = re.compile(r"(?<!\d)[。！？!?.…]+[」”』）)]*$|[。！？!?…]+[」”』）)]*$")  # 句末标点；「5.」这种数字后的点不算

def units(sentences: list[dict]) -> list[dict]:
    """把小分句合成整句：到句末标点、停顿够长、或者已经够长为止。"""
    out: list[dict] = []
    cur: dict | None = None
    for k, s in enumerate(sentences):
        if cur is None:
            cur = {"start": s["start"], "end": s["end"], "text": s["text"]}
        else:
            cur["end"], cur["text"] = s["end"], cur["text"] + s["text"]
        nxt = sentences[k + 1] if k + 1 < len(sentences) else None
        if (nxt is None or _FINAL.search(s["text"].strip()) or nxt["start"] - s["end"] >= BREAK_GAP
                or cur["end"] - cur["start"] >= UNIT_MAX):
            out.append(cur)
            cur = None
    return _join_fragments(out)


def _chars(text: str) -> int:
    return len(re.findall(r"\w", text))


def _join_fragments(out: list[dict]) -> list[dict]:
    """几个字的碎片并进前一句（最开头的并进后一句）：不让半句话被单独删掉。"""
    joined: list[dict] = []
    for u in out:
        head_bit = len(joined) == 1 and _chars(joined[0]["text"]) < FRAGMENT_CHARS
        if joined and (_chars(u["text"]) < FRAGMENT_CHARS or head_bit):
            joined[-1] = {**joined[-1], "end": u["end"], "text": joined[-1]["text"] + u["text"]}
        else:
            joined.append(u)
    return joined


def sentence_cut(sentences: list[dict], i: int, duration: float, why: str) -> Cut:
    """删第 i 句：从它开口前到下一句开口前（连同后面的停顿），最后一句删到结尾。"""
    s = sentences[i]
    end = sentences[i + 1]["start"] - LEAD - CUT_LEAD if i + 1 < len(sentences) else duration
    text = f"{why} · {s['text']}" if why else s["text"]
    return Cut(round(max(0.0, s["start"] - CUT_LEAD), 3), round(max(s["end"], end), 3), KIND, text)


def kept_in(p: Plan, a: float, b: float) -> float:
    """剪后的视频里，原片 [a, b] 这一段还占多少秒。"""
    return (sum(max(0.0, min(b, y) - max(a, x)) for x, y in p.spans) / p.tempo
            + sum(max(0.0, min(b, y) - max(a, x)) / k for x, y, k in p.ff))


def choose(p: Plan, sentences: list[dict], marks: list[tuple[int, str]], target: float,
           slack: float = MILD, core: bool = False) -> list[Cut]:
    """从分最低的删起，删到剩下不超过目标的 1 + slack；开头结尾 KEEP_EDGES 句不动。
    core = True（用户选了硬压）：核心的句子、开头结尾也删。"""
    edge = 0 if core else KEEP_EDGES
    if p.kept <= target * (1 + slack) or len(sentences) <= 2 * edge:
        return []
    cuts = [sentence_cut(sentences, i, p.duration, marks[i][1]) for i in range(len(sentences))]
    gain = [kept_in(p, c.start, c.end) for c in cuts]
    order = sorted((i for i in range(edge, len(sentences) - edge) if _chars(sentences[i]["text"]) >= SHORT_CHARS),
                   key=lambda i: (marks[i][0], -gain[i]))
    left, out = p.kept, []
    for i in order:
        if left <= target * (1 + slack) or (marks[i][0] >= 5 and not core):  # 核心的再怎么也不删（除非用户选了硬压）
            break
        out.append(cuts[i])
        left -= gain[i]
    return sorted(out, key=lambda c: c.start)


def tempo_for(kept: float, target: float) -> float:
    """剩下的差额：整体加速多少（不到 TEMPO_MIN 不加速，最多 TEMPO_MAX）。"""
    need = kept / target if target > 0 else 1.0
    return 1.0 if need < TEMPO_MIN else round(min(TEMPO_MAX, need), 3)


def quicken(p: Plan, sentences: list[dict], target: float,
            within: Sequence[tuple[float, float]] | None = None, kind: str = "fast_forward",
            sounds: Sequence[tuple[float, float]] = ()) -> Plan:
    """还比目标长：留下的段里没人说话的部分改成快进（画面连着，不跳），倍速统一、刚好补上差额，最多 QUIET_MAX。
    within：只快进落在这些时段里的（助手录像里等模型的时候，先压这些）；None = 所有没人说话的部分。
    sounds：有声音的时段（点击声、音效）：快进的段是静音的，这些不快进，声音跟着留下。
    说话的部分照旧按整体加速走。返回改过的 plan（spans 拆开，快进段进 ff）。"""
    over = p.kept - target
    if over <= 0:
        return p
    talk = [(max(0.0, s["start"] - QUIET_PAD), s["end"] + QUIET_PAD) for s in sentences if s.get("text")] + list(sounds)
    spans: list[list[float]] = []
    quiet: list[tuple[float, float]] = []
    for a, b in p.spans:
        for x, y, q in _pieces(a, b, talk, within):
            (quiet.append((x, y)) if q else spans.append([x, y]))
    total = sum(y - x for x, y in quiet)
    if total <= 0:
        return p
    left = total / p.tempo - over  # 这些部分快进后还剩多久，正好补上差额
    k = QUIET_MAX if left <= total / QUIET_MAX else max(p.tempo, total / left)
    p.spans = _merge(spans)
    p.ff = sorted([*p.ff, *([x, y, round(k, 3)] for x, y in quiet)])
    p.removed = sorted([*p.removed, *({"from": round(x, 3), "to": round(y, 3), "kind": kind, "text": ""} for x, y in quiet)],
                       key=lambda r: r["from"])
    return p


def _pieces(a: float, b: float, talk: list[tuple[float, float]],
            within: Sequence[tuple[float, float]] | None) -> list[tuple[float, float, bool]]:
    """[a, b] 按说话、within 的边界切开：(开始, 结束, 能不能快进)；能快进的不到 QUIET_MIN 就不单独快进。"""
    marks = sorted({a, b, *(t for r in [*talk, *(within or [])] for t in r if a < t < b)})
    raw: list[tuple[float, float, bool]] = []
    for x, y in pairwise(marks):
        m = (x + y) / 2
        ok = not any(s <= m < e for s, e in talk) and (within is None or any(s <= m < e for s, e in within))
        if raw and raw[-1][2] == ok:
            raw[-1] = (raw[-1][0], y, ok)
        else:
            raw.append((x, y, ok))
    return [(x, y, ok and y - x >= QUIET_MIN) for x, y, ok in raw]


def _merge(spans: list[list[float]]) -> list[list[float]]:
    """首尾相接的段不合并（快进段要单独拿出来），只去掉空段、按时间排好。"""
    return sorted([a, b] for a, b in spans if b - a > 1e-6)
