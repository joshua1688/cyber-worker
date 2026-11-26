"""语音识别的本机实现：Silero VAD 先切出有人说话的段（每段自带起止时间），SenseVoice-Small（int8）逐段识别，
带标点（逆文本正则化 ITN 打开），自动认中 / 英 / 粤 / 日 / 韩。用 sherpa-onnx（底层 onnxruntime），不需要 PyTorch。
只留人说的话（台词）和语种；SenseVoice 另给的情绪、声音类别（背景音乐、笑声……）不标。
说话人分离（speaker diarization）：下了声纹模型（3D-Speaker CAM++）就给每句算声纹、聚类，标「第几个声音」，换人就切开。

模型由 infra/models 统一下载（用到时先问用户），这里只认已经下好的。
"""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import numpy as np

from cyber_worker.engine.ports.speech import Segment, SpeechUnavailable
from cyber_worker.infra.speech.pitch import pitch_of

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
LANGS = {"zh": "中文", "en": "英文", "yue": "粤语", "ja": "日语", "ko": "韩语"}
JUNK = {"the", "a", "i", "ah", "oh"}  # 纯音乐上模型会乱认出的字：不算说话
VOICE_MIN = 2.0        # 算声纹至少用这么长的声音（短句往两边扩）：太短的声纹不稳
VOICE_THRESHOLD = 1.0  # 聚类阈值：越大分出的人越少（实测短剧、两女聊天在 1.0 分得对）
VOICE_SHORT = 1.0      # 短于这个、夹在同一个人中间的句子，算那个人的（短句声纹最容易归错）
VOICE_SURE_GAP = 0.05  # 拿得准：和自己那一类的相似度比和最像的别人高出这么多（实测两女聊天约四分之一句拿不准）


def tag(raw: str, table: dict) -> str:
    """模型给的 <|zh|> 这类标签 → 中文；表里没有给空。"""
    return table.get(str(raw or "").strip("<|>"), "")


def junk(text: str) -> bool:
    words = re.sub(r"[\W_]+", "", text or "").casefold()
    return not words or words in JUNK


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
        self._voices = None
        voices = Path(model_dir).parent / "speakers"
        from cyber_worker.infra import models
        if models.ready(voices.parent, voices.name):  # 声纹模型下了才分说话人；没下照样转文字
            self._voices = sherpa_onnx.SpeakerEmbeddingExtractor(
                sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(voices / "campplus.onnx"), num_threads=threads))

    def _decode(self, piece: np.ndarray):
        stream = self.recognizer.create_stream()
        stream.accept_waveform(RATE, piece)
        self.recognizer.decode_stream(stream)
        return stream.result

    def transcribe(self, samples: np.ndarray, progress=None, words: list | None = None) -> list[Segment]:
        """按时间排好的一句句话（带说话人、声音类别、情绪、语种），中间夹着没人说话的那些声音（text 空）。
        words：给一个列表就顺带放进每个字（token）的开始时间 (秒, 字)，每段识别的末尾加一个 (段尾, "|")（自动剪辑按字剪用）。"""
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
                result = self._decode(piece)
                out.extend(x for x in sentences(result, begin / RATE, len(piece) / RATE) if not junk(x.text))
                if words is not None:
                    words.extend(token_times(result, begin / RATE, len(piece) / RATE))

        every = window * 400  # 大约 12 秒的声音报一次进度
        for i in range(0, len(samples), window):
            vad.accept_waveform(samples[i:i + window])
            drain()
            if progress is not None and i % every == 0:
                progress(i / len(samples))
        vad.flush()
        drain()
        if self._voices is not None and out:
            out = self._who(samples, out)
        return sorted(out, key=lambda x: x.start)

    def _who(self, samples: np.ndarray, said: list[Segment]) -> list[Segment]:
        """说话人分离：每句算声纹（短句往两边扩到 VOICE_MIN），聚类，夹在同一个人中间的短句归那个人，
        按第一次出现编成 1、2、3……；全片只有一个声音就不标。"""
        rows = []
        for x in said:
            a, b = x.start, x.end
            if b - a < VOICE_MIN:
                mid = (a + b) / 2
                a, b = max(0.0, mid - VOICE_MIN / 2), mid + VOICE_MIN / 2
            st = self._voices.create_stream()
            st.accept_waveform(RATE, samples[int(a * RATE):int(b * RATE)])
            st.input_finished()
            v = np.asarray(self._voices.compute(st), np.float32)
            rows.append(v / (np.linalg.norm(v) or 1.0))
        cfg = self._sherpa.FastClusteringConfig(threshold=VOICE_THRESHOLD)
        labels = list(self._sherpa.FastClustering(cfg)(np.stack(rows))) if len(rows) > 1 else [0]
        for i in range(1, len(labels) - 1):
            if labels[i - 1] == labels[i + 1] != labels[i] and said[i].end - said[i].start < VOICE_SHORT:
                labels[i] = labels[i - 1]
        order = {k: n for n, k in enumerate(dict.fromkeys(labels), 1)}
        if len(order) < 2:
            return said
        sure = confident(np.stack(rows), labels)
        # 顺带量每句的音高：每个声音的音高告诉模型多半是男声还是女声（起「女水电工」这种代称）
        tone = [pitch_of(samples[int(x.start * RATE):int(x.end * RATE)], RATE) for x in said]
        return [replace(x, speaker=order[k], sure=ok, pitch=p) for x, k, ok, p in zip(said, labels, sure, tone, strict=True)]


def confident(vectors: np.ndarray, labels: list) -> list[bool]:
    """每句归到这个人拿不拿得准：和自己那一类的平均声纹比和最像的别的那一类明显更像（短句已经扩到 VOICE_MIN 算过）。"""
    centres = {k: vectors[[i for i, x in enumerate(labels) if x == k]].mean(0) for k in set(labels)}
    for k, c in centres.items():
        centres[k] = c / (np.linalg.norm(c) or 1.0)
    out = []
    for v, k in zip(vectors, labels, strict=True):
        own = float(v @ centres[k])
        other = max((float(v @ c) for j, c in centres.items() if j != k), default=-1.0)
        out.append(own - other >= VOICE_SURE_GAP)
    return out


def tidy(words: str) -> str:
    """去掉中日文字之间多出来的空格；英文单词之间的空格不动。"""
    return _CJK_GAP.sub("", words).strip()


def token_times(result, offset: float, length: float) -> list[tuple[float, str]]:
    """一段识别结果里每个字（token）的开始时间（秒，整条音频里的），段尾补一个 (段尾, "|")；没有逐字时间给空。"""
    tokens, stamps = list(getattr(result, "tokens", []) or []), list(getattr(result, "timestamps", []) or [])
    if not tokens or len(tokens) != len(stamps):
        return []
    return [(round(offset + t, 3), tok) for tok, t in zip(tokens, stamps, strict=True)] + [(round(offset + length, 3), "|")]


def sentences(result, offset: float, length: float) -> list[Segment]:
    """一段的识别结果按标点切成一句句：每句从它第一个字的时间开始，到下一句开始（最后一句到这段结尾）。
    没有逐字时间时整段算一句。"""
    tokens, stamps = list(getattr(result, "tokens", []) or []), list(getattr(result, "timestamps", []) or [])
    text = (result.text or "").strip()
    if not text:
        return []
    marks = {"lang": tag(getattr(result, "lang", ""), LANGS)}
    if len(tokens) != len(stamps) or not tokens:
        return [Segment(round(offset, 2), round(offset + length, 2), tidy(text), **marks)]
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
        out.append(Segment(round(offset + t, 2), round(offset + end, 2), tidy(words), **marks))
    return out
