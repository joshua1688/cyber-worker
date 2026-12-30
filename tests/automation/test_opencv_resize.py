"""OpenCV 4.14 / 5.0 的 cv2.resize 在某些尺寸会直接把进程搞崩（段错误，读字缩图时碰上过）。
在子进程里试几个实测会崩的尺寸，崩了就是装上了有问题的 OpenCV 版本。"""

import subprocess
import sys

import pytest

# 实测会崩的（原图高, 宽, 缩成的高, 宽），都是缩到最近的 32 的倍数，跟读字模型找字前缩图一样
SIZES = [(1027, 1031, 1024, 1024), (674, 1766, 672, 1760), (1155, 865, 1152, 864), (1858, 2084, 1856, 2080)]


@pytest.mark.parametrize("h,w,dh,dw", SIZES)
def test_resize_does_not_crash(h, w, dh, dw):
    code = f"import numpy as np, cv2; cv2.resize(np.zeros(({h}, {w}, 3), np.uint8), ({dw}, {dh}))"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=60)
    assert r.returncode == 0, f"cv2.resize {w}×{h} → {dw}×{dh} 把进程搞崩了（{r.returncode}）：换 OpenCV 版本，见 pyproject.toml"
