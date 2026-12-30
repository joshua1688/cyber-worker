"""口播的分镜（talking-head storyboard）：一个人对着镜头从头讲到尾、画面不变的视频，按画面切出来的几张都一个样。
认出这种视频，挑几个重点，每个重点一格：第一句整张画面，后面几句只截字幕，叠在下面（subtitle_stack）。

认：整条视频都是同一个场景（Stillness），而且几乎一直在说话，两样都满足才算；
不看人脸、不看平台。中间切去别的画面、放课件的不算，照旧按画面切。
截：一句话说的时候画面上可能换两三条字幕，每条都截，不丢半句；画面上没有字幕就把台词写上去。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

import cv2
import numpy as np

from cyber_worker.automation.media import subtitle_stack as st
from cyber_worker.automation.media.line_break import halve, width, wrap
from cyber_worker.engine.ports.speech import Segment

EVERY = 1.0            # 隔几秒取一张小图比画面
SMALL = (32, 18)       # 小图多大
ALIKE, APART = 0.82, 18.0   # 一个时刻算「还是那张画面」：和底图的相关系数至少这么高、平均每格差得不超过这么多（0–255）
SAME_SHARE = 0.93      # 这么多时间都是那张画面
CELL_STILL = 12.0      # 一格和底图差得比这小算没动
STILL_CELLS = 0.4      # 至少这么多格子大部分时间没动（人在动，背景不动）
# 人动得大时整张图不那么像底图了，改看背景：大部分时间不变的格子是背景，背景没换就还是那个场景
BACK_STILL = 16.0      # 一格和底图差得比这小算没变
BACK_CELLS = 0.45      # 背景至少占这么多格子
BACK_NEAR = 0.7        # 一个时刻里背景有这么多格子没变，算没换场景
BACK_ALIKE = 0.65      # 整张图也得大体像底图
BACK_SHARE = 0.92      # 这么多时间都没换场景
# 课件、数据动画的底色也一直不变：它们停很久才整页换一次，人是每一秒都在动
MOVE = 4.0             # 隔一秒一格变了这么多算动了
ALIVE = 0.07           # 每一秒动的格子占比（中位数）至少这么多，才是真人在讲
FROZEN = 0.01          # 比这还少就是画面定住的
FROZEN_CHANGED = 0.03  # 定住的画面有这么多格子和底图不一样，算换了内容
CAPTION_ROWS = 4       # 小图最下面几行是字幕，换字不算动
TALK_SHARE = 0.6       # 说话占整条视频的时间
MIN_SECONDS = 30.0
STEP = 0.35            # 一句话里隔几秒看一眼换没换字幕
CAPTIONS = (4, 3, 2, 1)  # 一格叠几条字幕：同一张图里都一样，前面的优先
WRITE_WIDE = 0.62      # 自己写的字最宽占画面这么多：网格里右下角的时间标签碰不到
PEEK = 0.5             # 从头到尾数字幕时隔几秒看一眼
SAID_ALIKE = 0.5       # 字幕上的字有这么多在这句台词里，才是这句的字幕
WORKERS = 4
FILLER = re.compile(r"(?:[嗯呃额哦啊唉哎诶]|然后呢?|那个|就是|好的|好吧)*")  # 只有语气词、口头禅的小句：不写上去
STUTTER = re.compile(r"(就是|然后|因为|如果说|如果|这个|那个|[我你他她它这那在就能会])\1+")  # 口吃：写上去时只留一遍
PIECE = re.compile(r"[^，。；！？、,.;!?\s]+[，。；！？、,.;!?\s]*")


class Stillness:
    """边解码边记：整条视频是不是同一个场景。画面几乎不变的算；人动得大、背景没换的也算，但要确实是人在动。"""

    def __init__(self) -> None:
        self.small: list[np.ndarray] = []
        self._next = 0.0

    def add(self, t: float, rgb: np.ndarray) -> None:
        if t >= self._next:
            self._next = t + EVERY
            self.small.append(cv2.resize(rgb, SMALL, interpolation=cv2.INTER_AREA).astype(np.float32))

    def same(self) -> bool:
        if len(self.small) < MIN_SECONDS / EVERY / 2:
            return False
        shots = np.stack(self.small)
        base = np.median(shots, axis=0)
        apart = np.abs(shots - base)

        def flat(x: np.ndarray) -> np.ndarray:
            return (x - x.mean()) / (x.std() + 1e-3)
        like = np.array([float((flat(x) * flat(base)).mean()) for x in shots])
        share = float(((like >= ALIKE) & (apart.mean(axis=(1, 2, 3)) <= APART)).mean())
        still = float(((apart.mean(axis=3) < CELL_STILL).mean(axis=0) >= 0.8).mean())
        gap = apart.mean(axis=3)
        moving = self._moving(shots)
        if share >= SAME_SHARE and still >= STILL_CELLS:
            # 平时一动不动的（一张图配音、课件）：内容换过就是课件，得照画面切
            changed = (gap[:, :-CAPTION_ROWS] >= CELL_STILL).mean(axis=(1, 2)) > FROZEN_CHANGED
            return moving >= FROZEN or float(changed.mean()) <= 1 - SAME_SHARE
        back = (gap < BACK_STILL).mean(axis=0) >= 0.8
        if back.mean() < BACK_CELLS:
            return False
        held = (gap < BACK_STILL)[:, back].mean(axis=1) >= BACK_NEAR
        return float((held & (like >= BACK_ALIKE)).mean()) >= BACK_SHARE and moving >= ALIVE

    @staticmethod
    def _moving(shots: np.ndarray) -> float:
        """每一秒里动了的格子占多少（中位数），不看字幕那几行。"""
        moved = np.abs(np.diff(shots, axis=0)).mean(axis=3)[:, :-CAPTION_ROWS] > MOVE
        return float(np.median(moved.mean(axis=(1, 2))))


def talks(segments: list[Segment], seconds: float) -> bool:
    return seconds >= MIN_SECONDS and sum(x.end - x.start for x in segments if x.text) >= TALK_SHARE * seconds


@dataclass
class Moment:
    """一个重点：从哪开始、叠好的图、第一句的整张画面、图上的几句话。"""
    start: float
    image: np.ndarray
    frame: np.ndarray
    quotes: list[str]


@dataclass
class _Caption:
    frame: np.ndarray
    band: st.Band | None
    at: float
    text: str
    seen: int = 1
    segment: int = 0
    clipped: bool = False  # 下半截被画面切掉了
    fixed: st.Overlays | None = field(default=None, repr=False)

    @property
    def pair(self) -> tuple[np.ndarray, st.Band | None]:
        return self.frame, self.band


def _span(video: str, start: float, end: float, every: float = STEP) -> list[tuple[float, np.ndarray]]:
    """从 start 到 end 隔 every 秒一帧（顺着解码，不来回跳）。"""
    import av
    out: list[tuple[float, np.ndarray]] = []
    with av.open(video) as c:
        v = c.streams.video[0]
        c.seek(int(max(0.0, start) / float(v.time_base or 1 / 1000)), stream=v, backward=True)
        due = start
        for f in c.decode(v):
            if f.time is None or f.time < due - 0.02:
                continue
            if f.time > end and out:
                break
            out.append((float(f.time), f.to_ndarray(format="rgb24")))
            due = max(due + every, float(f.time))
            if due > end:
                break
    return out


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text)


def _unspaced(text: str) -> str:
    """折成两行的字幕认出来中间带空格：中文之间的去掉，英文单词之间的留着。"""
    return re.sub(r"(?<=[^\x00-\x7f])\s+(?=[^\x00-\x7f])", "", text)


def _said_in(shown: str, said: str) -> bool:
    """画面上这条字幕是不是这句台词的（语音转的字会错几个）。"""
    a, b = _plain(shown), _plain(said)
    if not a or not b:
        return False
    hit = sum(m.size for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return hit >= SAID_ALIKE * min(len(a), len(b))


def _captions(frames: list[tuple[float, np.ndarray]], place: tuple[int, int] | None, fixed: st.Overlays | None,
              segment: int) -> list[_Caption]:
    """一句话说的时候画面上依次挂过的字幕，每条留最清楚的一帧。"""
    out: list[_Caption] = []
    for t, f in frames:
        bands = [b for zone in st.zone_bands(f, fixed) for b in zone
                 if place is not None and b.top <= place[1] and place[0] <= b.bottom]
        if not bands:
            continue
        band = max(bands, key=lambda b: b.score)
        last = out[-1] if out else None
        if last is not None and st.same_subtitle(last.pair, (f, band), fixed):
            last.seen += 1
            if band.score > (last.band.score if last.band else 0):
                last.frame, last.band = f, band
        else:
            out.append(_Caption(f, band, t, "", segment=segment, fixed=fixed))
    best = max((c.band.score for c in out if c.band), default=0.0)
    return [c for c in out if c.band is not None and c.band.score >= st.CLEAR * best]


def _lines(text: str, room: int) -> list[str]:
    """台词按标点断开写成几行，一行不超过 room 个字，再长的折行。"""
    parts: list[str] = []
    for bit in PIECE.findall(text) or [text]:
        bit = STUTTER.sub(r"\1", bit.strip())
        if FILLER.fullmatch(_plain(bit)):
            continue
        if parts and len(_plain(parts[-1] + bit)) <= room:
            parts[-1] += bit
        elif parts and min(width(parts[-1]), width(bit)) <= STUB:  # 「当时，」不单独占一行：和旁边的一起折
            parts[-1:] = wrap(parts[-1] + bit, room)
        else:
            parts += wrap(bit, room)
    return [re.sub(r"[。；;]\s*", " ", x) for p in parts if (x := p.strip().rstrip("，。；、,.; "))]


HALT = re.compile(r"(?<=[^\x00-\x7f])[，、？！ ]\s*(?=[^\x00-\x7f])")  # 行中间的停顿（英文单词之间的空格不算）


STUB = 3   # 不超过这么多字的小句不单独成行


def _halt(line: str) -> re.Match[str] | None:
    """行中间能断开的停顿：断开后两边都不是孤零零的短词。"""
    return next((m for m in HALT.finditer(line)
                 if min(width(line[:m.start()]), width(line[m.end():])) > STUB), None)


def _spread(lines: list[str], count: int) -> list[str]:
    """行数不够 count 的，把最长的那行折开，直到够：行里本来就有停顿的先从停顿处断，不然按词断。"""
    lines = list(lines)
    while 0 < len(lines) < count:
        k = max(range(len(lines)), key=lambda i: (_halt(lines[i]) is not None, len(lines[i])))
        if halt := _halt(lines[k]):
            lines[k:k + 1] = [lines[k][:halt.start()].strip(), lines[k][halt.end():].strip()]
            continue
        two = halve(lines[k]) if len(_plain(lines[k])) >= 4 else []
        if len(two) < 2:
            break
        lines[k:k + 1] = [x.strip() for x in two]
    return lines


def _written(seg: Segment, frames: list[tuple[float, np.ndarray]], segment: int, room: int, count: int = 0) -> list[_Caption]:
    """画面上没有字幕：把这句台词写上去，写成 count 行。"""
    texts, n = _spread(_lines(seg.text, room), count), len(frames)
    return [_Caption(frames[min(n - 1, k * n // max(1, len(texts)))][1], None, seg.start, x, segment=segment)
            for k, x in enumerate(texts)]


def room_of(h: int, w: int) -> int:
    """自己写字幕时一行放得下几个字。"""
    return max(6, int(w * WRITE_WIDE / st.drawn_size(h, w)))


def _take(caps: list[_Caption]) -> list[_Caption]:
    """去掉前后重复的。"""
    out: list[_Caption] = []
    for c in caps:
        if out and (st.same_subtitle(out[-1].pair, c.pair, c.fixed) or (c.text and _plain(c.text) == _plain(out[-1].text))):
            continue
        out.append(c)
    return out


@dataclass
class _Cell:
    """一格的一种拼法。"""
    captions: list[_Caption]
    used: range          # 用了哪几个分句
    cost: float          # 0 = 句子完整、字也没被切


def _way(pick: list[int], captions: list[_Caption], count: int) -> _Cell | None:
    """一个重点凑成 count 条；比原来数的多出来的放不下，话就没说完。"""
    caps = _take(captions)
    if len(caps) < count:
        return None
    cost = (UNFINISHED if len(caps) > count else 0) + sum(c.clipped for c in caps[:count])
    return _Cell(caps[:count], range(pick[0], pick[-1] + 1), cost)


UNFINISHED = 2.5   # 话没说完比切掉一两条字还糟
ENOUGH_CELLS = 3   # 有这么多格是好的，差的就不要了：宁可少几格


def _arrange(picks: list[list[int]], captions: list[list[_Caption]], most: int) -> list[_Cell]:
    """picks：备选的重点，最重要的在前。选出最多 most 格，每格条数一样；句子不完整、字被切掉的让给后面的备选。"""
    best: tuple[float, list[_Cell]] | None = None
    for count in CAPTIONS:
        ways = [(w.cost + 0.15 * k, w) for k, p in enumerate(picks) if (w := _way(p, captions[k], count)) is not None]
        chosen: list[_Cell] = []
        for _, w in sorted(ways, key=lambda x: x[0]):
            if len(chosen) < most and not any(set(w.used) & set(c.used) for c in chosen):
                chosen.append(w)
        for limit in (1, UNFINISHED):  # 先只留一条字都没被切的，不够再放宽到话是完整的
            good = [c for c in chosen if c.cost < limit]
            if len(good) >= min(ENOUGH_CELLS, len(chosen)):
                chosen = good
                break
        if not chosen:
            continue
        cost = sum(c.cost for c in chosen) / len(chosen) + (min(most, len(picks)) - len(chosen)) * 0.5
        if best is None or cost < best[0] - 0.2:
            best = (cost, chosen)
    return best[1] if best else []


@dataclass(frozen=True)
class Shown:
    """画面上挂过的一条字幕：什么时候、字被画面切掉一截没有。"""
    at: float
    clipped: bool


def on_screen(video: str, seconds: float, fixed: st.Overlays | None) -> list[Shown]:
    """从头到尾画面上依次挂过哪些字幕。"""
    size = seconds / WORKERS

    def scan(k: int) -> list[tuple[float, st.Band, bool]]:
        out: list[tuple[float, st.Band, bool]] = []
        last: tuple[np.ndarray, st.Band | None] | None = None
        for t, f in _span(video, k * size, (k + 1) * size, PEEK):
            band = st.find_band(f, fixed)
            if band is None:
                continue
            if last is None or not st.same_subtitle(last, (f, band), fixed):
                out.append((t, band, st.clipped(f, band, fixed)))
            last = (f, band)
        return out
    with ThreadPoolExecutor(WORKERS) as pool:
        seen = [x for part in pool.map(scan, range(WORKERS)) for x in part]
    if not seen:
        return []
    top, bottom = (float(np.median([getattr(b, k) for _, b, _ in seen])) for k in ("top", "bottom"))
    return [Shown(t, cut) for t, b, cut in seen if b.top <= bottom and top <= b.bottom and b.score >= st.ENOUGH / 2]


@dataclass(frozen=True)
class Passage:
    """能单独放成一格的一段话：连着的几个分句（segments 的下标），正好 count 条字幕。"""
    clauses: tuple[int, ...]
    count: int
    clipped: int     # 有几条字被画面切掉了


PAUSE = 0.35      # 两个分句之间停这么久，可能是说完了一层意思
LONGEST = 10      # 一段最多几个分句
SHORTEST = 14     # 一段至少这么多字，再短说不清一件事
FINAL = re.compile(r"[。！？!?…]\s*$")   # 语音转的句号常断错，只当作「可能说完了」
TURN = re.compile(r"但|可是|不过|然后|所以|因为|而且|后来|结果|就是|其实|如果|虽然|首先|第[一二三四五]")  # 从这些词起是新的一层
PARTICLE = re.compile(r"[啊呀嘛哈吧哦呢]+$")
# 停在这些字上，话多半没说完
DANGLING = re.compile(r"(?:[我你他她它跟和与把被让给说在从对是的]|我们|你们|他们|就是|因为|所以|但是|而且|然后|如果|或者|还是|"
                      r"虽然|这个|那个|这种|那种|一个|完全|没有|需要|觉得|关于|时候|以后|之后|的话|那会儿?|那天|[呃嗯])$")
REPEAT = re.compile(r"([^\W\d_]{2,8})[，、\s]*\1|(\d+[^\W\d_]?)\2|([^\W\d_])\3\3|([我你他她它那这在就要比都没很])\4|"
                    r"([^\W\d_])[，、。\s]+\5")


# 开场、收尾的客套话：放成一格没有内容
GREETING = re.compile(r"大家好|(?:朋友|家人|同学|观众)们好|欢迎(?:来到|收看|收听)|"
                      r"点个?赞|点个?关注|关注(?:我|一下)|一键三连|订阅|下期(?:再见|见)|拜拜")


def _ends(text: str, following: str | None, gap: float) -> bool:
    """说到这个分句能不能停：后面有停顿、句号或者转到下一层意思，而且这句本身不是半截。"""
    if following is not None and not (gap >= PAUSE or FINAL.search(text) or TURN.match(following)):
        return False
    bare = _plain(text)
    if bare.endswith("呢") and not re.search(r"[？?]\s*$", text):
        return False  # 「我进去的时候呢，」「然后呢，」：后面才是要说的
    asked = bool(re.search(r"[？?！!]\s*$", text))
    return asked or DANGLING.search(PARTICLE.sub("", bare)) is None


def passages(segments: list[Segment], shown: list[Shown] | None, room: int, most: int) -> list[Passage]:
    """从整个视频里列出所有能放成一格的段落，条数都一样，头尾都落在说话的停顿处；是不是真的读得懂由模型判断。
    字没被切的够用就只留它们。shown：画面自带的字幕（None = 自己写，一行 room 个字）。"""
    n = len(segments)
    texts = [s.text.strip() for s in segments]
    gaps = [segments[i + 1].start - segments[i].end for i in range(n - 1)] + [0.0]
    ends = [_ends(texts[i], texts[i + 1] if i + 1 < n else None, gaps[i]) for i in range(n)]
    # 前一句停在半截上（「我在食堂那种。」），这句是接着它说的，不能当开头
    half = [not FILLER.fullmatch(_plain(x)) and DANGLING.search(PARTICLE.sub("", _plain(x))) is not None for x in texts]
    rested = [i == 0 or gaps[i - 1] >= PAUSE or bool(FINAL.search(texts[i - 1])) for i in range(n)]
    starts = [i == 0 or bool(TURN.match(texts[i])) or (rested[i] and not half[i - 1]) for i in range(n)]
    found: dict[int, list[Passage]] = {c: [] for c in CAPTIONS}
    for a in range(n):
        if not starts[a] or FILLER.fullmatch(_plain(texts[a])):
            continue
        for b in range(a, min(n, a + LONGEST)):
            text = "".join(texts[a:b + 1])
            if not ends[b] or len(_plain(text)) < SHORTEST or REPEAT.search(text) or GREETING.search(text):
                continue
            if shown is None:
                count, clipped = len(_lines(text, room)), 0
                if count == CAPTIONS[0] - 1:
                    count = CAPTIONS[0]  # 自己写的能多折一行
            else:
                mine = [s for s in shown if segments[a].start <= s.at < segments[b].end]
                count, clipped = len(mine), sum(s.clipped for s in mine)
            if count in found:
                found[count].append(Passage(tuple(range(a, b + 1)), count, clipped))
    best: list[Passage] = []
    cleanest = 0
    for count in CAPTIONS:
        clean = [p for p in found[count] if not p.clipped]
        if len(clean) >= most * SPARE:
            return clean
        # 干净的不够：补上只切掉一条字的，还不够才用别的；整档一起补，不会只补到开头那几段
        got = clean
        for worse in ([p for p in found[count] if p.clipped == 1], [p for p in found[count] if p.clipped > 1]):
            if len(got) < most * SPARE:
                got = got + worse
        if got and (not best or len(clean) > cleanest * 1.3):
            best, cleanest = got, len(clean)
    return sorted(best, key=lambda p: p.clauses)


SPARE = 3   # 可选的段落至少是要的格数的这么多倍，模型才有得挑


def lasting(video: str, seconds: float) -> st.Overlays | None:
    """标题、水印这些一直都在的字。"""
    probes = st.grab(video, st.probe_times(seconds))
    return st.lasting_text(probes) if probes else None


def moments(video: str, segments: list[Segment], picks: list[list[int]], count: int, most: int,
            fixed: st.Overlays | None, step: Callable[[float], None] = lambda done: None) -> list[Moment]:
    """picks：备选的重点各是哪几个分句（segments 的下标），最重要的在前；count：自己写字幕时写几行。
    做成最多 most 格，按时间排，都一样高。"""
    todo = sorted({i for p in picks for i in p})
    looked: dict[int, list[tuple[float, np.ndarray]]] = {}

    def look(i: int) -> None:
        s = segments[i]
        looked[i] = _span(video, s.start + 0.05, max(s.start + 0.1, s.end - 0.05))
        step(len(looked) / len(todo) * 0.7)
    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(look, todo))
    main = [i for i in todo if looked[i]]
    if not main:
        return []
    place = st.shared_band([[f for _, f in looked[i]] for i in main], fixed)
    found = {i: _captions(looked[i], place, fixed, i) for i in todo}
    hit = [c.band.score for i in main for c in found[i] if c.band is not None]
    if sum(1 for i in main if found[i]) * 2 >= len(main) and hit and sum(hit) / len(hit) >= st.ENOUGH:
        _read(found, segments, fixed)
        captions = [[c for i in p for c in found[i]] for p in picks]
    else:
        captions = []
        for p in picks:  # 整段一起写：停顿断开的半截话接回来
            frames = [f for i in p for f in looked[i]]
            said = Segment(segments[p[0]].start, segments[p[-1]].end, "".join(segments[i].text for i in p))
            captions.append(_written(said, frames, p[0], room_of(*frames[0][1].shape[:2]), count) if frames else [])
    step(0.9)
    cells = _arrange(picks, captions, most)
    cells.sort(key=lambda c: c.used[0])

    def stacked(c: _Cell, height: int = 0) -> np.ndarray:
        lines = [st.Line(x.at, x.at, x.text) for x in c.captions]
        return st.stack([x.pair for x in c.captions], lines, fixed, height)[0]
    tall = max((stacked(c).shape[0] for c in cells), default=0)
    out = [Moment(segments[c.captions[0].segment].start, stacked(c, tall), c.captions[0].frame,
                  [x.text or segments[x.segment].text for x in c.captions]) for c in cells]
    step(1.0)
    return out


def _read(found: dict[int, list[_Caption]], segments: list[Segment], fixed: st.Overlays | None) -> None:
    """认出每条字幕上的字，只留是这句台词的。"""
    every = [c for caps in found.values() for c in caps]
    for c, text in zip(every, st.read_strips([c.pair for c in every], [(0, 0)] * len(every)), strict=True):
        c.text = _unspaced(text)
        c.clipped = c.band is not None and st.clipped(c.frame, c.band, fixed)
    for i, caps in found.items():  # 一句开头、结尾常带着邻句的字幕：只留这句的；字没认出来就留挂得最久的
        kept = [c for c in caps if _said_in(c.text, segments[i].text)] or sorted(caps, key=lambda c: -c.seen)[:1]
        if len(kept) == 1 and kept[0].clipped:
            kept[0].text = segments[i].text.rstrip("，。；、,.; ")  # 下半截切在画面外，认不全：写这句台词
        found[i] = kept


CHUNK = 15.0   # 一个重点到下一个重点之间说的话，按这么长分行（找片段、写总结要知道哪句在什么时候）


def rows_of(found: list[Moment], paths: list[tuple[str, str]], segments: list[Segment], seconds: float) -> list[dict]:
    """每个重点一个分镜，管到下一个重点开始；里面的话按 CHUNK 秒再分行，后面几行记成回到同一个分镜。
    paths：每个重点的（叠好的图, 整张画面）。"""
    edges = [0.0, *(m.start for m in found[1:]), seconds]
    rows: list[dict] = []
    for k, (m, (image, frame)) in enumerate(zip(found, paths, strict=True)):
        begin, end = edges[k], edges[k + 1]
        cuts = [begin]
        for s in segments:
            if s.text and begin < s.start < end and s.start - cuts[-1] >= CHUNK:
                cuts.append(s.start)
        for j, (a, b) in enumerate(zip(cuts, [*cuts[1:], end], strict=True)):
            row = {"index": k + 1, "start": round(a, 2), "end": round(b, 2), "image": image, "take": 1, "part": 0,
                   "repeat": j > 0, "talk": True}
            rows.append(row if j else row | {"at": round(m.start, 2), "quotes": m.quotes, "frame": frame})
    return rows


def save(found: list[Moment], folder: Path, name: Callable[[int], str], quality: int) -> list[tuple[str, str]]:
    from PIL import Image
    out = []
    for k, m in enumerate(found, 1):
        image = folder / name(k)
        frame = image.with_stem(image.stem + "-frame")
        Image.fromarray(m.image).save(image, quality=quality)
        Image.fromarray(m.frame).save(frame, quality=quality)
        out.append((str(image), str(frame)))
    return out
