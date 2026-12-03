"""按格子号拖（drag_look 的 from_cell / to_cell）。"""
def test_drag_by_cell_numbers_goes_centre_to_centre():
    """按格子号拖：格子由程序数，从第 4 格中心拖到第 5 格中心。"""
    import numpy as np

    from cyber_worker.flow.agent.tools import drag_cells as dc

    class D:
        def __init__(self):
            self.events = []

        def geometry(self):
            from types import SimpleNamespace
            return SimpleNamespace(x=0, y=0, width=300, height=300, scale=1.0)

        def capture(self):
            return np.zeros((300, 300, 3), np.uint8)

        def elements(self):
            return []

        def mouse_event(self, kind, x, y, button="left"):
            self.events.append((kind, round(x), round(y)))

    class Rt:
        locate = object()
        _after, _flashes = {}, {}

        def _look_area(self, png, look, within):
            return (0.0, 0.0, 1.0, 1.0)

        def _begin(self, run, name, think, kind=""):
            from types import SimpleNamespace
            return SimpleNamespace(name=name, failed=False, think="", hit=False, drag=None)

        def _mark(self, step, screen, box):
            return 0.0

        def _sleep(self, s):
            pass

        def _touch(self):
            pass

        def _settled(self, driver, seen):
            return False

    cells = [(c * 100, r * 100, c * 100 + 98, r * 100 + 98) for r in range(3) for c in range(3)]
    old = dc.find_tiles
    dc.find_tiles = lambda part: cells
    try:
        from types import SimpleNamespace
        d = SimpleNamespace(args={"look": "拼图", "from_cell": 4, "to_cell": 5}, think="")
        drv = D()
        out = dc.drag_cells(Rt(), None, d, drv, (0, 0, 300, 300))
    finally:
        dc.find_tiles = old
    assert drv.events[0] == ("down", 49, 149) and drv.events[-1] == ("up", 149, 149), drv.events
    assert "3 行 3 列" in out and "第 4 格拖到了第 5 格" in out
