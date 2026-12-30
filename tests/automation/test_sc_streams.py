from cyber_worker.automation.io import sc_streams


def test_open_capture_streams_are_stopped_before_the_interpreter_shuts_down(monkeypatch):
    """退出时还开着的抓屏流都先停掉（不然解释器收尾时再来一帧会崩）；自己停过的不再停。"""
    monkeypatch.setattr(sc_streams, "SETTLE", 0)
    stopped = []

    class Stream:
        def __init__(self, name):
            self.name = name

        def stop(self):
            stopped.append(self.name)
            sc_streams.untrack(self)

    a, b = Stream("a"), Stream("b")
    sc_streams.track(a)
    sc_streams.track(b)
    b.stop()
    sc_streams.stop_all()
    assert stopped == ["b", "a"]
    sc_streams.stop_all()
    assert stopped == ["b", "a"]
