"""macOS 的特效窗口坐标换算、音效排队（只测和平台无关的部分，任何系统上都能跑）。"""

import queue

import numpy as np

from cyber_worker.automation.io.mac_overlay import cocoa_frame
from cyber_worker.automation.io.mac_sound import _feed
from cyber_worker.automation.io.sounds import Mixer


def test_sprite_in_pixels_becomes_a_cocoa_frame_in_points_from_the_bottom():
    # Retina（2 倍）：左上角 (200, 100) 像素、60×40 像素的图 → 点；主屏高 900 点，原点在左下角
    assert cocoa_frame(200, 100, 60, 40, 2.0, 900.0) == (100.0, 900 - 70.0, 30.0, 20.0)
    assert cocoa_frame(0, 0, 10, 10, 1.0, 900.0) == (0.0, 890.0, 10.0, 10.0)  # 贴着屏幕顶边


def test_queued_sounds_reach_the_mixer_and_the_close_signal_is_skipped():
    q, m = queue.Queue(), Mixer(volume=1.0)
    q.put((np.full(100, 0.1), 0.0))
    q.put(None)  # close() 的叫醒信号
    q.put((np.full(100, 0.1), 0.0))
    _feed(q, m)
    assert q.empty() and m.active
    assert abs(m.mix(10).astype(float)[0] / 32767 - 0.2) < 0.02  # 两个声音叠在一起
