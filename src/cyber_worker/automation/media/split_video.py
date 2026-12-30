"""大视频切成几段发到聊天平台：每段装到接近平台的大小上限，绝不超过，切在一句话说完的地方。

按大小贪心装（greedy bin filling）：先读一遍每个数据包多大（不解码），一段从头往后装，快满的最后一截里找
「整句说完、后面停了一下」的地方（自动剪辑认整句的办法 condense.units）切，再装下一段，最后一段是剩下的。
候选不止一个时把前后的话交给模型挑意思最完整的；没接模型按停顿和句末标点挑。没人说话就切在安静的关键帧上。

不重新编码（stream copy / remux）：画质不变，也快。视频只能从关键帧开始，所以切点不在关键帧上时，
后一段从前面最近的关键帧开始，开头重复几秒，不会漏内容。
出来的每一段都量一遍，超了就把切点往前挪再出。原片没法直接切（编码不通用、关键帧隔得太远）才重新编码，
压不到上限内就一次次降码率、缩画面；实在不行整个报错，不交出超大的文件。

子进程入口：python -m cyber_worker.automation.media.split_video 视频 输出目录 上限字节数 [语音模型目录]
一行一个 `@cw {json}`：step（在做什么）、done（{pieces: [路径…], how: sentences | quiet, copied}）、error。
模型按环境变量 CW_LLM_*（父进程按 设置 › 模型服务 给）；输出目录里另放 cover.jpg（各段共用的封面）、
pieces.json（每段在整个视频里从几秒到几秒：{文件名: [起, 止]}）。
"""
from __future__ import annotations

import json
import math
import shutil
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path

import numpy as np

from .auto_edit.condense import units

EVENT = "@cw "
MB_RATIO = 1e6 / (1 << 20)  # 平台写的「50 MB」可能按 1000 进位算：按小的那种算，两种都不超
FILL = 0.99          # 按数据包算大小时装到上限的这么多（文件头、索引留一点）
WINDOW = 0.08        # 切点在装满前的最后多少里找（占一段的大小）
WIDE = 0.2           # 这一截里一个句子结尾都没有：放宽到这么多
PACKET_COST = 16     # mp4 索引里每个数据包大约占几个字节
COPY_VIDEO = ("h264", "hevc")  # 能直接切的画面编码（各聊天软件都能放）
COPY_AUDIO = ("aac", "mp3")
REPEAT_MAX = 10.0    # 后一段开头最多重复几秒；关键帧隔得更远就改切在关键帧上
SHRINK = 0.97        # 出来的文件还是超了：少装这么多再出一次
TRIES = 8            # 一段最多出几次
MAX_PIECES = 20      # 最多切几段；再多就不切（发出去也没人看得完）
MIN_PAUSE = 0.15     # 两句之间至少停这么久才能切（太短会切掉下一句的字头）
PAUSE_KEEP = 0.4     # 切在停顿里离上一句结尾最多这么远（停顿再长也不往后挪，后一段开头少等）
CONTEXT = 2          # 每个候选前后各给模型看几句
TEXT_MAX = 60        # 每句最多给模型看几个字
HOP = 0.1            # 找安静的地方：每这么多秒算一次响度
AUDIO_RATE = 16_000  # 找安静的地方用的采样率
ENCODE_FILL = 0.9    # 重新编码时按上限的这么多定码率（编码器会有波动）
SCALE_STEP = 0.8     # 重新编码还是超了：画面宽高缩到这么多再出（只降码率，编码器到了底线就不听了）
MIN_VIDEO_RATE = 200_000
LATE_WEIGHT = 1.5    # 没接模型时：离装满远多少扣多少分（每段尽量装满）
REPEAT_WEIGHT = 0.1  # 没接模型时：后一段开头每多重复一秒扣多少分
# 下一句用这些开头：还在接着上一句的意思说（承接、转折、因果），有别的候选时不切在它前面
CONTINUES = ("而", "所以", "但", "因为", "因此", "然后", "并且", "而且", "不过", "可是", "于是", "那么", "或者", "以及")

ASK = """你在帮人把一个长视频切成几段发到聊天软件。下面是这一段快装满时可以切的几个地方，每个都在一句话说完之后。
挑一个意思最完整的结尾：前面一件事、一个意思刚好说完，后面开始说新的；不要切在话说到一半、
前后紧接着在说同一件事的地方。几个都一样完整时，挑最晚的（每段尽量装满）。
只回 JSON：{"pick": 编号, "why": "不超过 10 个字的理由"}"""


