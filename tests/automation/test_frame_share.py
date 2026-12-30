import numpy as np

from cyber_worker.automation.frame_share import FrameReader, FrameWriter


def test_the_reader_gets_the_latest_frame_exactly_and_waits_for_a_newer_one():
    w = FrameWriter(40, 30)
    try:
        r = FrameReader(w.name, borrowed=False)
        assert r.latest() == (None, 0.0)  # 还没写过
        a = np.random.default_rng(0).integers(0, 255, (30, 40, 3), np.uint8)
        w.write(a)
        got, at = r.latest()
        assert (got == a).all() and at > 0
        w.write(a[::-1])
        newer, at2 = r.newer(at, 0.5)
        assert at2 > at and (newer == a[::-1]).all()
        w.write(np.zeros((50, 60, 3), np.uint8))  # 比留的地方大：只写放得下的
        assert r.latest()[0].shape == (30, 40, 3)
    finally:
        w.close()


def test_the_reader_can_ask_whether_one_region_changed_since_it_last_looked():
    """按区域订阅：分数那块变了才去看，别处（游戏画面在动）不算。"""
    w = FrameWriter(160, 120)
    try:
        r = FrameReader(w.name, borrowed=False)
        a = np.zeros((120, 160, 3), np.uint8)
        w.write(a)
        mark = r.change_mark()
        b = a.copy()
        b[8:40, 8:40] = 255  # 左上那块变了
        w.write(b)
        assert r.changed(mark, [(0.0, 0.0, 50.0, 50.0)])[1]
        assert not r.changed(mark, [(100.0, 80.0, 50.0, 30.0)])[1]
        last = r.change_mark()
        assert r.wait_change(last, [(0.0, 0.0, 50.0, 50.0)], timeout=0.05) is None  # 之后没再变
    finally:
        w.close()
