"""中文句子向量的本机实现：BAAI bge-small-zh-v1.5（int8 压缩版 24 MB），onnxruntime 跑，不需要 PyTorch。

分词是标准的 BERT 做法（BertNormalizer + BertPreTokenizer + WordPiece），照 tokenizer.json 里的词表自己切，
不另装分词库。模型由 infra/models 统一下载（用到时先问用户），这里只认已经下好的。
"""
from __future__ import annotations

import json
import threading
import unicodedata
from pathlib import Path

import numpy as np

from cyber_worker.engine.ports.embed import EmbedUnavailable

FILES = ("tokenizer.json", "onnx/model_quantized.onnx")
QUERY = "为这个句子生成表示以用于检索相关文章："  # bge 中文版检索时问句前加的说明
MAX_TOKENS = 256
BATCH = 32


def is_cjk(cp: int) -> bool:
    return (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or 0x20000 <= cp <= 0x2A6DF or 0x2A700 <= cp <= 0x2B73F
            or 0x2B740 <= cp <= 0x2B81F or 0x2B820 <= cp <= 0x2CEAF or 0xF900 <= cp <= 0xFAFF or 0x2F800 <= cp <= 0x2FA1F)


def is_punct(ch: str) -> bool:
    cp = ord(ch)
    if 33 <= cp <= 47 or 58 <= cp <= 64 or 91 <= cp <= 96 or 123 <= cp <= 126:
        return True
    return unicodedata.category(ch).startswith("P")


class WordPiece:
    """BERT 分词：清掉控制字、汉字两边加空格、按空白和标点切开，再按词表从左往右取最长的片段。"""

    def __init__(self, spec: dict) -> None:
        model = spec["model"]
        self.vocab: dict[str, int] = model["vocab"]
        self.unk = self.vocab[model.get("unk_token", "[UNK]")]
        self.prefix = model.get("continuing_subword_prefix", "##")
        self.max_chars = model.get("max_input_chars_per_word", 100)
        self.lower = bool((spec.get("normalizer") or {}).get("lowercase"))
        self.cls, self.sep = self.vocab["[CLS]"], self.vocab["[SEP]"]

    def _words(self, text: str) -> list[str]:
        out, word = [], ""
        for ch in text:
            cp = ord(ch)
            if cp == 0 or cp == 0xFFFD or (unicodedata.category(ch).startswith("C") and ch not in "\t\n\r"):
                continue
            if ch.isspace():
                if word:
                    out.append(word)
                word = ""
            elif is_cjk(cp) or is_punct(ch):
                if word:
                    out.append(word)
                out.append(ch)
                word = ""
            else:
                word += ch
        if word:
            out.append(word)
        return [w.lower() for w in out] if self.lower else out

    def _pieces(self, word: str) -> list[int]:
        if len(word) > self.max_chars:
            return [self.unk]
        ids, start = [], 0
        while start < len(word):
            end = len(word)
            while end > start:
                sub = word[start:end] if start == 0 else self.prefix + word[start:end]
                if sub in self.vocab:
                    ids.append(self.vocab[sub])
                    break
                end -= 1
            if end == start:
                return [self.unk]
            start = end
        return ids

    def encode(self, text: str, limit: int = MAX_TOKENS) -> list[int]:
        ids = [i for w in self._words(text) for i in self._pieces(w)][:limit - 2]
        return [self.cls, *ids, self.sep]


class Bge:
    """TextEmbedder 的实现。第一次用时才加载模型。"""

    def __init__(self, model_dir: Path) -> None:
        self.dir = Path(model_dir)
        self._lock = threading.Lock()
        self._sess = None
        self._tok: WordPiece | None = None

    def _load(self):
        with self._lock:
            if self._sess is None:
                if not all((self.dir / f).is_file() for f in FILES):
                    raise EmbedUnavailable("按意思找的模型还没下载")
                try:
                    import onnxruntime as ort
                except ImportError as e:
                    raise EmbedUnavailable("缺少 onnxruntime，运行 uv sync") from e
                ort.disable_telemetry_events()  # 不往外传使用统计
                self._tok = WordPiece(json.loads((self.dir / "tokenizer.json").read_text(encoding="utf-8")))
                self._sess = ort.InferenceSession(str(self.dir / FILES[1]), providers=["CPUExecutionProvider"])
                self._inputs = {i.name for i in self._sess.get_inputs()}
        return self._sess, self._tok

    def texts(self, words: list[str], query: bool = False) -> np.ndarray:
        sess, tok = self._load()
        out = []
        for i in range(0, len(words), BATCH):
            ids = [tok.encode(QUERY + w if query else w) for w in words[i:i + BATCH]]
            width = max(len(x) for x in ids)
            feed = {"input_ids": np.array([x + [0] * (width - len(x)) for x in ids], np.int64),
                    "attention_mask": np.array([[1] * len(x) + [0] * (width - len(x)) for x in ids], np.int64)}
            if "token_type_ids" in self._inputs:
                feed["token_type_ids"] = np.zeros_like(feed["input_ids"])
            v = sess.run(None, feed)[0][:, 0]  # 取 [CLS] 那一格
            out.append(v / np.linalg.norm(v, axis=1, keepdims=True))
        return np.concatenate(out) if out else np.zeros((0, 512), np.float32)
