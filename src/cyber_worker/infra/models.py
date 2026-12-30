"""本机小模型：一张表登记每个模型（管什么、多大、有哪些文件、从哪下），一个共用的下载。

模型都放在 user_data/models/<模型> 下。用到时才下：功能先问 missing() 缺哪几个，问过用户再 download()；
用户不下，功能退回不用模型的办法。每个文件几个下载地址依次试（国外 huggingface.co、国内 hf-mirror.com），
多连接分段下、断了接着下（和下视频同一套 segmented），按登记的大小认是不是下完整了；
下到一半的留着 .part，下次接着下。
"""
from __future__ import annotations

import os
import shutil
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.engine.units import file_size
from cyber_worker.infra.speech import runtime_files

HOSTS = ("https://huggingface.co", "https://hf-mirror.com")  # 国外、国内各一个：先探一下哪个快，快的先用，另一个备用
TIMEOUT = 60
PROBE = 5  # 秒：开下之前同时探各个地址，最多等这么久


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


def _ms(repo: str, path: str) -> tuple[str, ...]:
    """魔搭（ModelScope）也有的：先列魔搭（国内快，不用登录同意许可），再列两个 huggingface 地址。"""
    return (f"https://modelscope.cn/models/{repo}/resolve/master/{path}", *_hf(repo, path))


