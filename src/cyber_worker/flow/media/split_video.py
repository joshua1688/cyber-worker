"""大视频切成几段发到聊天平台（每段在平台的大小上限内），切在一句话说完、意思完整的地方。

先定段数（文件大小 ÷ 每段能放多少），再按顺序一个个定切点：剩下的平均分，算出这一刀的平均位置，
在它前后一段范围里找「整句说完、后面停了一下」的地方（自动剪辑认整句的办法 condense.units），
把候选连同前后的话交给模型挑意思最完整的那个（同样完整时挑离平均位置近的）；没接模型按停顿和句末标点挑。
没人说话（或识别用不了）就切在附近最安静的地方。意思完整排第一，各段一样长排第二。
切点要落在句子之间，所以重新编码（硬件编码优先），码率按「这段时长能放多少」算，保证每段都在上限内。

子进程入口：python -m cyber_worker.flow.media.split_video 视频 输出目录 上限字节数 [语音模型目录]
一行一个 `@cw {json}`：step（在做什么）、done（{pieces: [路径…], how: sentences | quiet | even}）、error。
模型按环境变量 CW_LLM_*（父进程按 设置 › 模型服务 给）；输出目录里另放 cover.jpg（各段共用的封面）。
"""
from __future__ import annotations

import json
import math
import shutil
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from .auto_edit.condense import units

EVENT = "@cw "
SHARE = 0.9          # 每段按上限的这么多算（容器、码率波动留余量）
WINDOW = 0.25        # 切点在平均位置前后多大范围里找（占平均每段长度）
WIDE = 0.4           # 范围里一个句子结尾都没有：放宽到这么多
MAX_PIECES = 20      # 最多切几段；再多就不切（发出去也没人看得完）
MIN_PAUSE = 0.15     # 两句之间至少停这么久才能切（太短会切掉下一句的字头）
PAUSE_KEEP = 0.4     # 切在停顿里离上一句结尾最多这么远（停顿再长也不往后挪，后一段开头少等）
CONTEXT = 2          # 每个候选前后各给模型看几句
TEXT_MAX = 60        # 每句最多给模型看几个字
HOP = 0.1            # 找安静的地方：每这么多秒算一次响度
AUDIO_RATE = 16_000  # 找安静的地方用的采样率
RETRY_RATE = 0.8     # 出片后还是超了：码率乘这么多再出一次
EVEN_WEIGHT = 1.5    # 没接模型时：离平均位置远多少扣多少分（各段一样长）
# 下一句用这些开头：还在接着上一句的意思说（承接、转折、因果），有别的候选时不切在它前面
CONTINUES = ("而", "所以", "但", "因为", "因此", "然后", "并且", "而且", "不过", "可是", "于是", "那么", "或者", "以及")

ASK = """你在帮人把一个长视频切成几段发到聊天软件。下面是这一刀附近可以切的几个地方，每个都在一句话说完之后。
挑一个意思最完整的结尾：前面一件事、一个意思刚好说完，后面开始说新的；不要切在话说到一半、
前后紧接着在说同一件事的地方。几个都一样完整时，挑离平均位置近的（各段长度尽量一样）。
只回 JSON：{"pick": 编号, "why": "不超过 10 个字的理由"}"""


def piece_count(size: int, limit: int) -> int:
    """要切几段：每段按上限的 SHARE 算。"""
    return max(1, math.ceil(size / max(1, limit * SHARE)))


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


def _guess(us: Sequence[dict], cands: list[tuple[float, int]], ideal: float, half: float, duration: float) -> int:
    """没接模型时挑：句末标点、停得久的优先，再看离平均位置多近。"""
    def score(c: tuple[float, int]) -> float:
        t, i = c
        final = 1.0 if str(us[i]["text"]).rstrip()[-1:] in "。！？!?…." else 0.0
        return final + min(_gap_after(us, i, duration), 1.5) - EVEN_WEIGHT * abs(t - ideal) / max(half, 1e-6)
    return max(range(len(cands)), key=lambda k: score(cands[k]))


def continues(us: Sequence[dict], i: int) -> bool:
    """切点后面那句是接着前面说的（以「而 / 所以 / 但是……」开头）。"""
    nxt = str(us[i + 1]["text"]).lstrip(" ，,。") if i + 1 < len(us) else ""
    return nxt.startswith(CONTINUES)


