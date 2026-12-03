"""游戏视口：输出大小固定，窗口变大、变小、挪位置都能重新对上。"""
import cv2
import numpy as np
import pytest

from cyber_worker.game import env, viewport


def _scene(t: int) -> np.ndarray:
    """一块游戏画面：固定的地面、分数、远景，加一个从右往左走的东西（t 越大越靠左）。"""
    rng = np.random.default_rng(1)
    g = np.full((300, 800, 3), 30, np.uint8)
    for _ in range(25):
        x, y = rng.integers(0, 800), rng.integers(0, 200)
        cv2.circle(g, (int(x), int(y)), int(rng.integers(5, 25)), tuple(int(v) for v in rng.integers(60, 200, 3)), -1)
    g[260:263] = 220
    cv2.putText(g, "HI 18444 00051", (520, 40), cv2.FONT_HERSHEY_SIMPLEX, 1, (200, 200, 200), 2)
    g[200:260, 60:110] = 200  # 我
    x = 700 - 7 * t
    g[215:260, x:x + 30] = 180  # 迎面来的
    return g


def _window(size, at, k, t=0):
    """整窗画面：size = (宽, 高)，游戏画面放大 k 倍放在 at。"""
    w, h = size
    win = np.full((h, w, 3), 245, np.uint8)
    win[:40] = 200  # 地址栏
    g = cv2.resize(_scene(t), None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    win[at[1]:at[1] + g.shape[0], at[0]:at[0] + g.shape[1]] = g
    return win, (at[0], at[1], at[0] + g.shape[1], at[1] + g.shape[0])


@pytest.mark.parametrize(("size", "at", "k"), [((1700, 900), (150, 120), 1.6), ((700, 500), (40, 90), 0.75),
                                               ((1000, 600), (60, 200), 1.0)])
def test_relocate_finds_the_game_after_the_window_changed(size, at, k):
    before, box = _window((1000, 600), (100, 100), 1.0)
    after, want = _window(size, at, k, t=6)  # 变的这会儿迎面的东西也走了一段
    got, score = viewport.relocate(before, box, after)
    assert got is not None and score > viewport.MATCH_MIN
    assert all(abs(a - b) <= 3 for a, b in zip(got, want, strict=True)), (got, want)


def test_relocate_gives_up_on_a_blank_window():
    before, box = _window((1000, 600), (100, 100), 1.0)
    got, _ = viewport.relocate(before, box, np.full((600, 1000, 3), 245, np.uint8))
    assert got is None


def test_output_size_is_capped_and_box_scales_when_not_found():
    assert viewport.out_size((0, 0, 1872, 629), 960) == (960, 323)
    assert viewport.out_size((0, 0, 400, 300), 960) == (400, 300)
    assert viewport.out_size((0, 0, 400, 300), None) == (400, 300)
    assert viewport.scaled_box((100, 50, 500, 250), (1000, 500), (2000, 1000)) == (200, 100, 1000, 500)


class _Src:
    """假的整窗画面：frame 换成什么就交什么。"""

    def __init__(self, frame):
        self.frame, self.t = frame, 0.0

    def latest(self):
        self.t += 1
        return self.frame, self.t

    def newer(self, than, timeout=1.0):
        return self.latest()

    def stop(self):
        pass


def test_viewport_keeps_its_output_size_and_follows_a_resize(monkeypatch):
    first, box = _window((1000, 600), (100, 100), 1.0)
    src = _Src(first)
    monkeypatch.setattr(env, "stream", lambda win, fps=60, rect=None: src)
    monkeypatch.setattr(env, "shared", lambda: src)  # 当成工作室分过来的：不用重开推流
    clock = [0.0]
    monkeypatch.setattr(viewport.time, "monotonic", lambda: clock[0])
    size = [(1000, 600)]
    told = []
    v = viewport.Viewport(object(), box, max_side=400, window_size=lambda: size[0], say=told.append)
    f, _ = v.latest()
    assert (f.shape[1], f.shape[0]) == v.size == (400, 150)
    clock[0] = 1.0
    v.latest()  # 记下变之前的样子
    bigger, want = _window((1700, 900), (150, 120), 1.6, t=4)
    src.frame, size[0] = bigger, (1700, 900)
    clock[0] = 2.0
    f, _ = v.latest()  # 看到窗口变了：先按比例换算着交
    assert (f.shape[1], f.shape[0]) == (400, 150) and v.changes == 0
    v.holding = True  # 控制器正在量东西：不换
    clock[0] = 3.0
    v.latest()
    assert v.changes == 0
    v.holding = False
    clock[0] = 4.0
    f, _ = v.latest()
    assert v.changes == 1 and all(abs(a - b) <= 3 for a, b in zip(v.box, want, strict=True)), (v.box, want)
    assert (f.shape[1], f.shape[0]) == (400, 150)
    assert told and "游戏区域换成" in told[0]
    x, y = v.to_window(0, 0)
    assert (round(x), round(y)) == v.box[:2]
