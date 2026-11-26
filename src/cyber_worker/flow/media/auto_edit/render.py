"""按剪辑计划出片（重新编码，用 broadcast.encoder.VideoWriter，硬件编码优先）。

- 原速的段原样写；快进的段每隔 倍速 帧取一帧，配静音，不加任何提示
- 声音按段取：每段开头按第一帧对一次位置，段内是原片里连续的一整段（按每帧时间戳各取各的，
  时间戳只精确到毫秒级时每帧会差几十个采样，声音发毛）；段和段之间不累积误差
- 换段的地方前一段尾巴淡出、后一段开头淡入，不出「咔」声
"""
from __future__ import annotations

import bisect
from collections.abc import Callable
from pathlib import Path

import numpy as np

from cyber_worker.flow.broadcast.encoder import AUDIO_RATE, VideoSpec, VideoWriter

from .plan import FADE, Plan

MIN_RATE, MAX_RATE = 400_000, 12_000_000  # 码率跟着原片走，但不低于 / 不高于这个（每秒多少比特）
RATE_MARGIN = 1.3  # 重新编码比原片多给一点码率，画质不掉


def _audio(video: Path) -> np.ndarray | None:
    import av
    with av.open(str(video)) as c:
        if not c.streams.audio:
            return None
        rs = av.AudioResampler(format="s16", layout="stereo", rate=AUDIO_RATE)
        parts = [r.to_ndarray().reshape(-1, 2) for f in c.decode(c.streams.audio[0]) for r in rs.resample(f)]
    return np.concatenate(parts) if parts else None


def source_rate(container, stream) -> int:
    """原片画面的码率；容器里没写就按文件大小 ÷ 时长估。"""
    rate = stream.bit_rate or 0
    if not rate and container.duration:
        rate = int(Path(container.name).stat().st_size * 8 / (container.duration / 1e6))
    return int(min(MAX_RATE, max(MIN_RATE, rate * RATE_MARGIN)))


def render(video: Path, plan: Plan, out: Path, progress: Callable[[float], None] | None = None,
           cover: Path | None = None) -> float:
    """出片到 out；cover 给了就把剪后第一帧存成封面。返回剪后的秒数。"""
    import av
    import cv2
    segs = plan.segments()
    starts = [a for a, _, _ in segs]

    def seg_of(t: float) -> int | None:
        i = bisect.bisect_right(starts, t) - 1
        return i if i >= 0 and t < segs[i][1] else None

    raw = _audio(video)
    with av.open(str(video)) as src:
        vs = src.streams.video[0]
        vs.thread_type = "AUTO"
        fps = max(1, round(float(vs.average_rate or 30)))
        per = AUDIO_RATE // fps            # 一帧画面对应多少个声音采样
        ramp = max(1, min(per, int(FADE * AUDIO_RATE)))
        up = np.linspace(0, 1, ramp)[:, None]
        total = plan.kept or 1.0
        w = VideoWriter(str(out), VideoSpec(vs.width, vs.height, fps=fps, bitrate=source_rate(src, vs)), audio=raw is not None)
        n, due, cur, pend, apos = 0, 0.0, None, None, 0  # pend：上一帧的声音，看到下一帧是不是换段了再写（换段要给它尾巴淡出）
        try:
            for f in src.decode(vs):
                if f.pts is None:
                    continue
                t = float(f.pts * f.time_base)
                i = seg_of(t)
                if i is None:
                    continue
                a, _, speed = segs[i]
                if speed > 1:  # 快进：按倍速隔帧取
                    if i != cur:
                        due = a
                    if t < due:
                        continue
                    due += speed / fps
                new_seg, cur = i != cur, i
                rgb = f.to_ndarray(format="rgb24")
                w.write(rgb)
                if n == 0 and cover is not None:
                    cv2.imwrite(str(cover), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
                n += 1
                if progress is not None and n % fps == 0:
                    progress(min(1.0, n / fps / total))
                if raw is None:
                    continue
                if new_seg:  # 每段开头按这一帧的时间对一次位置；段内一帧接一帧往后取
                    apos = round(t * AUDIO_RATE)
                if speed > 1:
                    c = np.zeros((per, 2), np.float32)
                else:
                    c = raw[apos:apos + per].astype(np.float32)
                    if len(c) < per:
                        c = np.pad(c, ((0, per - len(c)), (0, 0)))
                apos += per
                if new_seg:
                    c[:ramp] *= up                                  # 新的一段：开头淡入
                    if pend is not None:
                        pend[-ramp:] *= up[::-1]                    # 上一段：尾巴淡出
                if pend is not None:
                    w.write_audio(pend.astype(np.int16))
                pend = c
            if pend is not None:
                pend[-ramp:] *= up[::-1]
                w.write_audio(pend.astype(np.int16))
        finally:
            w.close()
    return n / fps
