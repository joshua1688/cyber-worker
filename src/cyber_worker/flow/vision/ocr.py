"""文字识别（OCR）：PaddleOCR 的 PP-OCRv6 模型（RapidOCR 转好的 ONNX），用 OpenCV 的 dnn 模块跑。

不装 onnxruntime / rapidocr 包：它们还没有 Python 3.15 的安装包（rapidocr 依赖的 pyclipper 也没有）；
OpenCV 本来就是依赖，跑这两个模型够快（Mac 上一个窗口几百毫秒）。前后处理照 RapidOCR：DB 文字检测 + CTC 识别。
屏幕上的字都是横平竖直的，所以检测框直接取外接矩形，不做方向分类。

模型第一次用时下载到 user_data/models/（约 31 MB，校验 SHA256），之后离线可用。
"""

from __future__ import annotations

import hashlib
import math
import threading
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

_BASE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv6"
MODELS = {  # 名字 → (文件名, 下载地址, SHA256)
    "det": ("PP-OCRv6_det_small.onnx", f"{_BASE}/det/PP-OCRv6_det_small.onnx",
            "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f"),
    "rec": ("PP-OCRv6_rec_small.onnx", f"{_BASE}/rec/PP-OCRv6_rec_small.onnx",
            "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"),
}

DET_SIDE = 736  # 短边不到这么长就放大到这么长（RapidOCR 的默认）
DET_THRESH, BOX_THRESH, UNCLIP = 0.3, 0.5, 1.6
REC_H, REC_W, REC_BATCH = 48, 320, 6
MIN_SCORE = 0.5  # 识别置信度低于这个的当没认出来


class OcrUnavailable(RuntimeError):
    """模型没下载下来 / 文件坏了。消息里写了怎么办。"""


@dataclass(frozen=True)
class TextBox:
    text: str
    x: float  # 在图里的位置（像素，左上角）
    y: float
    w: float
    h: float
    score: float  # 识别置信度 0–1

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2


def _download(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=30) as r, open(tmp, "wb") as f:  # 固定的 https 地址
        while chunk := r.read(1 << 20):
            f.write(chunk)
    tmp.replace(dest)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _varint(data: bytes, i: int) -> tuple[int, int]:
    n = shift = 0
    while True:
        b = data[i]
        i += 1
        n |= (b & 0x7F) << shift
        if b < 0x80:
            return n, i
        shift += 7


def onnx_metadata(path: Path) -> dict[str, str]:
    """ONNX 文件里的 metadata_props（识别模型把字表放在 "character" 里）。OpenCV 读不到它，这里直接解 protobuf 的最外层。"""
    data = path.read_bytes()
    out: dict[str, str] = {}
    i = 0
    while i < len(data):
        key, i = _varint(data, i)
        field, kind = key >> 3, key & 7
        if kind == 0:
            _, i = _varint(data, i)
        elif kind == 1:
            i += 8
        elif kind == 5:
            i += 4
        elif kind == 2:
            n, i = _varint(data, i)
            if field == 14:  # ModelProto.metadata_props：StringStringEntryProto { 1: key, 2: value }
                entry, j, kv = data[i:i + n], 0, {}
                while j < len(entry):
                    k, j = _varint(entry, j)
                    m, j = _varint(entry, j)
                    kv[k >> 3] = entry[j:j + m].decode("utf-8")
                    j += m
                out[kv.get(1, "")] = kv.get(2, "")
            i += n
        else:
            raise ValueError(f"{path.name} 不是有效的 ONNX 文件")
    return out


