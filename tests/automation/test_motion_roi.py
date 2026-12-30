"""录屏、小窗里放视频：只看一直在变的那一块。"""
import io

import numpy as np
from PIL import Image

from cyber_worker.automation.vision import motion_roi


def _pairs(moving, n=12):
    rng = np.random.default_rng(1)
    still = rng.integers(0, 255, (180, 320, 3), np.uint8)
    out = []
    for _ in range(n):
        a, b = still.copy(), still.copy()
        x, y, w, h = moving
        for img in (a, b):
            img[y:y + h, x:x + w] = rng.integers(0, 255, (h, w, 3), np.uint8)
        out.append((a, b))
    return out


def test_only_the_changing_part_of_a_screen_recording_is_kept():
    x, y, w, h = motion_roi.region(_pairs((120, 30, 80, 90)))
    assert abs(x - 120 / 320) < 0.03 and abs(y - 30 / 180) < 0.04 and abs(w - 0.25) < 0.05 and abs(h - 0.5) < 0.07


def test_normal_videos_and_blinking_cursors_have_no_region():
    assert motion_roi.region(_pairs((0, 0, 320, 180))) is None   # 整幅都在变
    assert motion_roi.region(_pairs((10, 10, 6, 6))) is None     # 光标、时钟
    assert motion_roi.region(_pairs((0, 0, 1, 1))[:2]) is None   # 太短


def test_crop_keeps_a_margin_and_stays_inside():
    buf = io.BytesIO()
    Image.new("RGB", (400, 200)).save(buf, "JPEG")
    got = Image.open(io.BytesIO(motion_roi.crop_bytes(buf.getvalue(), (0.5, 0.0, 0.5, 0.5))))
    assert got.size == (400 - 176, 112)
    assert motion_roi.crop_bytes(b"x", None) == b"x"
    assert motion_roi.parse("0.1,0.2,0.3,0.4") == (0.1, 0.2, 0.3, 0.4) and motion_roi.parse(None) is None
