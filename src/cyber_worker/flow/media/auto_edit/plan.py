"""综合判断（edit decision）：每一格时间看声音、画面、话，决定留哪些段、哪些长空闲快进。
任何一个信号说「这里有内容 / 这里别下刀」，就不剪。

- 有人在说话（比背景高出一截，落在识别出的句子附近）：留，前后留 LEAD / TAIL 余量，不剪字头字尾
- 没人说话但有别的声音（弹琴、音效）：留
- 没人说话的空闲里，画面出了新东西：护住出现的那一下
- 两段话之间的停顿（口播剪辑的常规做法）：PAUSE_LONG 以内是说话的节奏，不动；问句、感叹句后面 EMPHASIS_PAUSE 以内
  留给观众反应，不动；更长的缩到 PAUSE_TO，停顿留在上一句说完之后，剪辑点落在下一句开口前 CUT_LEAD
  （跳的那一下被下一句的声音盖住，不会「停一下、跳一下、再停一下」）
- 片头开口前的空白留 HEAD_KEEP，片尾说完后的空白留 TAIL_KEEP
- 没人说话、画面也没新东西的长空闲：开头留 IDLE_KEEP 交代，剩下的压成一小段快进（录屏常见）
- 剪辑点放在空隙里最安静的地方，躲开比平常明显大的动作（光标游动、抬手）
- 明确要删的（卡壳、语气词、结巴、整句口头禅、说错重来）不受「空隙太短不剪」影响
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from .disfluency import Cut
from .signals import Visual

VOICE = 0.3                 # 比背景高出（说话音量 - 背景）的几成算有声音
QUIET_DB = -45              # 再低就一律算没声音（录屏没人说话时是数字静音，背景值低得离谱）
LEAD, TAIL = 0.12, 0.2      # 说话前后留的余量
NEAR_TALK = 0.5             # 离句子这么近的声音算说话，更远的算别的声音
MIN_CUT = 0.3               # 空闲比这短不剪：剪了太碎
PAUSE_LONG = 1.0            # 句间停顿超过这么长才缩短（以内是正常的说话节奏）
EMPHASIS_PAUSE = 1.5        # 问句、感叹句后面的停顿：这么长以内都留着
PAUSE_TO = 0.5              # 过长的停顿缩到多长
CUT_LEAD = 0.08             # 剪辑点落在下一句开口前多少
HEAD_KEEP = 0.3             # 片头：开口前留多少
TAIL_KEEP = 0.6             # 片尾：说完后留多少
MIN_SPAN = 0.3              # 两刀之间留下的比这短就一起剪掉：只剩一两帧会闪一下（flash frame）
MIN_PAUSE_CUT = 0.2         # 停顿里能剪掉的不到这么长就不剪
IDLE_KEEP = 1.5             # 很长的空闲：开头留多久交代
NEW_BEFORE, NEW_AFTER = 0.25, 0.75  # 新东西出现的那一下前后护住多久
BIG_MOVE = 3.0              # 动作量比附近平常大几倍算大动作
MOVE = 3                    # 动作量至少这么多像素才算在动
BASE_WIN = 20               # 「附近平常」看前后几个画面采样点
FF_MIN = 2.0                # 空闲里要去掉的部分至少这么长才快进，更短的直接剪
FF_SHARE = 0.05             # 快进后的长度 ≈ 原长的几成
FF_SHORT, FF_LONG = 0.8, 2.0  # 快进最短、最长多久
FADE = 0.01                 # 拼接处声音淡入淡出


@dataclass
class Plan:
    duration: float
    spans: list[list[float]]                            # 原速留的段 [开始, 结束]
    ff: list[list[float]] = field(default_factory=list)  # 快进的段 [开始, 结束, 倍速]
    removed: list[dict] = field(default_factory=list)   # 每一处剪了什么：{from, to, kind, text}（核对用）
    tempo: float = 1.0                                   # 留下的段整体加速（声音保持音调）；1 = 原速

    @property
    def kept(self) -> float:
        return sum(b - a for a, b in self.spans) / self.tempo + sum((b - a) / k for a, b, k in self.ff)

    def segments(self) -> list[tuple[float, float, float]]:
        """按时间排好的 (开始, 结束, 倍速)；留下的段倍速是 tempo（有声音），快进段是它自己的倍速（静音）。"""
        return sorted([(a, b, self.tempo) for a, b in self.spans] + [(a, b, k) for a, b, k in self.ff])

    def voiced(self, a: float) -> bool:
        """从 a 开始的这段是留下的（有声音），不是快进。"""
        return any(x == a for x, _ in self.spans)

    def out_time(self, t: float) -> float:
        """原片第 t 秒在剪后的视频里是第几秒（落在剪掉的地方就算它后面那一刻）。"""
        done = 0.0
        for a, b, k in self.segments():
            if t < a:
                return done
            if t < b:
                return done + (t - a) / k
            done += (b - a) / k
        return done

    def to_json(self) -> dict:
        return {"duration": round(self.duration, 3), "kept": round(self.kept, 3), "spans": self.spans, "ff": self.ff,
                "tempo": round(self.tempo, 3),
                "removed": [{**r, "out": round(self.out_time(r["from"]), 2)} for r in self.removed], "fade": FADE}


def _mask(spans, n: int, hop: float, lead: float = 0.0, tail: float = 0.0) -> np.ndarray:
    m = np.zeros(n, bool)
    for a, b in spans:
        m[max(0, int((a - lead) / hop)):min(n, int(np.ceil((b + tail) / hop)))] = True
    return m


def runs(m: np.ndarray) -> list[tuple[int, int]]:
    """连续为 True 的 [开始格, 结束格)。"""
    d = np.diff(np.r_[0, m.astype(np.int8), 0])
    return list(zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist(), strict=True))


def _ends_with_question(sentences: list[dict], t: float) -> bool:
    """t 秒说完的那句话是问句、感叹句（后面的停顿留给观众反应）。"""
    said = [s for s in sentences if s.get("text") and s["start"] < t]
    return bool(said) and said[-1]["text"].rstrip().endswith(("？", "?", "！", "!"))


def _talk_gap(a: int, b: int, n: int, hop: float, before: bool, after: bool, sentences: list[dict],
              big: np.ndarray) -> tuple[int, int, str] | None:
    """说话旁边的空档 [a, b)（已经扣掉说话前后的余量）：剪哪一段，不剪给 None。
    句间停顿：不长不剪；过长的留 PAUSE_TO 在上一句之后，剪到下一句开口前 CUT_LEAD。片头留 HEAD_KEEP，片尾留 TAIL_KEEP。"""
    end, onset = a * hop - TAIL, b * hop + LEAD  # 上一句真说完、下一句真开口
    if before and after:
        limit = EMPHASIS_PAUSE if _ends_with_question(sentences, end) else PAUSE_LONG
        if onset - end <= limit:
            return None
        c1, c2, kind = round((end + PAUSE_TO - CUT_LEAD) / hop), round((onset - CUT_LEAD) / hop), "pause"
    elif after and a == 0:
        c1, c2, kind = 0, round((onset - HEAD_KEEP) / hop), "head"
    elif before and b == n:
        c1, c2, kind = round((end + TAIL_KEEP) / hop), n, "tail"
    else:
        return None  # 一边说话、一边是别的内容（画面、音乐）：不动
    c1, c2 = max(0, c1), min(n, c2)
    while c2 > c1 and big[c2 - 1]:  # 剪辑点别落在大动作当中（光标游到一半）：往前挪，多留一点
        c2 -= 1
    while c1 < c2 and big[c1]:
        c1 += 1
    return (c1, c2, kind) if (c2 - c1) * hop >= MIN_PAUSE_CUT else None


def decide(db: np.ndarray, hop: float, vis: Visual, sentences: list[dict], cuts: list[Cut], duration: float,
           loose: float = 0.0) -> Plan:
    """loose（0–1）：每段空闲原速多留几成（给了目标时长、剪完还短很多时放宽，用够时长，片子更完整）。"""
    n = max(len(db), int(np.ceil(duration / hop)))
    db = np.pad(db, (0, n - len(db)), constant_values=-120.0) if len(db) < n else db
    t = np.arange(n) * hop

    # ---- 信号层 ----
    floor, loud = (np.percentile(db, 10), np.percentile(db, 90)) if n else (-120.0, -120.0)
    sound = db >= max(QUIET_DB, floor + (loud - floor) * VOICE)
    near = _mask([(s["start"], s["end"]) for s in sentences if s.get("text")], n, hop, NEAR_TALK, NEAR_TALK)
    voice, other = sound & near, sound & ~near
    events = [float(x) for x, sc in zip(vis.ts, vis.score, strict=True) if sc > 0]
    new = _mask([(e, e) for e in events], n, hop, NEW_BEFORE, NEW_AFTER)
    if len(vis.ts):
        base = np.array([np.median(vis.motion[max(0, i - BASE_WIN):i + BASE_WIN]) for i in range(len(vis.motion))])
        big = np.interp(t, vis.ts, vis.motion) > np.maximum(MOVE, BIG_MOVE * np.interp(t, vis.ts, base))
    else:
        big = np.zeros(n, bool)

    # ---- 语境层：明确要删的 ----
    gone = _mask([(c.start, c.end) for c in cuts], n, hop)

    core = (_mask([(a * hop, b * hop) for a, b in runs(voice)], n, hop, LEAD, TAIL) | other) & ~gone
    half = int(0.5 / hop)
    talk_side = lambda a, b: a > 0 and b < n and voice[max(0, a - half):a].any() and voice[b:b + half].any()  # noqa: E731
    pause = np.zeros(n, bool)
    for a, b in runs(~core):
        if talk_side(a, b):
            pause[a:b] = True
    content = core | (new & ~pause)  # 停顿里换了字幕之类不算：剪掉中间一截，新东西还在，只是早一点出来

    # ---- 下刀层 ----
    keep = content.copy()
    ff, removed, talk_cuts = [], [], []
    for a, b in runs(~content):
        g = (b - a) * hop
        before = a > 0 and voice[max(0, a - half):a].any()
        after = b < n and voice[b:b + half].any()
        if before or after:  # 说话的前后：停顿、片头、片尾按口播剪辑的常规做法
            cut = _talk_gap(a, b, n, hop, before, after, sentences, big)
            if cut is None:
                keep[a:b] = True
            else:
                c1, c2, kind = cut
                keep[a:b] = True
                talk_cuts.append((c1, c2))
                removed.append({"from": round(c1 * hop, 3), "to": round(c2 * hop, 3), "kind": kind, "text": ""})
            continue
        hold, least = IDLE_KEEP + loose * max(0.0, g - IDLE_KEEP), MIN_CUT
        if g < MIN_CUT or g - hold < least:
            keep[a:b] = True
            continue
        cut_len = int((g - hold) / hop)
        at = a + int(hold / hop)  # 空闲：留开头交代，后面去掉
        c1, c2 = at, at + cut_len
        while c1 < c2 and big[c1]:
            c1 += 1
        while c2 > c1 and big[c2 - 1]:
            c2 -= 1
        if (c2 - c1) * hop < least:
            keep[a:b] = True
            continue
        keep[a:c1] = True
        keep[c2:b] = True
        span = (c2 - c1) * hop
        if span >= FF_MIN:  # 长空闲：不硬剪，压成一小段快进，画面连贯
            shown = float(np.clip(span * FF_SHARE, FF_SHORT, FF_LONG))
            ff.append([round(c1 * hop, 3), round(c2 * hop, 3), round(span / shown, 1)])
            removed.append({"from": round(c1 * hop, 3), "to": round(c2 * hop, 3), "kind": "fast_forward", "text": ""})
        else:
            removed.append({"from": round(c1 * hop, 3), "to": round(c2 * hop, 3), "kind": "idle", "text": ""})
    for c1, c2 in talk_cuts:  # 剪辑点落在下一句开口前，会剪进说话前的那点余量：照剪
        keep[c1:c2] = False
    keep &= ~gone  # 明确要删的：一定删
    ff = [x for a, b, k in ff for x in _minus([a, b, k], cuts)]  # 快进的那段里有明确要删的：删掉的不快进
    for c in cuts:
        removed.append({"from": c.start, "to": c.end, "kind": c.kind, "text": c.text})
    spans = []
    for a, b in runs(keep):
        lo, hi = round(a * hop, 3), round(min(b * hop, duration), 3)
        if hi > lo:
            spans.append([lo, hi])
    spans = no_flash(spans)
    removed.sort(key=lambda r: r["from"])
    return Plan(round(duration, 3), spans, ff, removed)


def sound_spans(db: np.ndarray, hop: float, pad: float = NEAR_TALK) -> list[tuple[float, float]]:
    """有声音的时段（说话、点击声、音效……，和 decide 用的同一条线），前后各留 pad。"""
    if not len(db):
        return []
    floor, loud = np.percentile(db, 10), np.percentile(db, 90)
    sound = db >= max(QUIET_DB, floor + (loud - floor) * VOICE)
    return [(max(0.0, a * hop - pad), b * hop + pad) for a, b in runs(sound)]


def no_flash(spans: list[list[float]]) -> list[list[float]]:
    """去掉闪帧：两刀之间只剩不到 MIN_SPAN 的一小截，播出来是一闪，和两边的剪掉合成一刀。"""
    kept = [x for x in spans if x[1] - x[0] >= MIN_SPAN]
    return kept or spans


def _minus(seg: list[float], cuts: list[Cut]) -> list[list[float]]:
    """[开始, 结束, 倍速] 去掉落在 cuts 里的部分，剩下的几截。"""
    out = [seg]
    for c in cuts:
        nxt = []
        for a, b, k in out:
            if c.end <= a or c.start >= b:
                nxt.append([a, b, k])
                continue
            if c.start > a:
                nxt.append([a, round(c.start, 3), k])
            if c.end < b:
                nxt.append([round(c.end, 3), b, k])
        out = nxt
    return [x for x in out if x[1] - x[0] > 0.05]


def only_cuts(duration: float, cuts: list[Cut]) -> Plan:
    """只剪指定的几段（口述「1 分 20 秒以后不要」）：别的原样留着，不做自动精剪。"""
    spans = no_flash([x[:2] for x in _minus([0.0, round(duration, 3), 1.0], cuts)])
    removed = sorted(({"from": c.start, "to": min(c.end, duration), "kind": c.kind, "text": c.text} for c in cuts),
                     key=lambda r: r["from"])
    return Plan(round(duration, 3), spans, [], removed)


def speed_up(p: Plan, ranges: Sequence[tuple[float, float]], k: float, kind: str) -> Plan:
    """留下的段里落在 ranges 的部分改成 k 倍速快进（连着的一串操作快一点播完），记进 removed。"""
    if k <= 1 or not ranges:
        return p
    spans, ff = [], list(p.ff)
    for a, b in p.spans:
        at = a
        for x, y in sorted(ranges):
            lo, hi = max(at, x), min(b, y)
            if hi - lo < MIN_SPAN:
                continue
            if lo > at:
                spans.append([at, lo])
            ff.append([round(lo, 3), round(hi, 3), k])
            p.removed.append({"from": round(lo, 3), "to": round(hi, 3), "kind": kind, "text": ""})
            at = hi
        if b > at:
            spans.append([at, b])
    p.spans, p.ff = spans, sorted(ff)
    p.removed.sort(key=lambda r: r["from"])
    return p
