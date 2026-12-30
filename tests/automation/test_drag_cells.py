"""按格子号拖（drag_look 的 from_cell / to_cell）。"""
def _fakes():
    import numpy as np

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

    return D, Rt


def _cells():
    return [(c * 100, r * 100, c * 100 + 98, r * 100 + 98) for r in range(3) for c in range(3)]


def _drag(monkeypatch, run, frm, to):
    from types import SimpleNamespace

    from cyber_worker.automation.agent.tools import drag_cells as dc
    D, Rt = _fakes()
    monkeypatch.setattr(dc, "find_tiles", lambda part: _cells())
    drv = D()
    out = dc.drag_cells(Rt(), run, SimpleNamespace(args={"look": "拼图", "from_cell": frm, "to_cell": to}, think=""),
                        drv, (0, 0, 300, 300))
    return drv, out


def test_drag_by_cell_numbers_goes_centre_to_centre(monkeypatch):
    """按格子号拖：格子由程序数，从第 4 格中心拖到第 5 格中心。"""
    drv, out = _drag(monkeypatch, None, 4, 5)
    assert drv.events[0] == ("down", 49, 149) and drv.events[-1] == ("up", 149, 149), drv.events
    assert "3 行 3 列" in out and "第 4 格拖到了第 5 格" in out


def _board(perm: list[int]):
    """一张平滑的图切成 3×3（格子 98 像素、缝 2 像素），第 k 格放原图第 perm[k] 块。"""
    import cv2
    import numpy as np
    rng = np.random.default_rng(7)
    base = cv2.normalize(cv2.GaussianBlur(rng.integers(0, 255, (294, 294, 3)).astype(np.uint8), (0, 0), 10),
                         None, 0, 255, cv2.NORM_MINMAX)
    img = np.full((300, 300, 3), 240, np.uint8)
    for k, (x0, y0, x1, y1) in enumerate(_cells()):
        pr, pc = divmod(perm[k], 3)
        img[y0:y1, x0:x1] = base[pr * 98:(pr + 1) * 98, pc * 98:(pc + 1) * 98]
    return img


def _swapped(*pairs):
    perm = list(range(9))
    for i, j in pairs:
        perm[i - 1], perm[j - 1] = perm[j - 1], perm[i - 1]
    return perm


def test_jigsaw_works_out_where_every_tile_belongs():
    """拼图还原：比每两块之间的接缝，算出每块原本该在哪（换了两块、换了好几块都行）；没打乱的、乱成一片的交回模型。"""
    import numpy as np

    from cyber_worker.automation.vision import jigsaw
    for pairs in (((2, 8),), ((1, 9),), ((4, 5),), ((1, 5), (3, 7))):
        perm = _swapped(*pairs)
        assert jigsaw.arrange(_board(perm), _cells()) == [perm.index(p) for p in range(9)], pairs
    assert jigsaw.swapped_pair(_board(_swapped((2, 8))), _cells()) == (2, 8)
    assert jigsaw.arrange(_board(list(range(9))), _cells()) is None  # 没打乱
    noise = np.random.default_rng(1).integers(0, 255, (300, 300, 3)).astype(np.uint8)
    assert jigsaw.arrange(noise, _cells()) is None


def test_drag_look_restore_drags_tiles_until_the_picture_is_whole(monkeypatch):
    """drag_look restore: true：不写格子号，程序算出每块该在哪，一块块拖（拖一块就是两块对调），拖完重新看，拼好为止。"""
    from types import SimpleNamespace

    from cyber_worker.automation.agent.tools import drag_cells as dc
    D, Rt = _fakes()
    monkeypatch.setattr(dc, "find_tiles", lambda part: _cells())
    drv = D()
    perm = _swapped((1, 5), (3, 7))
    drv.capture = lambda: _board(perm)
    held = []

    def mouse(kind, x, y, button="left"):
        drv.events.append((kind, round(x), round(y)))
        if kind == "down":
            held.append(int(y // 100) * 3 + int(x // 100))
        elif kind == "up":
            i, j = held.pop(), int(y // 100) * 3 + int(x // 100)
            perm[i], perm[j] = perm[j], perm[i]
    drv.mouse_event = mouse
    out = dc.drag_cells(Rt(), None, SimpleNamespace(args={"look": "拼图", "restore": True}, think=""), drv,
                        (0, 0, 300, 300))
    assert perm == list(range(9)), (perm, out)
    assert out.count("拖到了") == 2 and "按接缝算出每块该在哪" in out