class CannotCopy(Exception):
    """这个视频不能不重新编码就切开。"""


def room(limit: int) -> int:
    """一个文件最多能多大（字节）。"""
    return int(limit * MB_RATIO)


def piece_count(size: int, limit: int) -> int:
    """至少要切几段。"""
    return max(1, math.ceil(size / max(1.0, room(limit) * FILL)))


def candidates(us: Sequence[dict], duration: float) -> list[tuple[float, int]]:
    """可以切的地方：(切点秒数, 切点前那一整句的序号)。切在两句之间的停顿里，离上一句结尾不超过 PAUSE_KEEP。"""
    out = []
    for i, u in enumerate(us[:-1]):
        gap = float(us[i + 1]["start"]) - float(u["end"])
        if gap >= MIN_PAUSE:
            out.append((round(float(u["end"]) + min(gap / 2, PAUSE_KEEP), 3), i))
    if us and float(us[-1]["end"]) < duration - 1:  # 最后一句之后到结尾没人说话
        out.append((round(float(us[-1]["end"]) + PAUSE_KEEP, 3), len(us) - 1))
    return out


def _clock(t: float) -> str:
    return f"{int(t // 60)}:{int(t % 60):02d}"


def _gap_after(us: Sequence[dict], i: int, duration: float) -> float:
    nxt = float(us[i + 1]["start"]) if i + 1 < len(us) else duration
    return nxt - float(us[i]["end"])


def _guess(us: Sequence[dict], cands: list[tuple[float, int]], early: float, full: float, duration: float,
           repeat: Callable[[float], float]) -> int:
    """没接模型时挑：句末标点、停得久的优先，再看装得多满、后一段开头重复得少不少。"""
    def score(c: tuple[float, int]) -> float:
        t, i = c
        final = 1.0 if str(us[i]["text"]).rstrip()[-1:] in "。！？!?…." else 0.0
        return (final + min(_gap_after(us, i, duration), 1.5) - LATE_WEIGHT * (full - t) / max(full - early, 1e-6)
                - REPEAT_WEIGHT * repeat(t))
    return max(range(len(cands)), key=lambda k: score(cands[k]))


def continues(us: Sequence[dict], i: int) -> bool:
    """切点后面那句是接着前面说的（以「而 / 所以 / 但是……」开头）。"""
    nxt = str(us[i + 1]["text"]).lstrip(" ，,。") if i + 1 < len(us) else ""
    return nxt.startswith(CONTINUES)