def _bgr(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    return img[:, :, :3] if img.shape[2] == 4 else img


class Ocr:
    """认出图里所有的字。模型在第一次用时加载（必要时先下载），之后常驻；同一时刻只认一张图（dnn 不是线程安全的）。"""

    def __init__(self, model_dir: Path, *, download: Callable[[str, Path], None] = _download) -> None:
        self.model_dir = Path(model_dir)
        self._download = download
        self._lock = threading.Lock()
        self._det = self._rec = None
        self._chars: list[str] = []
        self._last: tuple[bytes, list[TextBox]] | None = None  # 上一张图的指纹和结果

    def load(self) -> None:
        """下载（没有的话）并加载模型。下载要一会儿：执行时在开始找字之前调，不占「最多等几秒」。"""
        with self._lock:
            if self._det is not None:
                return
            paths = {name: self._ensure(*spec) for name, spec in MODELS.items()}
            chars = onnx_metadata(paths["rec"]).get("character", "").splitlines()
            if not chars:
                raise OcrUnavailable(f"文字识别模型 {paths['rec'].name} 里没有字表：删掉 {self.model_dir} 里的模型文件，"
                                     "下次用时会重新下载")
            self._chars = ["", *chars, " "]  # 0 是 CTC 的空白；最后补一个空格（同 PaddleOCR）
            self._det = cv2.dnn.readNetFromONNX(str(paths["det"]))
            self._rec = cv2.dnn.readNetFromONNX(str(paths["rec"]))

    def _ensure(self, name: str, url: str, sha: str) -> Path:
        path = self.model_dir / name
        if path.exists() and _sha256(path) == sha:
            return path
        self.model_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._download(url, path)
        except Exception as e:  # 网络错误五花八门，统一成一句能照着做的话
            raise OcrUnavailable(f"下载文字识别模型失败（{type(e).__name__}）：检查网络后重试；"
                                 f"也可以手动下载 {url} 放到 {self.model_dir}/") from e
        if _sha256(path) != sha:
            path.unlink(missing_ok=True)
            raise OcrUnavailable(f"下载的文字识别模型 {name} 不完整：检查网络后重试")
        return path

    def read(self, img: np.ndarray) -> list[TextBox]:
        """图里所有认得出的字（一行一个框），从上到下、从左到右。"""
        self.load()
        img = np.ascontiguousarray(_bgr(img))
        # 等字出现时画面常常一动不动：和上一张一模一样就不再认一遍（认一个窗口要几百毫秒，算指纹不到 1 毫秒）
        key = hashlib.blake2b(img.data, digest_size=16, person=str(img.shape).encode()[:16]).digest()
        with self._lock:
            if self._last is not None and self._last[0] == key:
                return list(self._last[1])
            boxes = self._detect(img)
            texts = self._recognize([img[y:y + h, x:x + w] for x, y, w, h in boxes])
            out = [TextBox(t, x, y, w, h, s) for (x, y, w, h), (t, s) in zip(boxes, texts)
                   if s >= MIN_SCORE and t.strip()]
            out.sort(key=lambda b: (b.y, b.x))
            self._last = (key, out)
        return list(out)

    def _detect(self, img: np.ndarray) -> list[tuple[int, int, int, int]]:
        h, w = img.shape[:2]
        ratio = DET_SIDE / min(h, w) if min(h, w) < DET_SIDE else 1.0
        rh, rw = max(32, round(h * ratio / 32) * 32), max(32, round(w * ratio / 32) * 32)
        x = cv2.resize(img, (rw, rh)).astype(np.float32) / 255
        self._det.setInput(((x - 0.5) / 0.5).transpose(2, 0, 1)[None])
        pred = self._det.forward()[0, 0]
        mask = cv2.dilate((pred > DET_THRESH).astype(np.uint8), np.ones((2, 2), np.uint8))
        contours, _ = cv2.findContours(mask * 255, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in contours[:1000]:
            (cx, cy), (bw, bh), angle = cv2.minAreaRect(c)
            if min(bw, bh) < 3:
                continue
            bx, by, bbw, bbh = cv2.boundingRect(c)
            region = np.zeros((bbh, bbw), np.uint8)
            cv2.fillPoly(region, [cv2.boxPoints(((cx - bx, cy - by), (bw, bh), angle)).astype(np.int32)], 1)
            if cv2.mean(pred[by:by + bbh, bx:bx + bbw], region)[0] < BOX_THRESH:
                continue
            # 往外扩一圈（DB 预测的是缩进去的文字核心）：距离 = 面积 × 比例 / 周长，同 PaddleOCR 的 unclip
            d = bw * bh * UNCLIP / (2 * (bw + bh))
            pts = cv2.boxPoints(((cx, cy), (bw + 2 * d, bh + 2 * d), angle))
            if min(bw, bh) + 2 * d < 5:
                continue
            x0, y0 = (pts.min(axis=0) / (rw, rh) * (w, h)).clip(0, (w, h))
            x1, y1 = (pts.max(axis=0) / (rw, rh) * (w, h)).clip(0, (w, h))
            if x1 - x0 > 3 and y1 - y0 > 3:
                out.append((int(x0), int(y0), math.ceil(x1 - x0), math.ceil(y1 - y0)))
        return out

    def _recognize(self, crops: list[np.ndarray]) -> list[tuple[str, float]]:
        out: list[tuple[str, float]] = [("", 0.0)] * len(crops)
        order = sorted(range(len(crops)), key=lambda i: crops[i].shape[1] / crops[i].shape[0])
        for start in range(0, len(order), REC_BATCH):
            batch = order[start:start + REC_BATCH]
            width = int(REC_H * max(REC_W / REC_H, *(crops[i].shape[1] / crops[i].shape[0] for i in batch)))
            blob = np.zeros((len(batch), 3, REC_H, width), np.float32)
            for k, i in enumerate(batch):
                ch, cw = crops[i].shape[:2]
                rw = min(width, math.ceil(REC_H * cw / ch))
                x = cv2.resize(crops[i], (rw, REC_H)).astype(np.float32) / 255
                blob[k, :, :, :rw] = ((x - 0.5) / 0.5).transpose(2, 0, 1)
            self._rec.setInput(blob)
            probs = self._rec.forward()  # (批, 时间步, 字表)
            for k, i in enumerate(batch):
                out[i] = self._decode(probs[k])
        return out

    def _decode(self, probs: np.ndarray) -> tuple[str, float]:
        """CTC 贪心解码：每个时间步取最可能的字，去掉连续重复和空白。"""
        idx, conf = probs.argmax(axis=1), probs.max(axis=1)
        keep = np.ones(len(idx), bool)
        keep[1:] = idx[1:] != idx[:-1]
        keep &= idx != 0
        text = "".join(self._chars[i] for i in idx[keep] if i < len(self._chars))
        return text, float(conf[keep].mean()) if keep.any() else 0.0
