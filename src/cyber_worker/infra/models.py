"""本机小模型：一张表登记每个模型（管什么、多大、有哪些文件、从哪下），一个共用的下载。

模型都放在 user_data/models/<模型> 下。用到时才下：功能先问 missing() 缺哪几个，问过用户再 download()；
用户不下，功能退回不用模型的办法。每个文件几个下载地址依次试（国外 huggingface.co、国内 hf-mirror.com），
多连接分段下、断了接着下（和下视频同一套 segmented），按登记的大小认是不是下完整了；
下到一半的留着 .part，下次接着下。
"""
from __future__ import annotations

import os
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

HOSTS = ("https://huggingface.co", "https://hf-mirror.com")  # 国外、国内各一个；依次试
TIMEOUT = 60


class ModelUnavailable(RuntimeError):
    """下载不下来（几个地址都不行）。"""


@dataclass(frozen=True)
class File:
    name: str                 # 模型文件夹里的相对路径
    size: int                 # 完整的文件多大（字节）：大小对得上才算下好了
    urls: tuple[str, ...]     # 下载地址，依次试


@dataclass(frozen=True)
class Model:
    key: str                  # 也是 user_data/models 下的文件夹名
    title: str                # 给人看的名字
    purpose: str              # 管什么（一句大白话）
    files: tuple[File, ...]

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)


def _hf(repo: str, name: str, *, path: str = "") -> tuple[str, ...]:
    return tuple(f"{h}/{repo}/resolve/main/{path or name}" for h in HOSTS)


_SENSE = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
_CLIP = "Xenova/clip-vit-base-patch32"
MODELS = {m.key: m for m in (
    Model("speech", "语音识别", "把视频里说的话转成文字", (
        File("model.int8.onnx", 239_233_841, _hf(_SENSE, "model.int8.onnx")),
        File("tokens.txt", 315_894, _hf(_SENSE, "tokens.txt")),
        File("silero_vad.onnx", 643_854, ("https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
                                          *_hf("csukuangfj/vad", "silero_vad.onnx"))))),
    Model("shots", "找分镜", "把视频按镜头切开", (
        File("transnetv2.onnx", 31_250_929, _hf("elya5/transnetv2", "transnetv2.onnx")),)),
    Model("clip", "按画面找", "在视频里按画面找人、找东西", (
        File("vocab.json", 862_328, _hf(_CLIP, "vocab.json")),
        File("merges.txt", 524_619, _hf(_CLIP, "merges.txt")),
        File("onnx/text_model_quantized.onnx", 64_504_507, _hf(_CLIP, "onnx/text_model_quantized.onnx")),
        File("onnx/vision_model_quantized.onnx", 89_117_001, _hf(_CLIP, "onnx/vision_model_quantized.onnx")))),
)}


def folder(root: Path, key: str) -> Path:
    return Path(root) / key


def ready(root: Path, key: str) -> bool:
    """这个模型的文件都在、大小都对。"""
    d = folder(root, key)
    return all((p := d / f.name).is_file() and p.stat().st_size == f.size for f in MODELS[key].files)


def missing(root: Path, keys) -> list[Model]:
    return [MODELS[k] for k in keys if not ready(root, k)]


def mb(size: int) -> str:
    return f"{max(1, round(size / 1_000_000))} MB"


def download(root: Path, key: str, progress: Callable[[int, int], None] = lambda got, total: None,
             stop: Callable[[], bool] = lambda: False) -> Path:
    """把这个模型缺的文件下下来；progress(已下字节, 一共字节)。几个地址都不行就 ModelUnavailable。"""
    from cyber_worker.flow.media import segmented
    model, d = MODELS[key], folder(root, key)
    total = model.size
    done = sum(f.size for f in model.files if (d / f.name).is_file() and (d / f.name).stat().st_size == f.size)
    for f in model.files:
        dst = d / f.name
        if dst.is_file() and dst.stat().st_size == f.size:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        part, last = dst.with_name(dst.name + ".part"), None

        def tell(got: int, *_, base: int = done, size: int = f.size) -> None:
            progress(base + min(got, size), total)

        for url in f.urls:
            if stop():
                raise ModelUnavailable("停下了")
            try:
                if not segmented.download(url, part, {"User-Agent": "Mozilla/5.0"}, _open,
                                          progress=tell, timeout=TIMEOUT):
                    _single(url, part, tell)
                if part.stat().st_size != f.size:
                    raise OSError(f"大小不对：{part.stat().st_size} / {f.size}")
                segmented.forget(part)
                os.replace(part, dst)
                break
            except (OSError, ValueError) as e:
                last = e
                if part.exists() and not segmented.started(part):
                    part.unlink(missing_ok=True)
        else:
            raise ModelUnavailable(f"「{model.title}」模型下载不下来：看看网络，再试一次") from last
        done += f.size
        progress(done, total)
    return d


def _open(req):
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def _single(url: str, part: Path, progress: Callable[[int], None]) -> None:
    """服务器不支持分段：一条连接从头下。"""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    got = 0
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r, open(part, "wb") as out:
        while chunk := r.read(1 << 20):
            out.write(chunk)
            got += len(chunk)
            progress(got)


class Shelf:
    """给助手用的：这台电脑的模型架子（user_data/models）。缺哪几个、下哪一个。"""

    def __init__(self, root: Path):
        self.root = Path(root)

    def missing(self, keys) -> list[Model]:
        return missing(self.root, keys)

    def download(self, key: str, progress=lambda got, total: None, stop=lambda: False) -> Path:
        return download(self.root, key, progress, stop)