def _ask_pick(us: Sequence[dict], cands: list[tuple[float, int]], full: float,
              ask: Callable[[str, str], dict | None]) -> int | None:
    lines = [f"到 {_clock(full)} 就装满了，只能切在它前面。"]
    for k, (t, i) in enumerate(cands):
        before = "".join(str(u["text"]) for u in us[max(0, i - CONTEXT + 1):i + 1])[-TEXT_MAX:]
        after = "".join(str(u["text"]) for u in us[i + 1:i + 1 + CONTEXT])[:TEXT_MAX]
        lines.append(f"{k}. 切在 {_clock(t)}（离装满还有 {max(0.0, full - t):.0f} 秒）\n"
                     f"   前面：「{before}」\n   后面：「{after or '（后面没人说话）'}」")
    got = ask(ASK, "\n".join(lines))
    try:
        pick = int((got or {}).get("pick"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return pick if 0 <= pick < len(cands) else None


def choose_cut(us: Sequence[dict], duration: float, early: float, wide: float, full: float, keys: Sequence[float],
               ask: Callable[[str, str], dict | None] | None = None,
               loud: np.ndarray | None = None) -> tuple[float, str]:
    """这一段切在哪（秒）和用的办法：sentences 按句子，quiet 按安静。full 是装满的时刻，绝不晚于它；
    在 early 到 full 之间找句子结尾，没有就从 wide 找起；都没有：其中最安静的关键帧；keys 是关键帧的时刻。"""
    def repeat(t: float) -> float:
        return t - max((k for k in keys if k <= t), default=t)
    cands = candidates(us, duration)
    for a in (early, wide):
        near = [c for c in cands if a <= c[0] <= full]
        if not near:
            continue
        near = [c for c in near if not continues(us, c[1])] or near
        at = _ask_pick(us, near, full, ask) if ask is not None and len(near) > 1 else None
        return near[at if at is not None else _guess(us, near, early, full, duration, repeat)][0], "sentences"
    spots = [k for k in keys if early <= k <= full]
    if not spots:
        return full, "quiet"
    levels = [_level(loud, k) for k in spots]
    floor = min(levels) * 1.1 + 1e-6
    return max(k for k, v in zip(spots, levels, strict=True) if v <= floor), "quiet"


def _level(loud: np.ndarray | None, t: float) -> float:
    if loud is None or not len(loud):
        return 0.0
    return float(loud[min(len(loud) - 1, max(0, int(t / HOP)))])


def loudness(samples: np.ndarray | None, rate: int = AUDIO_RATE) -> np.ndarray | None:
    """每 HOP 秒一个响度（均方根）。"""
    if samples is None or not len(samples):
        return None
    per = max(1, int(rate * HOP))
    n = len(samples) // per
    if not n:
        return None
    x = samples[:n * per].astype(np.float32).reshape(n, per)
    return np.sqrt((x * x).mean(axis=1))


# ---------- 子进程：识别、出片 ----------
def _say(**kw) -> None:
    sys.stdout.write(EVENT + json.dumps(kw, ensure_ascii=False) + "\n")
    sys.stdout.flush()


LISTEN_SHARE = 0.35  # 进度里「听说的话」占多少（剩下的是一段段出文件，按出了多少秒算）
LISTEN_COPY = 0.9    # 不重新编码时出文件很快，几乎都花在听上
REPORT_EVERY = 1.0   # 进度最多隔这么久报一次


class Meter:
    """切视频的进度：{pct, text, eta} 交给父进程（聊天里那条「✂️ 切成几段」的进度条）。"""

    def __init__(self, say: Callable[..., None] = _say):
        self.say, self.began, self.last = say, time.monotonic(), 0.0
        self.base = 0.0  # 剩余时间从这里算起（听话一下就过去时，按出文件的速度估，不被前面拉短）

    def mark(self, share: float) -> None:
        self.began, self.base = time.monotonic(), share

    def __call__(self, share: float, text: str, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self.last < REPORT_EVERY:
            return
        self.last = now
        pct = max(0, min(99, int(share * 100)))
        spent, done = now - self.began, share - self.base
        eta = spent / done * (1 - share) if done >= 0.05 else None
        self.say(progress={"pct": pct, "text": text, **({"eta": round(eta)} if eta is not None else {})})


def _sentences(video: Path, models: Path | None, mono: np.ndarray | None,
               meter: Meter | None = None, share: float = LISTEN_SHARE) -> list[dict]:
    """说的话：分析过的视频直接用 brief.json 里的；否则现在识别一遍（用不了就空）。"""
    brief = video.with_name("brief.json")
    try:
        got = json.loads(brief.read_text(encoding="utf-8")).get("audio") or []
        said = [{"start": float(s["start"]), "end": float(s["end"]), "text": str(s.get("text") or "")}
                for s in got if str(s.get("text") or "").strip()]
        if said:
            return said
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    if models is None or mono is None:
        return []
    try:
        from cyber_worker.infra.speech.sense_voice import SenseVoice
        stt = SenseVoice(models)
        from .video_brief import audio_of
        samples = audio_of(video, stt.sample_rate) if stt.sample_rate != AUDIO_RATE else mono
        if samples is None:
            return []
        segs = stt.transcribe(samples, (lambda p: meter(share * float(p), "正在听说的话")) if meter else None)
    except Exception as e:  # noqa: BLE001 —— 模型没下好、用不了：按安静的地方切
        _say(step=f"语音识别用不了：{e}")
        return []
    return [{"start": s.start, "end": s.end, "text": s.text} for s in segs if s.text]


def _ask_model() -> Callable[[str, str], dict | None] | None:
    from cyber_worker.engine.llm import ask_json
    from cyber_worker.engine.ports.llm import Message
    from cyber_worker.infra.llm.build import from_env
    llm = from_env()
    if llm is None:
        return None
    return lambda system, user: ask_json(llm, [Message("system", system), Message("user", user)], think=False, temperature=0)


def _stereo(video: Path, rate: int) -> np.ndarray | None:
    import av
    with av.open(str(video)) as c:
        if not c.streams.audio:
            return None
        rs = av.AudioResampler(format="s16", layout="stereo", rate=rate)
        parts = [r.to_ndarray().reshape(-1, 2) for f in c.decode(c.streams.audio[0]) for r in rs.resample(f)]
    return np.concatenate(parts) if parts else None


def render_piece(video: Path, a: float, b: float, out: Path, bitrate: int, sound: np.ndarray | None,
                 cover: Path | None = None, tick: Callable[[float], None] | None = None, scale: float = 1.0) -> None:
    """原片 a 到 b 秒出成一个文件（重新编码，画面宽高乘 scale）。cover 给了就把第一帧存成封面。tick(已出到第几秒)：报进度。"""
    import av
    import cv2

    from cyber_worker.automation.broadcast.encoder import AUDIO_RATE as OUT_RATE
    from cyber_worker.automation.broadcast.encoder import VideoSpec, VideoWriter
    with av.open(str(video)) as src:
        vs = src.streams.video[0]
        vs.thread_type = "AUTO"
        fps = max(1, round(float(vs.average_rate or 30)))
        per = OUT_RATE // fps
        src.seek(int(a / float(vs.time_base or 1e-6)), stream=vs, backward=True)
        spec = VideoSpec(max(2, int(vs.width * scale)), max(2, int(vs.height * scale)), fps=fps, bitrate=bitrate)
        w = VideoWriter(str(out), spec, audio=sound is not None)
        apos, first = None, True
        try:
            for f in src.decode(vs):
                if f.pts is None:
                    continue
                t = float(f.pts * (f.time_base or 0))
                if t < a:
                    continue
                if t >= b:
                    break
                rgb = f.to_ndarray(format="rgb24")
                w.write(rgb)
                if tick is not None:
                    tick(t)
                if first and cover is not None:
                    cv2.imwrite(str(cover), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
                first = False
                if sound is None:
                    continue
                if apos is None:
                    apos = round(t * OUT_RATE)
                c = sound[apos:apos + per]
                if len(c) < per:
                    c = np.pad(c, ((0, per - len(c)), (0, 0)))
                w.write_audio(np.ascontiguousarray(c, dtype=np.int16))
                apos += per
        finally:
            w.close()


class Index:
    """每个数据包什么时候、多大（只读包，不解码）：算任意一段切出来多大。时间从画面第一帧算起（秒）。"""

    def __init__(self, video: Path):
        import av
        times: list[float] = []
        sizes: list[int] = []
        keys: list[tuple[float, int]] = []
        with av.open(str(video)) as c:
            if not c.streams.video:
                raise ValueError("读不出画面")
            streams = [c.streams.video[0], *c.streams.audio[:1]]
            self.copyable = (streams[0].codec_context.name in COPY_VIDEO
                             and all(a.codec_context.name in COPY_AUDIO for a in streams[1:]))
            self.duration = float(c.duration or 0) / 1e6
            for p in c.demux(*streams):
                if p.pts is None or p.time_base is None:
                    continue
                t = float(p.pts * p.time_base)
                times.append(t)
                sizes.append(p.size + PACKET_COST)
                if p.stream.type == "video" and p.is_keyframe:
                    keys.append((t, p.pts))
        if self.duration <= 0:
            raise ValueError("读不出视频多长")
        self.zero = keys[0][0] if keys else 0.0
        self.copyable = self.copyable and bool(keys)
        self.keys = [(t - self.zero, pts) for t, pts in sorted(keys)]
        order = np.argsort(np.asarray(times), kind="stable")
        self.times = np.asarray(times)[order] - self.zero
        self.sums = np.concatenate([[0], np.cumsum(np.asarray(sizes, np.int64)[order])])

    def size(self, a: float, b: float) -> int:
        i, j = np.searchsorted(self.times, [a, b], side="left")
        return int(self.sums[j] - self.sums[i])

    def reach(self, a: float, size: float) -> float:
        """从 a 开始装 size 字节，能装到什么时候。"""
        i = int(np.searchsorted(self.times, a, side="left"))
        j = int(np.searchsorted(self.sums, self.sums[i] + size, side="right")) - 1
        return float(self.times[j]) if j < len(self.times) else self.duration

    def key_before(self, t: float) -> tuple[float, int]:
        return max((k for k in self.keys if k[0] <= t + 1e-6), default=self.keys[0])


def copy_piece(video: Path, start: tuple[float, int], end: float | None, zero: float, out: Path) -> None:
    """原片从关键帧 start（秒, pts）到 end 秒（None = 到结尾）原样搬进一个新文件，不重新编码。"""
    import av
    with av.open(str(video)) as src, av.open(str(out), "w", options={"movflags": "+faststart"}) as dst:
        video_in = src.streams.video[0]
        streams = [video_in, *src.streams.audio[:1]]
        to = {s.index: dst.add_stream_from_template(s) for s in streams}
        src.seek(start[1], stream=video_in, backward=True)
        begin = start[1] * (video_in.time_base or 0)
        over: set[int] = set()
        for p in src.demux(*streams):
            if p.pts is None or p.dts is None:
                continue
            t = p.pts * p.time_base
            if t < begin:
                continue
            # 按解码顺序过了 end 就停：画面的 dts 不晚于 pts，没到 end 的画面都已经搬完
            if end is not None and float(p.dts * p.time_base) - zero >= end:
                over.add(p.stream.index)
                if len(over) == len(streams):
                    break
                continue
            if end is not None and p.stream.type == "audio" and float(t) - zero >= end:
                continue
            shift = round(begin / p.time_base)
            p.pts, p.dts = p.pts - shift, p.dts - shift
            p.stream = to[p.stream.index]
            dst.mux(p)


def first_frame(video: Path, out: Path) -> None:
    """视频的第一帧存成封面；读不出就不存。"""
    import av
    import cv2
    with suppress(av.FFmpegError, cv2.error), av.open(str(video)) as c:
        for f in c.decode(c.streams.video[0]):
            cv2.imwrite(str(out), f.to_ndarray(format="bgr24"), [cv2.IMWRITE_JPEG_QUALITY, 85])
            break


Chooser = Callable[[float, float, float], tuple[float, str]]
Pieces = list[tuple[Path, float, float]]  # 每段的文件、从几秒、到几秒
Tell = Callable[[int, int, float], None]


def copy_split(video: Path, out: Path, limit: int, index: Index, choose: Chooser, tell: Tell) -> tuple[Pieces, set[str]]:
    """不重新编码，一段段装满。choose(early, wide, full) 定切点；tell(第几段, 共几段, 到几秒) 报进度。"""
    top = room(limit)
    pieces: Pieces = []
    how: set[str] = set()
    start = index.keys[0]
    while True:
        k = len(pieces) + 1
        path = out / f"{video.stem} 第{k}段.mp4"
        target = top * FILL
        for _ in range(TRIES):
            left = index.size(start[0], math.inf)
            tell(k, k - 1 + max(1, math.ceil(left / target)), start[0])
            end: float | None = None
            way = ""
            if left > target:
                full = index.reach(start[0], target)
                end, way = choose(index.reach(start[0], target * (1 - WINDOW)),
                                  index.reach(start[0], target * (1 - WIDE)), full)
                after = index.key_before(end)
                if end - after[0] > REPEAT_MAX:
                    end = after[0]
                if after[0] <= start[0]:
                    raise CannotCopy("关键帧隔得太远")
            copy_piece(video, start, end, index.zero, path)
            if path.stat().st_size <= top:
                break
            target *= SHRINK
        else:
            raise CannotCopy("切出来一直超过上限")
        pieces.append((path, start[0], index.duration if end is None else end))
        first_frame(path, path.with_suffix(".jpg"))
        if end is None:
            return pieces, how
        how.add(way)
        start = after


def encode_split(video: Path, out: Path, limit: int, index: Index, choose: Chooser, tell: Tell,
                 tick: Callable[[float], None]) -> tuple[Pieces, set[str]]:
    """重新编码成几段：每段的时长按平均算，码率按「这段时长能放多少」定。"""
    import av

    from cyber_worker.automation.broadcast.encoder import AUDIO_BITRATE
    from cyber_worker.automation.broadcast.encoder import AUDIO_RATE as OUT_RATE

    from .auto_edit.render import source_rate
    top = room(limit)
    with av.open(str(video)) as c:
        rate_cap = int(source_rate(c, c.streams.video[0]) or 0)
    sound = _stereo(video, OUT_RATE)
    per = index.duration / piece_count(video.stat().st_size, limit)
    pieces: Pieces = []
    how: set[str] = set()
    a = 0.0
    while a < index.duration:
        k = len(pieces) + 1
        b = index.duration
        if b - a > per + 1:
            b, way = choose(a + per * (1 - WINDOW), a + per * (1 - WIDE), a + per)
            how.add(way)
        tell(k, k - 1 + max(1, math.ceil((index.duration - a) / per)), a)
        path = out / f"{video.stem} 第{k}段.mp4"
        budget = int(top * ENCODE_FILL * 8 / max(b - a, 1.0)) - AUDIO_BITRATE
        rate, scale = max(MIN_VIDEO_RATE, min(rate_cap, budget)), 1.0
        for _ in range(TRIES):
            render_piece(video, a + index.zero, b + index.zero, path, rate, sound, path.with_suffix(".jpg"), tick, scale)
            size = path.stat().st_size
            if size <= top:
                break
            rate, scale = max(MIN_VIDEO_RATE, int(rate * ENCODE_FILL * top / size)), scale * SCALE_STEP
        else:
            raise ValueError("压不到上限以内")
        pieces.append((path, a, b))
        a = b
    return pieces, how


def split(video: Path, out: Path, limit: int, models: Path | None = None,
          ask: Callable[[str, str], dict | None] | None = None, meter: Meter | None = None) -> dict:
    import av

    from .video_brief import audio_of
    n = piece_count(video.stat().st_size, limit)
    if n > MAX_PIECES:
        raise ValueError(f"要切成 {n} 段，太多了")
    index = Index(video)
    share = LISTEN_COPY if index.copyable else LISTEN_SHARE
    _say(step="听说的话、找切点")
    if meter:
        meter(0.0, "正在听说的话", force=True)
    mono = audio_of(video, AUDIO_RATE)
    said = [s for s in _sentences(video, models, mono, meter, share) if str(s.get("text", "")).strip()]
    us, loud = units(said) if said else [], loudness(mono)
    keys = [t for t, _ in index.keys]
    if meter:
        meter.mark(share)
    out.mkdir(parents=True, exist_ok=True)
    doing = ""

    def choose(early: float, wide: float, full: float) -> tuple[float, str]:
        return choose_cut(us, index.duration, early, wide, full, keys, ask, loud)

    def tick(t: float) -> None:
        if meter:
            meter(share + (1 - share) * min(max(t, 0.0), index.duration) / index.duration, doing)

    def tell(k: int, total: int, at: float) -> None:
        nonlocal doing
        doing = f"正在出第 {k} 段，共 {total} 段"
        _say(step=f"出第 {k}/{total} 段")
        if meter:
            meter(share + (1 - share) * at / index.duration, doing, force=True)

    copied = index.copyable
    if copied:
        try:
            pieces, how = copy_split(video, out, limit, index, choose, tell)
        except (CannotCopy, av.FFmpegError, ValueError) as e:
            _say(step=f"不能直接切，重新编码：{e}")
            copied = False
            for p in out.iterdir():
                p.unlink()
    if not copied:
        pieces, how = encode_split(video, out, limit, index, choose, tell, tick)
    (out / "pieces.json").write_text(json.dumps({p.name: [round(a, 3), round(b, 3)] for p, a, b in pieces},
                                                ensure_ascii=False), encoding="utf-8")
    own, first = video.with_name("cover.jpg"), pieces[0][0].with_suffix(".jpg")
    if own.is_file():  # 整个文件夹的封面：原片有就用原片的，否则用第一段的
        shutil.copyfile(own, out / "cover.jpg")
    elif first.is_file():
        shutil.copyfile(first, out / "cover.jpg")
    return {"pieces": [str(p) for p, _, _ in pieces], "how": "sentences" if "sentences" in how else "quiet",
            "cuts": [b for _, _, b in pieces[:-1]], "copied": copied}


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    video, out, limit = Path(argv[0]), Path(argv[1]), int(argv[2])
    models = Path(argv[3]) if len(argv) > 3 else None
    try:
        _say(done=split(video, out, limit, models, _ask_model(), Meter()))
    except Exception as e:  # noqa: BLE001 —— 一句原因交给父进程，父进程就照原样说太大发不了
        _say(error=str(e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
