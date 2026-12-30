import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")


def test_display_size_follows_screen_ratio():
    from cyber_worker.automation.io.mac_live import display_size

    assert display_size(1920, 1080) == (1920, 1080)  # 16:9
    assert display_size(1440, 900) == (1920, 1200)  # 16:10 MacBook
    assert display_size(3840, 2160) == (1920, 1080)  # 4K：大小不跟分辨率涨
    assert display_size(1024, 768) == (1920, 1440)  # 4:3
    assert display_size(3440, 1440) == (2560, 1080)  # 带鱼屏：最宽到 2560
    assert display_size(5000, 500) == (2560, 1080)  # 再宽也有上限
    assert display_size(0, 0) == (1920, 1080)  # 读不到屏幕：照旧 16:9
