"""语音识别的本机实现：Silero VAD 先切出有人说话的段（每段自带起止时间），SenseVoice-Small（int8）逐段识别，
带标点（逆文本正则化 ITN 打开），自动认中 / 英 / 粤 / 日 / 韩。用 sherpa-onnx（底层 onnxruntime），不需要 PyTorch。

模型（约 240 MB）由 infra/models 统一下载（用到时先问用户），这里只认已经下好的。
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from cyber_worker.engine.ports.speech import Segment, SpeechUnavailable

RATE = 16_000
SENSE_VOICE = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
MIN_SILENCE = 0.4      # 停顿这么久算一句结束（秒）
MIN_SPEECH = 0.25      # 短于这个的声音不算说话
MAX_SPEECH = 20.0      # 一段最长（太长的切开识别）
LEAD = 0.3             # 每段往前多带这么久：VAD 的起点切得紧，第一个字会被吃掉
# 中日文字（汉字、假名、全角标点）之间的空格：模型按词吐出日文时会带空格（「かぶ って た」），这两种文字本来不空格
_CJK = r"\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef"
_CJK_GAP = re.compile(rf"(?<=[{_CJK}])\s+(?=[{_CJK}])")
BREAKS = set("，。！？；、,.!?;…")   # 在这些标点后面断句：每句按自己第一个字的时间放进对应的分镜
TIMEOUT = 60


def fetch(model_dir: Path, on_progress=None) -> Path:
    """模型文件都在、完整：给文件夹；缺了不自己下（下载要先问用户，由 infra/models 统一下），说清楚。"""
    from cyber_worker.infra import models
    if not models.ready(Path(model_dir).parent, Path(model_dir).name):
        raise SpeechUnavailable("语音识别模型还没下载")
    return Path(model_dir)


class SenseVoice:
    sample_rate = RATE

    def __init__(self, model_dir: Path, threads: int = 4, on_progress=None):
        try:
            import sherpa_onnx
        except ImportError as e:
            raise SpeechUnavailable("没装语音识别（sherpa-onnx）：在项目目录运行 uv sync") from e
        d = fetch(Path(model_dir), on_progress)
        self._sherpa = sherpa_onnx
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(d / "model.int8.onnx"), tokens=str(d / "tokens.txt"), num_threads=threads,
            use_itn=True, language="auto")
        vad = sherpa_onnx.VadModelConfig()
        vad.silero_vad.model = str(d / "silero_vad.onnx")
        vad.silero_vad.min_silence_duration = MIN_SILENCE
        vad.silero_vad.min_speech_duration = MIN_SPEECH
        vad.silero_vad.max_speech_duration = MAX_SPEECH
        vad.sample_rate = RATE
        self._vad_config = vad

    def transcribe(self, samples: np.ndarray, progress=None) -> list[Segment]:
        samples = np.ascontiguousarray(samples, np.float32)
        vad = self._sherpa.VoiceActivityDetector(self._vad_config, buffer_size_in_seconds=MAX_SPEECH * 3)
        window = self._vad_config.silero_vad.window_size
        out: list[Segment] = []

        def drain():
            while not vad.empty():
                seg = vad.front
                begin = max(0, seg.start - int(LEAD * RATE))
                piece = samples[begin:seg.start + len(seg.samples)]
                vad.pop()
                stream = self.recognizer.create_stream()
                stream.accept_waveform(RATE, piece)
                self.recognizer.decode_stream(stream)
                out.extend(sentences(stream.result, begin / RATE, len(piece) / RATE))

        every = window * 400  # 大约 12 秒的声音报一次进度
        for i in range(0, len(samples), window):
            vad.accept_waveform(samples[i:i + window])
            drain()
            if progress is not None and i % every == 0:
                progress(i / len(samples))
        vad.flush()
        drain()
        return out


def tidy(words: str) -> str:
    """去掉中日文字之间多出来的空格；英文单词之间的空格不动。"""
    return _CJK_GAP.sub("", words).strip()


def sentences(result, offset: float, length: float) -> list[Segment]:
    """一段的识别结果按标点切成一句句：每句从它第一个字的时间开始，到下一句开始（最后一句到这段结尾）。
    没有逐字时间时整段算一句。"""
    tokens, stamps = list(getattr(result, "tokens", []) or []), list(getattr(result, "timestamps", []) or [])
    text = (result.text or "").strip()
    if not text:
        return []
    if len(tokens) != len(stamps) or not tokens:
        return [Segment(round(offset, 2), round(offset + length, 2), tidy(text))]
    parts, cur, at = [], "", None
    for tok, ts in zip(tokens, stamps, strict=True):
        if at is None and tok.strip() and tok not in BREAKS:
            at = ts
        cur += tok
        if tok in BREAKS and cur.strip(" ，,、") and at is not None:
            parts.append((at, cur.strip()))
            cur, at = "", None
    if cur.strip() and at is not None:
        parts.append((at, cur.strip()))
    out = []
    for i, (t, words) in enumerate(parts):
        end = parts[i + 1][0] if i + 1 < len(parts) else length
        out.append(Segment(round(offset + t, 2), round(offset + end, 2), tidy(words)))
    return out
