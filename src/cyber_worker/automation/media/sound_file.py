"""把视频、录音里的声音存成单独的文件（mp3 / m4a / wav）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

CODECS = {".mp3": "libmp3lame", ".m4a": "aac", ".wav": "pcm_s16le"}
AUDIO = (".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".aif", ".amr", ".caf")
VIDEO = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".flv", ".wmv", ".mpg", ".mpeg", ".3gp", ".ts")
BIT_RATE = 192_000


def save(source: Path, target: Path) -> Path:
    """声音照原来的采样率、声道转存。没有声音、这个版本不会做这种格式的抛 ValueError。"""
    import av
    kind = target.suffix.lower()
    if CODECS[kind] not in av.codecs_available:
        raise ValueError(f"这里做不了 {kind}，存成 .m4a 一样到处能放")
    try:
        with av.open(str(source)) as src:
            if not src.streams.audio:
                raise ValueError(f"「{source.name}」里没有声音")
            track = src.streams.audio[0]
            with av.open(str(target), "w") as out:
                rate = min(track.rate, 48_000)
                made: Any = out.add_stream(CODECS[kind], rate=rate)
                if kind != ".wav":
                    made.bit_rate = BIT_RATE
                layout = "mono" if track.channels == 1 else "stereo"
                made.layout = layout
                shape = av.AudioResampler(format=made.format, layout=layout, rate=rate, frame_size=made.frame_size or None)
                for frame in src.decode(track):
                    for f in shape.resample(frame):
                        f.pts = None
                        out.mux(made.encode(f))
                for f in shape.resample(None):
                    f.pts = None
                    out.mux(made.encode(f))
                out.mux(made.encode(None))
    except av.FFmpegError as e:
        target.unlink(missing_ok=True)
        raise ValueError(f"「{source.name}」打不开，文件可能坏了") from e
    return target
