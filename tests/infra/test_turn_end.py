"""听语气判断说完没有：频谱的形状和补齐。"""
import numpy as np

from cyber_worker.infra.speech.turn_end import RATE, log_mel


def test_the_spectrum_covers_the_last_eight_seconds():
    tone = np.sin(np.arange(RATE) / RATE * 2 * np.pi * 440).astype(np.float32)
    got = log_mel(tone)
    assert got.shape == (80, 800) and got.dtype == np.float32
    assert got[:, 720:].max() > got[:, :690].max() + 1  # 声音靠右，前面是补的静音
    assert np.array_equal(log_mel(np.concatenate([np.ones(RATE, np.float32), np.tile(tone, 8)])), log_mel(np.tile(tone, 8)))
