"""镜头边界检测（shot boundary detection）与代表帧选取（keyframe selection）：把视频切成一个个分镜（shot），
每个分镜挑一张最能代表它、又清楚的画面。

切点：
  - 首选 TransNetV2（开源的镜头边界检测网络，硬切和淡入淡出、叠化等渐变转场都认得）：画面缩到 48×27，
    每次看 100 帧、步长 50、取中间 50 帧的结果，「是切点」的概率 ≥ TRANSNET_THRESHOLD 的一串帧算一次转场，
    切点取这串帧的第一帧（与原实现、PySceneDetect 的 detect-transnetv2 一致）；
  - 模型用不了时退回内容差分 + 自适应门槛（PySceneDetect 的 AdaptiveDetector：每帧 HSV 三通道和上一帧的平均绝对差
    做变化分，除以前后各 WINDOW 帧的平均 ≥ ADAPTIVE_THRESHOLD 且变化分 ≥ MIN_CONTENT 才算切；参数取自它自带评测里
    三个数据集平均 F1 最高的一组）；
  - 两次切点至少隔 MIN_SHOT 秒。
子镜头（sub-shot）：一个镜头里画面内容变化够大（摄像机移动、换了拍的东西，一镜到底的视频就是这样）也分段：
  每帧的颜色直方图和这一段第一帧比（L1 距离；镜头平移时颜色分布基本不变，拍到新东西才变），超过 DRIFT
  且这一段已有 SUBSHOT_MIN 秒就另起一段；
  一直几乎不动的长镜头每 SUBSHOT_MAX 秒也分一段。分出来的段 part = 1, 2, …（不分段的镜头 part = 0）。
近重复去重（near-duplicate keyframe removal）：代表帧太像的不再单独占一张图——相邻的合并成一个分镜（时间连起来），
  隔开又出现的标成 repeat（文字稿里注明画面同哪个分镜，网格图里不再放）。像不像看缩略图的平均绝对差，
  颜色分布几乎一样时门槛放宽一点（同一个画面换了字幕、贴图）。
代表帧（和 FFmpeg 的 thumbnail 滤镜同一思路，加清晰度把关）：
  1. 只在分镜中间那段挑（两头各让出 EDGE_SHARE，避开转场时半透明、模糊的帧）；
  2. 排除废帧：几乎全黑 / 全白、几乎没有对比度的；再排除明显发糊的（清晰度 = 灰度图拉普拉斯算子响应的方差，
     低于这段里最清楚那帧的 SHARP_KEEP 的不要）；
  3. 剩下的里面挑颜色直方图离这段平均直方图最近的（最有代表性），一样近的挑更清楚的。
一遍解码里顺手算完。只依赖 numpy / Pillow；TransNetV2 用 onnxruntime 跑。
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import numpy as np

ADAPTIVE_THRESHOLD = 3.5   # 变化分 ÷ 前后平均 至少这么多倍
WINDOW = 3                 # 前后各看几帧
MIN_CONTENT = 15.0         # 变化分至少这么大（0–255 尺度）
MIN_SHOT = 0.6             # 一个分镜至少几秒
ANALYZE_WIDTH = 256        # 分析用的画面宽度
TRANSNET_SIZE = (48, 27)   # TransNetV2 的输入尺寸（宽, 高）
TRANSNET_WINDOW, TRANSNET_STEP, TRANSNET_PAD = 100, 50, 25
TRANSNET_THRESHOLD = 0.5
QUIET_HIST, QUIET_THUMB = 0.05, 2.0   # 一段（含前后几帧）里相邻帧直方图 / 缩略图的变化都低于这个：不可能有切点，不送进网络
EDGE_SHARE = 0.15          # 分镜两头各让出这么多（比例）再挑代表帧
DARK, BRIGHT, FLAT = 16, 240, 8.0   # 平均亮度低于 / 高于、亮度标准差低于这个：废帧
SHARP_KEEP = 0.5           # 清晰度低于这段最清楚那帧的这么多倍：算糊
HIST_BINS = 16             # 每个颜色通道的直方图格数
THUMB = (32, 18)           # 比较画面内容变化用的缩略图尺寸
DRIFT = 1.0                # 和这一段第一帧的直方图 L1 距离（0–2）超过这个：拍到别的东西了，另起一段
SUBSHOT_MIN = 2.0          # 子镜头至少几秒
SUBSHOT_MAX = 15.0         # 子镜头最长几秒（画面几乎不动的长镜头也按这个分段）
DUP_DIFF = 12.0            # 两张代表帧缩略图平均绝对差（0–255）低于这个：同一个画面
DUP_DIFF_SAME_COLORS, DUP_HIST = 16.0, 0.1   # 颜色分布 L1 距离低于 DUP_HIST 时，差异低于这个也算同一个画面


@dataclass(frozen=True)
class Shot:
    index: int        # 第几个分镜（从 1 数）
    start: float      # 秒
    end: float        # 秒
    key: float = -1.0  # 代表帧的时刻（秒）；-1 = 没挑过，用正中间
    take: int = 0     # 属于第几个镜头（镜头切换数出来的）；0 = 和 index 一样
    part: int = 0     # 这个镜头里的第几段（子镜头）；0 = 镜头没分段
    repeat: bool = False  # 画面和前面第 index 个分镜一样（隔开又出现）：网格图里不再放

    @property
    def middle(self) -> float:
        return (self.start + self.end) / 2

    @property
    def keyframe(self) -> float:
        return self.key if self.key >= 0 else self.middle


@dataclass(frozen=True)
class FrameStats:
    t: float
    hist: np.ndarray     # 归一化的 RGB 直方图（3 × HIST_BINS）
    sharp: float         # 拉普拉斯方差
    mean: float          # 平均亮度
    std: float           # 亮度标准差
    thumb: np.ndarray    # THUMB 尺寸的缩略图（float32），比较画面内容变化


def analyze_size(width: int, height: int) -> tuple[int, int]:
    """分析用的缩小尺寸：宽缩到 ANALYZE_WIDTH 到 1.5 倍之间（整数倍缩小），本来就小的不缩。"""
    k = max(1, width // ANALYZE_WIDTH)
    return max(2, width // k), max(2, height // k)


def hsv(rgb: np.ndarray) -> np.ndarray:
    """RGB (h, w, 3) uint8 → HSV (h, w, 3) uint8。"""
    from PIL import Image
    return np.asarray(Image.fromarray(rgb).convert("HSV"))


def frame_score(prev: np.ndarray, cur: np.ndarray) -> float:
    """两帧 HSV 的变化分：三个通道平均绝对差的平均（权重相同，不算边缘）。"""
    d = np.abs(cur.astype(np.int16) - prev.astype(np.int16))
    return float(d.reshape(-1, 3).mean(axis=0).mean())


def stats(t: float, rgb: np.ndarray) -> FrameStats:
    """一帧的代表帧特征：颜色直方图、清晰度、亮度。"""
    gray = rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    lap = (gray[1:-1, :-2] + gray[1:-1, 2:] + gray[:-2, 1:-1] + gray[2:, 1:-1] - 4 * gray[1:-1, 1:-1])
    hist = np.concatenate([np.bincount(rgb[..., c].reshape(-1) // (256 // HIST_BINS), minlength=HIST_BINS)
                           for c in range(3)]).astype(np.float32)
    from PIL import Image
    thumb = np.asarray(Image.fromarray(rgb).resize(THUMB, Image.BOX), np.float32)
    return FrameStats(t, hist / max(1.0, hist.sum()), float(lap.var()), float(gray.mean()), float(gray.std()), thumb)


def subshots(frames: list[FrameStats], start: float, end: float) -> list[tuple[float, float]]:
    """一个镜头按画面内容变化分成几段（见模块说明）。不用分就是 [(start, end)]。"""
    inside = [f for f in frames if start <= f.t < end]
    if end - start < 2 * SUBSHOT_MIN or not inside:
        return [(start, end)]
    cuts, anchor, began = [], inside[0], start
    for f in inside[1:]:
        long_enough = f.t - began >= SUBSHOT_MIN and end - f.t >= SUBSHOT_MIN
        moved = float(np.abs(f.hist - anchor.hist).sum()) > DRIFT
        if long_enough and (moved or f.t - began >= SUBSHOT_MAX):
            cuts.append(f.t)
            anchor, began = f, f.t
    bounds = [start, *cuts, end]
    return list(pairwise(bounds))


def pick_keyframe(frames: list[FrameStats], start: float, end: float) -> float:
    """一个分镜里挑代表帧（见模块说明）。没有帧时取正中间。"""
    inside = [f for f in frames if start <= f.t < end]
    if not inside:
        return (start + end) / 2
    edge = (end - start) * EDGE_SHARE
    cand = [f for f in inside if start + edge <= f.t <= end - edge] or inside
    cand = [f for f in cand if DARK <= f.mean <= BRIGHT and f.std >= FLAT] or cand
    sharpest = max(f.sharp for f in cand)
    cand = [f for f in cand if f.sharp >= SHARP_KEEP * sharpest] or cand
    avg = np.mean([f.hist for f in cand], axis=0)
    best = min(cand, key=lambda f: (round(float(np.square(f.hist - avg).sum()), 4), -f.sharp))
    return best.t


def _near(times: list[float], t: float) -> int:
    i = int(np.searchsorted(times, t))
    return min(max(i, 0), len(times) - 1)


def same_picture(a: FrameStats, b: FrameStats) -> bool:
    diff = float(np.abs(a.thumb - b.thumb).mean())
    return diff < DUP_DIFF or (diff < DUP_DIFF_SAME_COLORS and float(np.abs(a.hist - b.hist).sum()) < DUP_HIST)


def dedupe(shots: list[Shot], frames: list[FrameStats]) -> list[Shot]:
    """近重复去重（见模块说明）。返回重新编号的分镜：相邻相同的并成一个，隔开相同的 repeat=True、index 指向第一次出现的。"""
    if not frames:
        return shots
    times = [f.t for f in frames]
    out: list[Shot] = []
    kept: list[tuple[int, FrameStats]] = []          # (分镜编号, 代表帧)
    for s in shots:
        key = frames[_near(times, s.keyframe)]
        if out and not out[-1].repeat and same_picture(kept[-1][1], key) and kept[-1][0] == out[-1].index:
            last = out[-1]                           # 和上一个分镜一样：并进去
            out[-1] = Shot(last.index, last.start, s.end, last.key, last.take, last.part)
            continue
        if out and out[-1].repeat and same_picture(frames[_near(times, out[-1].keyframe)], key):
            last = out[-1]                           # 接着重复同一个画面：并进那段重复
            out[-1] = Shot(last.index, last.start, s.end, last.key, last.take, last.part, True)
            continue
        twin = next((n for n, f in kept if same_picture(f, key)), 0)
        if twin:
            out.append(Shot(twin, s.start, s.end, s.key, s.take, s.part, True))
            continue
        n = len(kept) + 1
        kept.append((n, key))
        out.append(Shot(n, s.start, s.end, s.key, s.take, s.part))
    return out


class AdaptiveCuts:
    """逐帧喂变化分，返回切点（秒）。和前后各 window 帧的平均比，所以切点会晚 window 帧才确定。"""

    def __init__(self, threshold: float = ADAPTIVE_THRESHOLD, window: int = WINDOW,
                 min_content: float = MIN_CONTENT, min_shot: float = MIN_SHOT):
        self.threshold, self.window, self.min_content, self.min_shot = threshold, window, min_content, min_shot
        self._buf: list[tuple[float, float]] = []
        self._last: float | None = None

    def push(self, t: float, score: float) -> float | None:
        if self._last is None:
            self._last = t
        need = 2 * self.window + 1
        self._buf.append((t, score))
        if len(self._buf) < need:
            return None
        self._buf = self._buf[-need:]
        at, s = self._buf[self.window]
        around = [x for i, (_, x) in enumerate(self._buf) if i != self.window]
        avg = sum(around) / len(around)
        quiet = 255.0 if s >= self.min_content else 0.0       # 前后都几乎不动：这一帧够大就算切
        ratio = quiet if avg < 1e-5 else min(s / avg, 255.0)
        if ratio >= self.threshold and s >= self.min_content and at - self._last >= self.min_shot:
            self._last = at
            return at
        return None


class TransNet:
    """TransNetV2（ONNX），边解码边推理：add() 一帧帧喂 48×27 的画面和这一帧动没动，凑够一段就交给后台的几个推理会话
    （一个会话吃不满多核：开几个并行，比一个会话开满线程快）；画面几乎不动的段不送进网络。finish() 返回每帧的概率。"""

    def __init__(self, model: Path, threshold: float = TRANSNET_THRESHOLD, workers: int | None = None):
        import os
        from concurrent.futures import ThreadPoolExecutor

        import onnxruntime as ort
        ort.disable_telemetry_events()  # 不往外传使用统计
        cores = os.cpu_count() or 4
        self.workers = workers or max(1, min(6, cores // 2))
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        opts.intra_op_num_threads = max(1, cores // self.workers)
        # 只用 CPU：CoreML 在 macOS 上只接得住这个网络的一部分算子，切开跑不比 CPU 快，个别输入还会出错
        self.sessions = [ort.InferenceSession(str(model), opts, providers=["CPUExecutionProvider"])
                         for _ in range(self.workers)]
        self.input = self.sessions[0].get_inputs()[0].name
        self.threshold = threshold
        self.pool = ThreadPoolExecutor(self.workers, thread_name_prefix="transnet")
        self.reset()

    def reset(self) -> None:
        self.frames: list[np.ndarray] = []
        self.moving: list[bool] = []
        self.futures: dict[int, object] = {}
        self._next = 0          # 下一段的编号

    def _run(self, k: int, window: np.ndarray) -> np.ndarray:
        sess = self.sessions[k % self.workers]
        prob = sess.run(None, {self.input: window[None].astype(np.float32)})[0][0, :, 0]  # 导出版本输出的已经是概率
        return prob[TRANSNET_PAD:TRANSNET_PAD + TRANSNET_STEP]

    def _window(self, k: int, last: bool = False) -> None:
        """第 k 段：原序列前面补 TRANSNET_PAD 帧第一帧、后面补最后一帧以后的 [k·STEP, k·STEP + WINDOW)。"""
        lo = k * TRANSNET_STEP - TRANSNET_PAD
        idx = np.clip(np.arange(lo, lo + TRANSNET_WINDOW), 0, len(self.frames) - 1)
        core = self.moving[max(0, lo + TRANSNET_PAD - 5):lo + TRANSNET_PAD + TRANSNET_STEP + 5]
        if not any(core):
            self.futures[k] = None
            return
        window = np.stack([self.frames[i] for i in idx])
        self.futures[k] = self.pool.submit(self._run, k, window)

    def add(self, tiny: np.ndarray, moving: bool) -> None:
        self.frames.append(tiny)
        self.moving.append(moving)
        while (self._next + 1) * TRANSNET_STEP + TRANSNET_PAD <= len(self.frames):
            self._window(self._next)
            self._next += 1

    def probabilities(self) -> np.ndarray:
        n = len(self.frames)
        while self._next * TRANSNET_STEP < n:
            self._window(self._next, last=True)
            self._next += 1
        parts = [np.zeros(TRANSNET_STEP, np.float32) if f is None else f.result()
                 for _, f in sorted(self.futures.items())]
        return np.concatenate(parts)[:n] if parts else np.zeros(n, np.float32)

    def cuts(self, times: list[float], min_shot: float = MIN_SHOT) -> list[float]:
        if len(self.frames) < 2:
            return []
        hot = self.probabilities() >= self.threshold
        out, last = [], times[0]
        for i in range(1, len(hot)):
            if hot[i] and not hot[i - 1] and times[i] - last >= min_shot:
                out.append(times[i])
                last = times[i]
        return out


def _transnet(model: Path | None):
    if model is None or not Path(model).exists():
        return None
    try:
        return TransNet(Path(model))
    except Exception:  # noqa: BLE001 —— 模型坏了 / onnxruntime 用不了：退回内容差分
        return None


def detect(frames: Iterable[tuple[float, np.ndarray]], duration: float, model: Path | None = None,
           **kw) -> list[Shot]:
    """frames：按时间顺序的 (秒, 缩小后的 RGB)；duration：视频总长（秒）；model：TransNetV2 的 ONNX 文件。
    返回分镜列表（至少一个），每个带代表帧时刻。"""
    from PIL import Image
    net = _transnet(model)
    adaptive = AdaptiveCuts(**kw) if net is None else None
    cuts: list[float] = []
    times: list[float] = []
    feats: list[FrameStats] = []
    prev = None
    for t, rgb in frames:
        f = stats(t, rgb)
        if net is not None:
            last = feats[-1] if feats else f
            moving = (float(np.abs(f.hist - last.hist).sum()) > QUIET_HIST
                      or float(np.abs(f.thumb - last.thumb).mean()) > QUIET_THUMB)
            times.append(t)
            net.add(np.asarray(Image.fromarray(rgb).resize(TRANSNET_SIZE, Image.BOX)), moving)
            feats.append(f)
            continue
        feats.append(f)
        cur = hsv(rgb)
        if prev is not None and (at := adaptive.push(t, frame_score(prev, cur))) is not None:
            cuts.append(at)
        prev = cur
    if net is not None and times:
        cuts = net.cuts(times, kw.get("min_shot", MIN_SHOT))
    bounds = [0.0, *cuts, max(duration, cuts[-1] if cuts else 0.0)]
    spans = [(a, b) for a, b in pairwise(bounds) if b > a] or [(0.0, duration)]
    out: list[Shot] = []
    for take, (a, b) in enumerate(spans, 1):
        parts = subshots(feats, a, b)
        for k, (p0, p1) in enumerate(parts, 1):
            out.append(Shot(len(out) + 1, p0, p1, pick_keyframe(feats, p0, p1), take, k if len(parts) > 1 else 0))
    return dedupe(out, feats)   # 张数只由内容决定：画面不同就留下，不按时长限张数


def detector_name(model: Path | None) -> str:
    return "TransNetV2" if _transnet(model) is not None else "内容差分"