def _ask_pick(us: Sequence[dict], cands: list[tuple[float, int]], ideal: float,
              ask: Callable[[str, str], dict | None]) -> int | None:
    lines = [f"平均位置在 {_clock(ideal)}。"]
    for k, (t, i) in enumerate(cands):
        before = "".join(str(u["text"]) for u in us[max(0, i - CONTEXT + 1):i + 1])[-TEXT_MAX:]
        after = "".join(str(u["text"]) for u in us[i + 1:i + 1 + CONTEXT])[:TEXT_MAX]
        off = t - ideal
        lines.append(f"{k}. 切在 {_clock(t)}（{'晚' if off >= 0 else '早'} {abs(off):.0f} 秒）\n"
                     f"   前面：「{before}」\n   后面：「{after or '（后面没人说话）'}」")
    got = ask(ASK, "\n".join(lines))
    try:
        pick = int((got or {}).get("pick"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return pick if 0 <= pick < len(cands) else None


def quietest(loud: np.ndarray | None, a: float, b: float, ideal: float) -> float:
    """a 到 b 之间最安静的地方（一样安静挑离平均位置近的）；没有声音就是平均位置。"""
    if loud is None or not len(loud):
        return ideal
    lo, hi = max(0, int(a / HOP)), min(len(loud), int(b / HOP) + 1)
    if hi <= lo:
        return ideal
    seg = loud[lo:hi]
    floor = float(seg.min())
    near = [k for k in range(len(seg)) if seg[k] <= floor * 1.1 + 1e-6]
    best = min(near, key=lambda k: abs((lo + k) * HOP - ideal))
    return round((lo + best) * HOP, 3)


def choose_cuts(sentences: Sequence[dict], duration: float, n: int,
                ask: Callable[[str, str], dict | None] | None = None,
                loud: np.ndarray | None = None) -> tuple[list[float], str]:
    """n 段的 n-1 个切点（秒）和用的办法（sentences：按句子；quiet：按安静；even：平均切）。"""
    if n <= 1:
        return [], "even"
    us = units([s for s in sentences if str(s.get("text", "")).strip()]) if sentences else []
    cands = candidates(us, duration)
    step = duration / n
    cuts: list[float] = []
    how = set()
    prev = 0.0
    for k in range(1, n):
        ideal = prev + (duration - prev) / (n - k + 1)  # 剩下的平均分：前面偏了后面补回来
        pick = None
        for share in (WINDOW, WIDE):
            half = step * share
            near = [c for c in cands if abs(c[0] - ideal) <= half and c[0] > prev + step * 0.3]
            if not near:
                continue
            near = [c for c in near if not continues(us, c[1])] or near
            at = _ask_pick(us, near, ideal, ask) if ask is not None and len(near) > 1 else None
            pick = near[at if at is not None else _guess(us, near, ideal, half, duration)][0]
            how.add("sentences")
            break
        if pick is None:
            half = step * WINDOW
            pick = quietest(loud, ideal - half, ideal + half, ideal)
            how.add("quiet" if loud is not None and len(loud) else "even")
        cuts.append(pick)
        prev = pick
    return cuts, "sentences" if "sentences" in how else ("quiet" if "quiet" in how else "even")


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
               meter: Meter | None = None) -> list[dict]:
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
        segs = stt.transcribe(samples, (lambda p: meter(LISTEN_SHARE * float(p), "正在听说的话")) if meter else None)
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
                 cover: Path | None = None, tick: Callable[[float], None] | None = None) -> None:
    """原片 a 到 b 秒出成一个文件（重新编码）。cover 给了就把第一帧存成封面。tick(已出到第几秒)：报进度。"""
    import av
    import cv2

    from cyber_worker.flow.broadcast.encoder import AUDIO_RATE as OUT_RATE
    from cyber_worker.flow.broadcast.encoder import VideoSpec, VideoWriter
    with av.open(str(video)) as src:
        vs = src.streams.video[0]
        vs.thread_type = "AUTO"
        fps = max(1, round(float(vs.average_rate or 30)))
        per = OUT_RATE // fps
        src.seek(int(a / float(vs.time_base or 1e-6)), stream=vs, backward=True)
        w = VideoWriter(str(out), VideoSpec(vs.width, vs.height, fps=fps, bitrate=bitrate), audio=sound is not None)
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


def split(video: Path, out: Path, limit: int, models: Path | None = None,
          ask: Callable[[str, str], dict | None] | None = None, meter: Meter | None = None) -> dict:
    import av

    from cyber_worker.flow.broadcast.encoder import AUDIO_BITRATE
    from cyber_worker.flow.broadcast.encoder import AUDIO_RATE as OUT_RATE

    from .auto_edit.render import source_rate
    size = video.stat().st_size
    n = piece_count(size, limit)
    if n > MAX_PIECES:
        raise ValueError(f"要切成 {n} 段，太多了")
    with av.open(str(video)) as c:
        duration = float(c.duration or 0) / 1e6
        rate_cap = int(source_rate(c, c.streams.video[0]) or 0)
    if duration <= 0:
        raise ValueError("读不出视频多长")
    _say(step="听说的话、找切点")
    from .video_brief import audio_of
    mono = audio_of(video, AUDIO_RATE)
    if meter:
        meter(0.0, "正在听说的话", force=True)
    cuts, how = choose_cuts(_sentences(video, models, mono, meter), duration, n, ask, loudness(mono))
    sound = _stereo(video, OUT_RATE)
    if meter:
        meter.mark(LISTEN_SHARE)
    out.mkdir(parents=True, exist_ok=True)
    edges = [0.0, *cuts, duration]
    stem = video.stem
    pieces = []
    for k in range(n):
        a, b = edges[k], edges[k + 1]
        _say(step=f"出第 {k + 1}/{n} 段")
        doing = f"正在出第 {k + 1} 段，共 {n} 段"

        def tick(t: float, doing: str = doing) -> None:
            if meter:
                meter(LISTEN_SHARE + (1 - LISTEN_SHARE) * min(t, duration) / duration, doing)
        if meter:
            meter(LISTEN_SHARE + (1 - LISTEN_SHARE) * a / duration, doing, force=True)
        budget = int(limit * SHARE * 8 / max(b - a, 1.0)) - AUDIO_BITRATE  # 这段时长能放下的画面码率
        rate = max(200_000, min(rate_cap, budget))
        path = out / f"{stem} 第{k + 1}段.mp4"
        render_piece(video, a, b, path, rate, sound, path.with_suffix(".jpg"), tick)  # 每段一张自己的封面
        if path.stat().st_size > limit:  # 码率没压住：再低一点出一次
            render_piece(video, a, b, path, int(rate * RETRY_RATE * limit / path.stat().st_size), sound)
        pieces.append(str(path))
    own = video.with_name("cover.jpg")
    first = Path(pieces[0]).with_suffix(".jpg")
    if own.is_file():  # 整个文件夹的封面：原片有就用原片的，否则用第一段的
        shutil.copyfile(own, out / "cover.jpg")
    elif first.is_file():
        shutil.copyfile(first, out / "cover.jpg")
    return {"pieces": pieces, "how": how, "cuts": cuts}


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
