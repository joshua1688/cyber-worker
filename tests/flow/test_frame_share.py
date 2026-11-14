import numpy as np

from cyber_worker.flow.frame_share import FrameReader, FrameWriter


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
