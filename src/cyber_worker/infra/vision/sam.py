"""认整体的本机实现：SAM 3（Meta）按框抠轮廓，在后台进程（sam_worker）里用 PyTorch 跑，studio 进程只收结果。
第一次用时才起进程（加载约 5–10 秒），之后一直备着；studio 退出时进程跟着退出（标准输入关了）。
实测（Mac，MPS 半精度）：840×840 的图每张约 0.7 秒。闯关页 16 宫格 40 题（大模型找框、标号挑主体、这里抠轮廓、
程序算格子）：35 / 40 和答案一样；错的多是轮廓和背景颜色混在一起、少抠了一块。
"""
from __future__ import annotations

import atexit
import json
import queue
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import cv2
import numpy as np

from cyber_worker.engine.ports.segment import SegmentUnavailable, Whole

LOAD_WAIT = 120.0   # 起进程、加载模型最多等多久（秒）
ASK_WAIT = 60.0     # 一张图最多等多久
MARK = "@sam "


class SamSegmenter:
    """Segmenter。线程安全：一次只处理一张图。"""

    def __init__(self, model_dir: Path):
        self.model_dir = Path(model_dir)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._replies: queue.Queue[dict] = queue.Queue()
        self._tmp = Path(tempfile.mkdtemp(prefix="cw-sam-"))
        atexit.register(self.close)

    def available(self) -> bool:
        return (self.model_dir / "config.json").is_file()

    def _start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        if not self.available():
            raise SegmentUnavailable("认整体的模型还没下载")
        self._replies = queue.Queue()
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "cyber_worker.infra.vision.sam_worker", str(self.model_dir)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        threading.Thread(target=self._read, args=(self._proc, self._replies), daemon=True, name="sam-read").start()
        self._wait(LOAD_WAIT, "加载认整体的模型")

    @staticmethod
    def _read(proc: subprocess.Popen, replies: queue.Queue) -> None:
        for line in proc.stdout or ():
            if line.startswith(MARK):
                try:
                    replies.put(json.loads(line[len(MARK):]))
                except ValueError:
                    continue
        replies.put({"error": "进程退出了"})

    def _wait(self, seconds: float, what: str) -> dict:
        try:
            got = self._replies.get(timeout=seconds)
        except queue.Empty:
            self.close()
            raise SegmentUnavailable(f"{what}超时") from None
        if "error" in got:
            if got["error"] == "进程退出了":
                self._proc = None
            raise SegmentUnavailable(f"{what}出错：{got['error']}")
        return got

    def segment(self, image: np.ndarray, box: tuple[float, float, float, float]) -> Whole | None:
        with self._lock:
            self._start()
            src, out = self._tmp / "in.png", self._tmp / "out.npy"
            cv2.imwrite(str(src), cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
            self._send({"image": str(src), "box": [float(v) for v in box], "out": str(out)})
            got = self._wait(ASK_WAIT, "认整体")
            mask = np.load(out)
        return Whole(mask, float(got.get("score", 0.0))) if mask.any() else None

    def find_all(self, image: np.ndarray, phrase: str) -> list[Whole]:
        with self._lock:
            self._start()
            src, out = self._tmp / "in.png", self._tmp / "all.npz"
            cv2.imwrite(str(src), cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
            self._send({"image": str(src), "phrase": phrase, "out": str(out)})
            self._wait(LOAD_WAIT, "按词找")  # 第一次要加载按词找的模型
            data = np.load(out)
        n, h, w = (int(v) for v in data["shape"])
        masks = np.unpackbits(data["masks"], axis=-1, count=w).astype(bool).reshape(n, h, w)
        return sorted((Whole(masks[i], float(data["scores"][i])) for i in range(n)), key=lambda f: -f.score)

    def _send(self, req: dict) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        try:
            self._proc.stdin.write(json.dumps(req) + "\n")
            self._proc.stdin.flush()
        except OSError as e:
            self._proc = None
            raise SegmentUnavailable(f"认整体的进程断了：{e}") from e

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
