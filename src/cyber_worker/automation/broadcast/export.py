"""导出分享用的片段：从录像里截取一段（整局 / 最后 N 秒 / 精彩时刻），按目标高度重新编码，声音截同一段。
水印已在录像里，不重复叠加。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .encoder import AUDIO_RATE, VideoSpec, VideoWriter

CLIP_SECONDS = 30
HIGHLIGHT_KINDS = ("best", "big", "streak")  # 计入精彩程度的标记（同录像进度条上的高光）


def window(clip: str, duration: float, marks: list[dict], length: float = CLIP_SECONDS) -> tuple[float, float]:
    """片段的起止秒数。highlight：长度 length 的窗口里得分类标记最多的一段（并列取最晚），
    结束点留 2 秒余量；没有标记时同 last。"""
    if clip == "all" or duration <= length:
        return 0.0, duration
    if clip == "highlight":
        times = sorted(m["t"] for m in marks if m.get("kind") in HIGHLIGHT_KINDS)
        if times:
            best = max(times, key=lambda end: (sum(end - length < t <= end for t in times), end))
            stop = min(duration, best + 2)
            return max(0.0, stop - length), stop
    return duration - length, duration


def export(src: Path, dst: Path, clip: str = "all", height: int | None = None) -> Path:
    import av
    meta_path = src.with_suffix(".json")
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    with av.open(str(src)) as c:
        v = c.streams.video[0]
        a = c.streams.audio[0] if c.streams.audio else None
        fps = round(float(v.average_rate or 30))
        duration = float(meta.get("seconds") or (v.frames / fps if v.frames else 0))
        start, stop = window(clip, duration, meta.get("marks", []))
        h = min(height or v.codec_context.height, v.codec_context.height)
        w = round(v.codec_context.width * h / v.codec_context.height)
        writer = VideoWriter(str(dst), VideoSpec(w, h, fps=fps, bitrate=8_000_000 if h >= 1000 else 4_000_000),
                             audio=a is not None)
        to_s16 = av.AudioResampler(format="s16", layout="stereo", rate=AUDIO_RATE) if a is not None else None
        n = 0                                       # 已解出的视频帧数：按帧号算时间（录像是恒定帧率）
        a_from, a_to = round(start * AUDIO_RATE), round(stop * AUDIO_RATE)
        a_at = 0                                    # 已解出的声音采样数
        try:
            for packet in c.demux(*([v, a] if a is not None else [v])):
                for frame in packet.decode():
                    if packet.stream.type == "video":
                        t, n = n / fps, n + 1
                        if start <= t < stop:
                            writer.write(np.asarray(frame.to_ndarray(format="rgb24")))
                        continue
                    for f in to_s16.resample(frame):     # 声音：截出同一段时间，从片段开头算起
                        pcm = f.to_ndarray().reshape(-1, 2)
                        lo, hi = max(a_from - a_at, 0), min(a_to - a_at, len(pcm))
                        if hi > lo:
                            writer.write_audio(pcm[lo:hi])
                        a_at += len(pcm)
        finally:
            writer.close()
    return dst


if __name__ == "__main__":       # 子进程入口：python -m cyber_worker.automation.broadcast.export 源 目标 片段 高度
    import sys
    export(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else None)
