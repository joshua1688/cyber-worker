"""图文向量的本机实现：OpenAI CLIP ViT-B/32（int8 压缩版：文字 65 MB + 图片 89 MB），onnxruntime 跑，不需要 PyTorch。

实测（海贼王一集 467 个镜头，Mac CPU）：每张图约 10 ms，一句话 1–3 ms。明显的外貌、物体、场景找得准，按图找同一个人最准；
动作、画面里的字、「没有什么」不可靠（交给大模型 / OCR）。只认英文，所以要找的东西由大模型顺手写成英文。
模型由 infra/models 统一下载（用到时先问用户），这里只认已经下好的。
"""
from __future__ import annotations

import functools
import io
import json
import re
import threading
from pathlib import Path

import numpy as np

from cyber_worker.engine.ports.embed import EmbedUnavailable

FILES = ("vocab.json", "merges.txt", "onnx/text_model_quantized.onnx", "onnx/vision_model_quantized.onnx")
SIZE = 224
MEAN = np.array([0.48145466, 0.4578275, 0.40821073])
STD = np.array([0.26862954, 0.26130258, 0.27577711])
BATCH = 16
START, END, MAX_TOKENS = 49406, 49407, 77
_WORD = re.compile(r"""<\|startoftext\|>|<\|endoftext\|>|'s|'t|'re|'ve|'m|'ll|'d|[a-z]+|[0-9]|[^\sa-z0-9]+""", re.I)


def fetch(model_dir: Path, on_progress=None) -> Path:
    """模型文件都在、完整：给文件夹；缺了不自己下（下载要先问用户，由 infra/models 统一下）。"""
    from cyber_worker.infra import models
    if not models.ready(Path(model_dir).parent, Path(model_dir).name):
        raise EmbedUnavailable("画面搜索模型还没下载")
    return Path(model_dir)


def _bytes_to_unicode() -> dict[int, str]:
    """CLIP / GPT-2 的字节 → 可见字符表（BPE 在这些字符上合并）。"""
    bs = [*range(ord("!"), ord("~") + 1), *range(ord("¡"), ord("¬") + 1), *range(ord("®"), ord("ÿ") + 1)]
    cs, n = bs[:], 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, map(chr, cs), strict=True))


class Clip:
    """CLIP 图文向量（ImageTextEmbedder）。线程安全；会话第一次用时才建。"""

    def __init__(self, model_dir: Path, threads: int = 4, on_progress=None):
        self.model_dir, self.threads, self.on_progress = Path(model_dir), threads, on_progress
        self._lock = threading.Lock()
        self._sessions = None

    def _load(self):
        with self._lock:
            if self._sessions is None:
                try:
                    import onnxruntime as ort
                except ImportError as e:
                    raise EmbedUnavailable("缺 onnxruntime：运行 uv sync") from e
                d = fetch(self.model_dir, self.on_progress)
                ort.disable_telemetry_events()  # 不往外传使用统计
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = self.threads
                opts.log_severity_level = 3
                make = functools.partial(ort.InferenceSession, sess_options=opts, providers=["CPUExecutionProvider"])
                self._vocab = json.loads((d / "vocab.json").read_text(encoding="utf-8"))
                merges = [tuple(x.split()) for x in (d / "merges.txt").read_text(encoding="utf-8").splitlines()[1:] if x.strip()]
                self._ranks = {m: i for i, m in enumerate(merges)}
                self._byte = _bytes_to_unicode()
                self._sessions = (make(str(d / FILES[2])), make(str(d / FILES[3])))
            return self._sessions

    @functools.lru_cache(maxsize=4096)  # noqa: B019 —— 一个程序里只有一两个 Clip，缓存跟着它活着没关系
    def _bpe(self, token: str) -> tuple[str, ...]:
        word = (*token[:-1], token[-1] + "</w>")
        while len(word) > 1:
            pairs = {(word[i], word[i + 1]) for i in range(len(word) - 1)}
            best = min(pairs, key=lambda p: self._ranks.get(p, 1 << 60))
            if best not in self._ranks:
                break
            out, i = [], 0
            while i < len(word):
                if i < len(word) - 1 and (word[i], word[i + 1]) == best:
                    out.append(word[i] + word[i + 1])
                    i += 2
                else:
                    out.append(word[i])
                    i += 1
            word = tuple(out)
        return word

    def tokens(self, words: str) -> list[int]:
        self._load()
        ids = [START]
        for t in _WORD.findall(" ".join(words.lower().split())):
            ids += [self._vocab[p] for p in self._bpe("".join(self._byte[b] for b in t.encode())) if p in self._vocab]
        return [*ids[:MAX_TOKENS - 1], END]

    def text(self, words: str) -> np.ndarray:
        session = self._load()[0]
        v = session.run(None, {"input_ids": np.array([self.tokens(words)], np.int64)})[0][0]
        return v / np.linalg.norm(v)

    def images(self, pictures: list[bytes]) -> np.ndarray:
        from PIL import Image
        session = self._load()[1]
        out = []
        for k in range(0, len(pictures), BATCH):
            batch = np.stack([_prep(Image.open(io.BytesIO(b))) for b in pictures[k:k + BATCH]])
            out.append(session.run(None, {"pixel_values": batch})[0])
        v = np.concatenate(out) if out else np.zeros((0, 512), np.float32)
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-8)


def _prep(img) -> np.ndarray:
    """短边缩到 224、居中裁成 224×224、按 CLIP 的均值方差归一。"""
    from PIL import Image
    img = img.convert("RGB")
    w, h = img.size
    s = SIZE / min(w, h)
    img = img.resize((max(SIZE, round(w * s)), max(SIZE, round(h * s))), Image.BICUBIC)
    w, h = img.size
    left, top = (w - SIZE) // 2, (h - SIZE) // 2
    arr = np.asarray(img.crop((left, top, left + SIZE, top + SIZE)), np.float32) / 255
    return ((arr - MEAN) / STD).transpose(2, 0, 1).astype(np.float32)
