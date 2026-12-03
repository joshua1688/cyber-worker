"""信号层：声音每 HOP 秒的响度（dB），画面每 STEP 秒的「新内容」分数和动作量。

画面新内容（novelty）：一块在出现前 CALM 秒都没动过的地方，出现了和前 HISTORY 秒里每一帧都不一样的样子，
并且至少留住 STAY 秒。所以录屏里冒出的几个小字算，光标游动、转圈、呼吸、口播的人换个姿势都不算。
一直在跳的小块（时钟、计时、网速，附近 BUSY_WIN 秒里频繁在变、不超过 BUSY_SPAN 格）盖掉不看；
一长排在变的是在打字，不盖。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

HOP = 0.02            # 声音：每格 20 毫秒
AUDIO_RATE = 16000    # 量响度用的采样率

STEP = 0.5            # 画面：每 0.5 秒取一帧
W, H = 480, 270       # 比较用的尺寸
DIFF = 18             # 灰度差超过这个算「不一样」
HISTORY = 10.0        # 跟前多少秒比：跟这段里任何一帧都不像才算新
STAY = 1.0            # 新样子至少留多久
CALM = 2.0            # 新东西要出现在原本安静的地方：出现前这么久那一小格没动过
MIN_BLOB = 6          # 新东西至少多大（比较尺寸下的像素数）
CELL = 8              # 找「一直在跳」的地方：按 8×8 的小格算
BUSY_CELL = 0.3       # 一小格在附近多少比例的采样里都在变：算一直在跳
BUSY_WIN = 10.0       # 看附近多久
LOOK = 10             # 缩略图：比较尺寸每隔几个像素取一个（48×27）
BUSY_SPAN = 3         # 一直在跳的东西最多几格宽 / 高（再大就是在打字、在滚动）


@dataclass
class Visual:
    ts: np.ndarray       # 每个采样点的时间（秒）
    score: np.ndarray    # 新内容分数（像素数）；0 = 没有新东西
    motion: np.ndarray   # 跟上一帧比动了多少像素（一直在跳的地方不算）
    # 每个采样点的小缩略图（认「同一个画面又回来了」）
    look: np.ndarray = field(default_factory=lambda: np.zeros((0, 1, 1), np.int16))


def loudness(video: Path) -> np.ndarray:
    """每 HOP 秒一格的响度（dB）。没有声音轨给空。"""
    import av
    with av.open(str(video)) as c:
        if not c.streams.audio:
            return np.zeros(0, np.float32)
        rs = av.AudioResampler(format="s16", layout="mono", rate=AUDIO_RATE)
        chunks = [r.to_ndarray().reshape(-1) for f in c.decode(c.streams.audio[0]) for r in rs.resample(f)]
    if not chunks:
        return np.zeros(0, np.float32)
    x = np.concatenate(chunks).astype(np.float32) / 32768
    per = int(AUDIO_RATE * HOP)
    n = len(x) // per
    x = x[: n * per].reshape(n, per)
    return (20 * np.log10(np.sqrt((x ** 2).mean(axis=1)) + 1e-6)).astype(np.float32)


def frames(video: Path, progress: Callable[[float], None] | None = None):
    """每 STEP 秒一帧：(时间, 缩小模糊后的灰度图)。"""
    import av
    import cv2
    with av.open(str(video)) as c:
        s = c.streams.video[0]
        s.thread_type = "AUTO"
        total = float(c.duration / 1e6) if c.duration else 0.0
        nxt = 0.0
        for f in c.decode(s):
            if f.pts is None:
                continue
            t = float(f.pts * f.time_base)
            if t + 1e-6 < nxt:
                continue
            nxt = t + STEP
            if progress is not None and total:
                progress(min(1.0, t / total))
            g = cv2.cvtColor(f.to_ndarray(format="rgb24"), cv2.COLOR_RGB2GRAY)
            g = cv2.resize(g, (W, H), interpolation=cv2.INTER_AREA)
            yield t, cv2.GaussianBlur(g, (3, 3), 0)


def _busy_cells(cell: np.ndarray, n: int) -> np.ndarray:
    """每个采样点：哪些小格「一直在跳」（附近 BUSY_WIN 秒里变得频繁、而且是小块）。"""
    import cv2
    gh, gw = cell.shape[1:]
    win = max(1, int(BUSY_WIN / STEP))
    c = np.cumsum(np.r_[np.zeros((1, gh, gw), np.float32), cell], axis=0)
    k = np.arange(n)
    lo, hi = np.clip(k - win // 2, 0, n - 1), np.clip(k + win // 2, 1, n - 1)
    rate = (c[hi] - c[lo]) / np.maximum(1, hi - lo)[:, None, None]
    kern = np.ones((3, 3), np.uint8)
    out = np.zeros((n, gh, gw), bool)
    for i in range(n):
        hot = (rate[i] > BUSY_CELL).astype(np.uint8)
        k2, lab, st, _ = cv2.connectedComponentsWithStats(hot, connectivity=8)
        for j in range(1, k2):  # 一长排在变的是在打字（新字一路往后加），不算一直在跳
            if st[j, cv2.CC_STAT_WIDTH] > BUSY_SPAN or st[j, cv2.CC_STAT_HEIGHT] > BUSY_SPAN:
                hot[lab == j] = 0
        out[i] = cv2.dilate(hot, kern).astype(bool)
    return out


def visual(video: Path, progress: Callable[[float], None] | None = None) -> Visual:
    """画面这一层：每个采样点的时间、新内容分数、动作量。"""
    import cv2
    got = list(frames(video, progress))
    if len(got) < 3:
        n = len(got)
        return Visual(np.array([t for t, _ in got]), np.zeros(n), np.zeros(n))
    ts = np.array([t for t, _ in got])
    fs = np.stack([g for _, g in got]).astype(np.int16)
    n = len(fs)
    changed = np.abs(np.diff(fs, axis=0)) > DIFF
    gh, gw = H // CELL, W // CELL
    cell = changed[:, :gh * CELL, :gw * CELL].reshape(len(changed), gh, CELL, gw, CELL).any(axis=(2, 4)).astype(np.float32)
    hot = _busy_cells(cell, n)
    up = lambda m: np.pad(np.repeat(np.repeat(m, CELL, -2), CELL, -1), ((0, H - gh * CELL), (0, W - gw * CELL)))  # noqa: E731
    motion = np.zeros(n)
    for i in range(1, n):
        motion[i] = (changed[i - 1] & ~up(hot[i])).sum()
    hist, stay, calm_n = int(HISTORY / STEP), max(1, int(STAY / STEP)), max(1, int(CALM / STEP))
    moved = np.cumsum(np.r_[np.zeros((1, gh, gw), np.float32), cell], axis=0)  # 每一小格到第 k 次比较为止变过几次
    score = np.zeros(n)
    for i in range(1, n - stay):
        new = np.abs(fs[max(0, i - hist):i] - fs[i]).min(axis=0) > DIFF   # 跟前 HISTORY 秒每一帧都不一样
        kept = np.abs(fs[i + stay] - fs[i]) <= DIFF                        # 而且 STAY 秒后还在
        calm = up((moved[i - 1] - moved[max(0, i - 1 - calm_n)]) == 0)      # 出现在原本安静的地方
        m = (new & kept & calm & ~up(hot[i])).astype(np.uint8)
        _, _, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
        score[i] = sum(int(a) for a in st[1:, cv2.CC_STAT_AREA] if a >= MIN_BLOB)
    return Visual(ts, score, motion, fs[:, ::LOOK, ::LOOK].copy())
