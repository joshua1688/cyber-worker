import numpy as np

from cyber_worker.automation.vision.window_watch import WindowWatch


def test_only_changes_in_the_watched_region_count_and_settle_starts_over():
    got = {}

    class Frames:
        def __init__(self, on_frame):
            got["feed"] = on_frame
            self.stopped = False

        def stop(self):
            self.stopped = True

    class Geo:
        handle, scale = 7, 2.0  # 截图像素 = 点 × 2

    ww = WindowWatch(lambda geo, on_frame: Frames(on_frame))
    assert ww.state("k") is None  # 还没盯
    ww.ensure("k", Geo(), (0.0, 0.0, 40.0, 40.0))
    a = np.zeros((200, 200, 3), np.uint8)
    got["feed"](a, 0.0)
    b = a.copy()
    b[150:190, 150:190] = 255  # 点 (75, 75) 一带：不在关心的那块
    got["feed"](b, 0.1)
    assert ww.state("k") is False and not ww.wake.is_set()
    c = b.copy()
    c[10:40, 10:40] = 255  # 点 (5, 5) 一带
    got["feed"](c, 0.2)
    assert ww.state("k") is True and ww.wake.is_set()
    ww.settle("k")
    assert ww.state("k") is False
    ww.keep_only(set())
    assert ww.state("k") is None
