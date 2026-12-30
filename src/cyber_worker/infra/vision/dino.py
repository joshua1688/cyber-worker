"""图片向量的本机实现：DINOv3 ViT-S/16（Meta，2025；onnx 版 86 MB），onnxruntime 在 CPU 上跑，不需要 PyTorch。

只看图、不懂文字：同一个东西换了大小、光照、背景、朝向，向量还很近；内容换了就离得远。
实测（Mac CPU）：每张约 12 ms。闯关页点过的格子：只打勾和整块换新图，余弦以 SWAP_SIM 0.88 分开，108 次错 1 次
（比像素差的 62% 准得多）。一个小勾、一个数字的变化它看不出来：「有没有变」照旧比像素，它只回答「内容换没换」。
许可：DINOv3 License（可商用；分发模型时附上它的许可）。模型由 infra/models 统一下载，这里只认已经下好的。
"""
from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

from cyber_worker.engine.ports.embed import EmbedUnavailable

FILES = ("onnx/model.onnx", "onnx/model.onnx_data")
SIZE = 224
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)
BATCH = 16


class Dino:
    """DINOv3 图片向量（ImageEmbedder）。线程安全；会话第一次用时才建。"""

    def __init__(self, model_dir: Path, threads: int = 4):
        self.model_dir, self.threads = Path(model_dir), threads
        self._lock = threading.Lock()
        self._session = None

    def _load(self):
        with self._lock:
            if self._session is None:
                from cyber_worker.infra import models
                if not models.ready(self.model_dir.parent, self.model_dir.name):
                    raise EmbedUnavailable("以图搜图的模型还没下载")
                try:
                    import onnxruntime as ort
                except ImportError as e:
                    raise EmbedUnavailable("缺 onnxruntime：运行 uv sync") from e
                ort.disable_telemetry_events()  # 不往外传使用统计
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = self.threads
                opts.log_severity_level = 3
                self._session = ort.InferenceSession(str(self.model_dir / FILES[0]), sess_options=opts,
                                                     providers=["CPUExecutionProvider"])
            return self._session

    def arrays(self, pictures: list[np.ndarray]) -> np.ndarray:
        import cv2
        session = self._load()
        out = []
        for i in range(0, len(pictures), BATCH):
            batch = []
            for p in pictures[i:i + BATCH]:
                rgb = cv2.cvtColor(p, cv2.COLOR_BGR2RGB) if p.ndim == 3 else cv2.cvtColor(p, cv2.COLOR_GRAY2RGB)
                x = cv2.resize(rgb, (SIZE, SIZE), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255
                batch.append(((x - MEAN) / STD).transpose(2, 0, 1))
            v = session.run(["pooler_output"], {"pixel_values": np.stack(batch)})[0]
            out.append(v / np.linalg.norm(v, axis=1, keepdims=True))
        return np.concatenate(out) if out else np.zeros((0, 384), np.float32)

    def images(self, pictures: list[bytes]) -> np.ndarray:
        import cv2
        return self.arrays([cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR) for b in pictures])
