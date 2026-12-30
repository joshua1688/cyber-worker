"""H.264 视频输出：编码器按平台回退，容器按目标选（本地文件 → fragmented MP4，RTMP / RTMPS → FLV）。
本地文件写的时候是 fragmented MP4（中途断了也能播），close 时再无损转封装成普通 MP4（moov 在前、时长写在文件头）：
分片文件头里时长是 0，聊天软件等按文件头读时长的地方显示不出来。

兼容性取向：H.264 High、yuv420p、恒定帧率、固定 GOP（默认 2 秒，直播平台要求）、无 B 帧（低延迟，各平台与播放器通用）。
每个输出各自持有编码器（录像 VBR 质量优先、推流 CBR），可独立开关。
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

import numpy as np

# 系统自带的编码器优先（macOS VideoToolbox、Windows Media Foundation），再是显卡的；libx264 只在装着官方 PyAV 时才有
# （GPL，精简打包不带它）
ENCODERS = ("h264_videotoolbox", "h264_mf", "h264_nvenc", "h264_qsv", "h264_amf", "libx264")
AUDIO_RATE = 48_000      # AAC-LC 48 kHz 立体声（平台与播放器通用）
AUDIO_BITRATE = 128_000
_PICKED: str | None = None


@dataclass(frozen=True)
class VideoSpec:
    width: int
    height: int
    fps: int = 30
    gop_seconds: float = 2.0
    bitrate: int = 6_000_000
    cbr: bool = False                # 推流用恒定码率；录像用可变码率

    def even(self) -> VideoSpec:
        """yuv420p 要求宽高为偶数。"""
        from dataclasses import replace
        return replace(self, width=self.width - self.width % 2, height=self.height - self.height % 2)


def _usable(name: str) -> bool:
    import av
    try:
        ctx = av.CodecContext.create(name, "w")
        ctx.width, ctx.height, ctx.pix_fmt = 64, 64, "yuv420p"
        ctx.time_base = Fraction(1, 30)
        ctx.open()
        return True
    except (av.FFmpegError, ValueError, OSError):
        return False


def pick_encoder(candidates=ENCODERS) -> str:
    """第一个能打开的 H.264 编码器（系统自带的优先，最后 libx264）。结果缓存。"""
    global _PICKED
    if _PICKED is None or _PICKED not in candidates:
        _PICKED = next((c for c in candidates if _usable(c)), "libx264")
    return _PICKED


def _options(encoder: str, spec: VideoSpec) -> dict:
    if encoder == "libx264":
        opts = {"preset": "veryfast", "tune": "zerolatency", "profile": "high"}
        if spec.cbr:
            opts.update({"nal-hrd": "cbr", "maxrate": str(spec.bitrate), "bufsize": str(spec.bitrate * 2)})
        return opts
    opts = {"profile": "high"}
    if encoder == "h264_videotoolbox":
        opts["realtime"] = "1"
        if spec.cbr:
            opts["constant_bit_rate"] = "1"
    if encoder == "h264_mf":   # Windows Media Foundation：推流要恒定码率；录像用默认（按码率的可变码率）
        opts = {"rate_control": "cbr", "scenario": "live_streaming"} if spec.cbr else {}
    return opts


class VideoWriter:
    """一个输出：url 为本地路径或 rtmp(s):// 地址。write(rgb) 按调用次数计帧（恒定帧率由调用方保证）。"""

    def __init__(self, url: str, spec: VideoSpec, encoder: str | None = None, timeout: float | None = None,
                 audio: bool = False):
        """timeout：网络输出的连接 / I/O 超时（秒），ingest 不可达时快速失败。
        audio：加一条 AAC 音轨，write_audio 送 PCM（s16 交错立体声，AUDIO_RATE）。"""
        import av
        self.spec = spec.even()
        self.url = url
        live = self.live = url.startswith(("rtmp://", "rtmps://"))
        self.container = av.open(url, "w", format="flv" if live else "mp4",
                                 options={} if live else {"movflags": "frag_keyframe+empty_moov+default_base_moof"},
                                 timeout=timeout)
        self.encoder = encoder or pick_encoder()
        s = self.container.add_stream(self.encoder, rate=self.spec.fps)
        s.width, s.height, s.pix_fmt = self.spec.width, self.spec.height, "yuv420p"
        s.bit_rate = self.spec.bitrate
        s.codec_context.gop_size = max(1, round(self.spec.fps * self.spec.gop_seconds))
        s.codec_context.max_b_frames = 0
        s.options = _options(self.encoder, self.spec)
        self.stream, self.frames, self.bytes = s, 0, 0
        self.audio, self.samples, self._resampler = None, 0, None
        if audio:
            a = self.container.add_stream("aac", rate=AUDIO_RATE)
            a.layout, a.bit_rate = "stereo", AUDIO_BITRATE
            self.audio = a
            self._resampler = av.AudioResampler(format="fltp", layout="stereo", rate=AUDIO_RATE,
                                                frame_size=a.codec_context.frame_size or 1024)
        if live:
            # 网络输出在写文件头时才真正连接；这里就连上，ingest 不可达 / 推流码被拒在构造时就报错，而不是写第一帧时
            self.container.start_encoding()

    def write(self, rgb: np.ndarray) -> None:
        import av
        frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb[..., :3]), format="rgb24")
        frame = frame.reformat(width=self.spec.width, height=self.spec.height, format="yuv420p")
        frame.pts, frame.time_base = self.frames, Fraction(1, self.spec.fps)
        self.frames += 1
        for p in self.stream.encode(frame):
            self.bytes += p.size
            self.container.mux(p)

    def write_audio(self, pcm: np.ndarray) -> None:
        """一段 PCM：int16，形状 (采样数, 2)。按已写的采样数排时间戳（恒定采样率，由调用方补齐静音）。"""
        import av
        if self.audio is None or not len(pcm):
            return
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(pcm, np.int16).reshape(1, -1), format="s16", layout="stereo")
        frame.sample_rate, frame.pts, frame.time_base = AUDIO_RATE, self.samples, Fraction(1, AUDIO_RATE)
        self.samples += len(pcm)
        self._mux_audio(self._resampler.resample(frame))

    def _mux_audio(self, frames) -> None:
        for f in frames:
            for p in self.audio.encode(f):
                self.bytes += p.size
                self.container.mux(p)

    def close(self, keep: bool = True) -> None:
        """keep=False：这个文件马上要删（录像作废），不再转封装。"""
        try:
            for p in self.stream.encode(None):
                self.container.mux(p)
            if self.audio is not None:
                self._mux_audio(self._resampler.resample(None))
                for p in self.audio.encode(None):
                    self.container.mux(p)
        finally:
            self.container.close()
        if keep and not self.live:
            progressive(self.url)


def progressive(path: str) -> bool:
    """fragmented MP4 → 普通 MP4（stream copy，不重新编码；+faststart：moov 挪到最前，时长、索引都在文件头）。
    原地替换；转不成就留着原来的分片文件（照样能播），回 False。"""
    import os
    from pathlib import Path

    import av
    src_path = Path(path)
    tmp = src_path.with_name(src_path.name + ".remux")  # 不以 .mp4 结尾：列视频的地方不会把它当一个视频
    try:
        with av.open(str(src_path)) as src, av.open(str(tmp), "w", format="mp4",
                                                     options={"movflags": "+faststart"}) as dst:
            pairs = {}
            for s in src.streams:
                if s.type in ("video", "audio"):
                    pairs[s.index] = dst.add_stream_from_template(s)
            for packet in src.demux(*[src.streams[i] for i in pairs]):
                if packet.dts is None:
                    continue
                packet.stream = pairs[packet.stream.index]
                dst.mux(packet)
        os.replace(tmp, src_path)
        return True
    except Exception:  # noqa: BLE001 —— 转不成不影响原文件
        tmp.unlink(missing_ok=True)
        return False
