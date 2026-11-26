"""一句话的音高（基频 F0，fundamental frequency）：短时自相关（autocorrelation）找每一小段的周期，取有声部分的中位数。
说话人分好以后，按每个声音的音高告诉模型多半是男声还是女声，好起「女水电工」「男住户」这种代称。"""
from __future__ import annotations

import numpy as np

FRAME = 0.04     # 每一小段多长（秒）
HOP = 0.02       # 隔多久取一段
SPAN = 4.0       # 一句话最多看前面这么多秒（够算音高，长句不白算）
LOW, HIGH = 70.0, 400.0   # 人说话的基频范围（Hz）
VOICED = 0.5     # 自相关峰值占总能量这么多才算有声（浊音）；清音、噪声没有明显周期
QUIET = 1e-4     # 太安静的段不算（每个采样的平均能量）
MIN_FRAMES = 5   # 有声的段少于这么多：量不出来，给 0


def pitch_of(samples: np.ndarray, rate: int) -> float:
    """这段声音的音高（Hz）；量不出来（太短、太安静、没有有声部分）给 0。"""
    x = np.asarray(samples, np.float32)[:int(SPAN * rate)]
    frame, hop = int(FRAME * rate), int(HOP * rate)
    lo, hi = int(rate / HIGH), int(rate / LOW)
    if len(x) < frame or hi >= frame:
        return 0.0
    found = []
    for i in range(0, len(x) - frame + 1, hop):
        f = x[i:i + frame] - x[i:i + frame].mean()
        if float(f @ f) < QUIET * frame:
            continue
        spec = np.fft.rfft(f, 2 * frame)
        ac = np.fft.irfft(spec * np.conj(spec))[:frame]
        lag = lo + int(np.argmax(ac[lo:hi]))
        if ac[0] > 0 and ac[lag] / ac[0] >= VOICED:
            found.append(rate / lag)
    return round(float(np.median(found)), 1) if len(found) >= MIN_FRAMES else 0.0