_SENSE = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
_CLIP = "Xenova/clip-vit-base-patch32"
_BGE = "Xenova/bge-small-zh-v1.5"
_VOICE = "csukuangfj/speaker-embedding-models"
_SAM = "jetjodh/sam3"  # 和官方 facebook/sam3 同一份文件，不用申请
TURN_END = "smart-turn-v3.2-cpu.onnx"  # 听语气判断说完没有
_DINO = "onnx-community/dinov3-vits16-pretrain-lvd1689m-ONNX"
_TTS = "mlx-community/Ming-3.0-tts-0.5B-8bit"
MODELS = {m.key: m for m in (
    Model("speech", "语音识别", "把视频里说的话转成文字", (
        File("model.int8.onnx", 239_233_841, _hf(_SENSE, "model.int8.onnx")),
        File("tokens.txt", 315_894, _hf(_SENSE, "tokens.txt")),
        File("silero_vad.onnx", 643_854, ("https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
                                          *_hf("csukuangfj/vad", "silero_vad.onnx"))),
        File(TURN_END, 8_679_182, _hf("pipecat-ai/smart-turn-v3", TURN_END)))),
    Model("speakers", "分出谁在说话", "听音色分出视频里谁在说话", (
        File("campplus.onnx", 28_281_139,
             _hf(_VOICE, "campplus.onnx", path="3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx")),)),
    Model("shots", "找分镜", "把视频按镜头切开", (
        File("transnetv2.onnx", 31_250_929, _hf("elya5/transnetv2", "transnetv2.onnx")),)),
    Model("clip", "文字搜图", "在视频里用一句话描述找人、找东西", (
        File("vocab.json", 862_328, _hf(_CLIP, "vocab.json")),
        File("merges.txt", 524_619, _hf(_CLIP, "merges.txt")),
        File("onnx/text_model_quantized.onnx", 64_504_507, _hf(_CLIP, "onnx/text_model_quantized.onnx")),
        File("onnx/vision_model_quantized.onnx", 89_117_001, _hf(_CLIP, "onnx/vision_model_quantized.onnx")))),
    Model("bge", "按意思找", "聊天时按意思挑表情包", (
        File("tokenizer.json", 439_125, _hf(_BGE, "tokenizer.json")),
        File("onnx/model_quantized.onnx", 24_010_842, _hf(_BGE, "onnx/model_quantized.onnx")))),
    Model("sam3", "认整体", "认出画面上一样东西的完整轮廓", tuple(
        File(n, size, _hf(_SAM, n)) for n, size in (
            ("config.json", 25_843), ("processor_config.json", 1_712), ("tokenizer.json", 3_642_073),
            ("tokenizer_config.json", 799), ("special_tokens_map.json", 588), ("vocab.json", 862_328),
            ("merges.txt", 524_619), ("model.safetensors", 3_439_938_512)))),
    Model("dino", "以图搜图", "看出两张图是不是同样的内容", (
        File("onnx/model.onnx", 137_969, _ms(_DINO, "onnx/model.onnx")),
        File("onnx/model.onnx_data", 86_347_776, _ms(_DINO, "onnx/model.onnx_data")))),
    Model("voice", "语音播报", "把助手的想法念出来", (
        *(File(n, size, _ms(_TTS, n)) for n, size in (
            ("config.json", 6_087), ("tokenizer.json", 11_431_389), ("tokenizer_config.json", 16_260),
            ("added_tokens.json", 1_785), ("special_tokens_map.json", 2_726), ("vocab.json", 2_776_833),
            ("merges.txt", 1_671_853), ("model.safetensors.index.json", 201_850), ("model.safetensors", 1_573_366_591))),
        *(File(f"runtime/{name}", size, tuple(f"{h}/{path}/{name}" for h in runtime_files.HOSTS))
          for path, name, size, _ in runtime_files.WHEELS))),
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
    return file_size(size)


def download(root: Path, key: str, progress: Callable[[int, int], None] = lambda got, total: None,
             stop: Callable[[], bool] = lambda: False) -> Path:
    """把这个模型缺的文件下下来；progress(已下字节, 一共字节)。几个地址都不行就 ModelUnavailable。"""
    from cyber_worker.automation.media import segmented
    model, d = MODELS[key], folder(root, key)
    total = model.size
    done = sum(f.size for f in model.files if (d / f.name).is_file() and (d / f.name).stat().st_size == f.size)
    progress(done, total)  # 接着下的：一开始就报已经有的，不先显示 0%
    for f in model.files:
        dst = d / f.name
        if dst.is_file() and dst.stat().st_size == f.size:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        part, last = dst.with_name(dst.name + ".part"), None

        def tell(got: int, *_, base: int = done, size: int = f.size) -> None:
            progress(base + min(got, size), total)

        for url in fastest(f.urls):
            if stop():
                raise ModelUnavailable("停下了")
            try:
                if not segmented.download(url, part, {"User-Agent": "Mozilla/5.0"}, _open,
                                          progress=tell, timeout=TIMEOUT, stop=stop):
                    _single(url, part, tell, stop)
                if part.stat().st_size != f.size:
                    raise OSError(f"大小不对：{part.stat().st_size} / {f.size}")
                segmented.forget(part)
                os.replace(part, dst)
                break
            except segmented.Stopped as e:  # 叫停了：不是地址的错，别换下一个
                raise ModelUnavailable("停下了") from e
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


def fastest(urls) -> list[str]:
    """同时探一下各个下载地址（拿 1 个字节），回得快的排前面；探不通的放最后，照样留着备用。
    国外地址在国内常常连不上，不探的话要白等一整个 TIMEOUT 才换镜像。"""
    urls = list(urls)
    if len(urls) < 2:
        return urls
    took: dict[str, float] = {}

    def one(url: str) -> None:
        began = time.monotonic()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-0"})
            with urllib.request.urlopen(req, timeout=PROBE) as r:
                r.read(1)
            took[url] = time.monotonic() - began
        except (OSError, ValueError):
            pass
    threads = [threading.Thread(target=one, args=(u,), daemon=True) for u in urls]
    for t in threads:
        t.start()
    for t in threads:
        t.join(PROBE + 1)
    return sorted(urls, key=lambda u: took.get(u, float("inf")))  # 一样（都探不通）就照原来的顺序


def _single(url: str, part: Path, progress: Callable[[int], None], stop=lambda: False) -> None:
    """服务器不支持分段：一条连接从头下。"""
    from cyber_worker.automation.media import segmented
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    got = 0
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r, open(part, "wb") as out:
        while chunk := r.read(1 << 20):
            if stop():
                raise segmented.Stopped
            out.write(chunk)
            got += len(chunk)
            progress(got)


class Shelf:
    """这台电脑的模型架子（user_data/models）：缺哪几个、下哪一个、正在下到哪、删掉哪个。
    助手做事时要用（问过用户再下）和设置 › 功能组件页都走这里，同一个模型同时只下一份：后来的等先来的下完。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}  # 正在下的：{got, total, began, stop, done}
        self._errors: dict[str, str] = {}  # 上次没下下来的原因（再下一次就清掉）

    def missing(self, keys) -> list[Model]:
        return missing(self.root, keys)

    def download(self, key: str, progress=lambda got, total: None, stop=lambda: False) -> Path:
        with self._lock:
            job = self._jobs.get(key)
            mine = job is None
            if mine:
                job = self._jobs[key] = {"got": 0, "total": MODELS[key].size, "began": time.monotonic(),
                                         "stop": threading.Event(), "done": threading.Event()}
                self._errors.pop(key, None)
        if not mine:  # 别处正在下这一个：等它下完，进度照样报
            while not job["done"].wait(0.5):
                progress(job["got"], job["total"])
                if stop():
                    raise ModelUnavailable("停下了")
            if not ready(self.root, key):
                raise ModelUnavailable(self._errors.get(key) or f"「{MODELS[key].title}」模型没下下来")
            return folder(self.root, key)

        def tell(got: int, total: int) -> None:
            job["got"], job["total"] = got, total
            progress(got, total)
        try:
            return download(self.root, key, tell, lambda: stop() or job["stop"].is_set())
        except Exception as e:
            with self._lock:
                self._errors[key] = "停下了" if job["stop"].is_set() else str(e)
            raise
        finally:
            with self._lock:
                self._jobs.pop(key, None)
            job["done"].set()

    def start(self, keys) -> None:
        """在后台把这几个里缺的下好（设置页点「下载」）。"""
        lack = [m.key for m in self.missing(keys)]

        def work() -> None:
            for key in lack:
                try:
                    self.download(key)
                except Exception:  # noqa: BLE001 —— 原因记在 _errors，页面来问时说
                    return
        if lack:
            threading.Thread(target=work, daemon=True, name="model-download").start()

    def cancel(self, keys) -> None:
        with self._lock:
            for key in keys:
                if key in self._jobs:
                    self._jobs[key]["stop"].set()

    def status(self, keys) -> dict:
        """这几个模型合起来：ok 都下好了 / go 正在下（got、total、eta 秒）/ bad 上次没下下来（error）/ no 还没下。"""
        keys = list(keys)
        size = sum(MODELS[k].size for k in keys)
        if not self.missing(keys):
            return {"state": "ok", "size": size}
        with self._lock:
            jobs = {k: dict(self._jobs[k]) for k in keys if k in self._jobs}
            error = next((self._errors[k] for k in keys if k in self._errors), "")
        if jobs:
            got = sum(MODELS[k].size for k in keys if ready(self.root, k)) + sum(j["got"] for j in jobs.values())
            spent = time.monotonic() - min(j["began"] for j in jobs.values())
            done_now = sum(j["got"] for j in jobs.values())
            left = size - got
            eta = round(spent / done_now * left) if done_now and spent > 2 else None
            return {"state": "go", "size": size, "got": got, "total": size, "eta": eta}
        if error and error != "停下了":
            return {"state": "bad", "size": size, "error": error}
        return {"state": "no", "size": size}

    def remove(self, keys) -> None:
        """删掉这几个模型的文件（正在下的先停）。"""
        self.cancel(keys)
        for key in keys:
            shutil.rmtree(folder(self.root, key), ignore_errors=True)

    def used(self) -> int:
        """已经下好的模型一共占多少。"""
        return sum(m.size for k, m in MODELS.items() if ready(self.root, k))
