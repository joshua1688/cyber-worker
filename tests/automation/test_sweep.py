"""按看到的滑（sweep_look）：滑一遍截图、挑最对的、细挑、停在那里松手。"""

from __future__ import annotations

from types import SimpleNamespace as NS

import cv2
import numpy as np

from cyber_worker.automation.live import LiveRunner, Run
from cyber_worker.automation.vision import sweep

SCREEN = (0.0, 0.0, 1920.0, 1080.0)


class _RotatePage:
    """假的转图题：滑块在 x=100，滑轨到 x=500；按住往右拖多少，图就从 start 度转多少（拖满一条转一圈）。"""

    def __init__(self, start: float, follows: bool = True):
        self.start, self.follows = start, follows
        self.hand: float | None = None
        self.events: list = []
        self.seen: list[float] = []  # 每次截图时图转到了几度

    def angle(self) -> float:
        d = 0.0 if self.hand is None or not self.follows else max(0.0, min(400.0, self.hand - 100))
        return (self.start + d / 400 * 360) % 360

    def capture(self) -> np.ndarray:
        img = np.full((400, 600, 3), 230, np.uint8)
        pic = np.full((120, 120, 3), 230, np.uint8)
        cv2.rectangle(pic, (35, 20), (85, 100), (40, 40, 160), -1)  # 一个立着的长方块 + 头上一个圆：正着时圆在上
        cv2.circle(pic, (60, 22), 14, (20, 160, 20), -1)
        m = cv2.getRotationMatrix2D((60, 60), -self.angle(), 1.0)
        img[40:160, 240:360] = cv2.warpAffine(pic, m, (120, 120), borderValue=(230, 230, 230))
        self.seen.append(self.angle())
        return img

    def mouse(self, kind: str, x: float, y: float) -> None:
        self.events.append((kind, round(x)))
        self.hand = None if kind == "up" else x if kind == "drag" else self.hand if self.hand is not None else x

    def driver(self):
        return NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0), capture=self.capture,
                  elements=lambda: [("e1", "验证")], mouse_event=self.mouse, rect=lambda ref: None)


def _runner(page: _RotatePage) -> LiveRunner:
    r = LiveRunner(None, sleep=lambda s: None)
    # 模型框的：滑块（x≈100）、滑轨最右端（x≈500）、那张图
    r.locate_many = lambda png, names: [(90 / 600, 0.8, 110 / 600, 0.86), (490 / 600, 0.8, 510 / 600, 0.86),
                                        (240 / 600, 0.1, 360 / 600, 0.4)]
    # 假模型：看拼图里每一格那个绿圆在哪，挑圆最靠正上方的（正着时圆在上）
    r.pick_frame = lambda png, want, n, skip=None: _best(_tilts(png, n), skip)
    return r


def _tilts(png: bytes, n: int) -> list[float]:
    """拼图里每一格的图离正着差几度：绿圆中心相对格子中心的方向，正上方是 0。"""
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    cols = int(np.ceil(np.sqrt(n)))
    rows = int(np.ceil(n / cols))
    th, tw = (img.shape[0] - sweep.GAP) // rows - sweep.GAP, (img.shape[1] - sweep.GAP) // cols - sweep.GAP
    out = []
    for i in range(n):
        r, q = divmod(i, cols)
        y, x = sweep.GAP + r * (th + sweep.GAP), sweep.GAP + q * (tw + sweep.GAP)
        tile = img[y:y + th, x:x + tw].astype(int)
        ys, xs = np.nonzero((tile[..., 1] > 110) & (tile[..., 0] < 90) & (tile[..., 2] < 90))
        if len(xs) < 5:
            out.append(180.0)
            continue
        dx, dy = xs.mean() - tw / 2, ys.mean() - th / 2
        out.append(abs(float(np.degrees(np.arctan2(dx, -dy)))))
    return out


def _best(tilts: list[float], skip=None) -> int:
    order = np.argsort(tilts)
    return next(1 + int(i) for i in order if 1 + int(i) not in (skip or []))


def _off(a: float) -> float:
    return min(a, 360 - a)


def test_sweep_look_slides_through_picks_the_upright_one_refines_and_lets_go_there():
    page = _RotatePage(start=137)
    said = _runner(page)._sweep_look(Run("r1", "转正"), NS(tool="sweep_look", think="", args={
        "look": "滑块", "to_look": "滑轨最右端", "watch": "圆形图片", "want": "图片转正"}), page.driver(), SCREEN)
    kinds = [k for k, _ in page.events]
    assert kinds[0] == "down" and kinds[-1] == "up" and kinds.count("up") == 1
    released_at = page.events[-1][1]
    final = (137 + (released_at - 100) / 400 * 360) % 360
    assert _off(final) <= 4, (said, final)                      # 细挑以后差不到 4 度（粗挑一格 15 度）
    assert "松手" in said


def test_sweep_look_lets_go_and_says_so_when_the_picture_does_not_change():
    page = _RotatePage(start=90, follows=False)
    said = _runner(page)._sweep_look(Run("r1", "转正"), NS(tool="sweep_look", think="", args={
        "look": "滑块", "to_look": "滑轨最右端", "watch": "圆形图片", "want": "图片转正"}), page.driver(), SCREEN)
    assert "一直没变" in said and page.events[-1][0] == "up"


def test_fine_positions_stay_on_the_track_and_bracket_the_rough_pick():
    assert sweep.coarse()[0] == 0 and sweep.coarse()[-1] == 1 and len(sweep.coarse()) == sweep.COARSE + 1
    near = sweep.fine(0.5)
    assert min(near) < 0.5 < max(near) and len(near) == sweep.FINE + 1
    assert all(0 <= p <= 1 for p in sweep.fine(0.0)) and all(0 <= p <= 1 for p in sweep.fine(1.0))


def test_distinct_drops_frames_that_stopped_changing_and_sheet_numbers_every_tile():
    a, b = np.zeros((50, 80, 3), np.uint8), np.full((50, 80, 3), 200, np.uint8)
    assert sweep.distinct([a, b, b.copy(), a]) == [0, 1, 3]
    out = sweep.sheet([a, b, a, b, a], guides=True)
    assert out.shape[0] > 0 and out.shape[1] >= 3 * sweep.TILE


def test_sweep_look_looks_again_before_letting_go_and_repicks_when_the_first_pick_was_upside_down():
    """松手就是交答案：滑到挑中的位置先放大看一眼；倒着的（挑反了）不松手，排除它重挑，停在正的那张才松手。"""
    page = _RotatePage(start=60)
    r = _runner(page)
    fooled = {"first": True}

    def pick(png, want, n, skip=None):
        tilts = _tilts(png, n)
        if fooled["first"]:  # 第一次挑了倒着的那张
            fooled["first"] = False
            return 1 + int(np.argmax(tilts))
        return _best(tilts, skip)
    r.pick_frame = pick
    r.check_frame = lambda png, want: _off(page.angle()) <= 10
    said = r._sweep_look(Run("r1", "转正"), NS(tool="sweep_look", think="", args={
        "look": "滑块", "to_look": "滑轨最右端", "watch": "圆形图片", "want": "图片转正"}), page.driver(), SCREEN)
    assert [k for k, _ in page.events].count("up") == 1
    final = (60 + (page.events[-1][1] - 100) / 400 * 360) % 360
    assert _off(final) <= 4, (said, final)


def test_sweep_look_still_hands_in_the_best_pick_when_every_one_looks_wrong_up_close():
    """放大看都说不对：照样停在最像的那张交（交错了会换题），话里说交的是最像的。"""
    page = _RotatePage(start=60)
    r = _runner(page)
    r.check_frame = lambda png, want: False
    said = r._sweep_look(Run("r1", "转正"), NS(tool="sweep_look", think="", args={
        "look": "滑块", "to_look": "滑轨最右端", "watch": "圆形图片", "want": "图片转正"}), page.driver(), SCREEN)
    final = (60 + max(0, min(400, page.events[-1][1] - 100)) / 400 * 360) % 360
    assert "交的是最像的" in said and page.events[-1][0] == "up" and _off(final) <= 4, (said, final)


def test_sweep_look_measures_the_whole_track_when_the_end_was_recognised_on_the_handle_itself():
    """滑块上印着「→」，终点认成了滑块自己：照样量出整条滑轨，转正，报的位置不超过 100%。"""
    page = _RotatePage(start=100)
    r = _runner(page)
    r.locate_many = lambda png, names: [(90 / 600, 0.8, 110 / 600, 0.86), (95 / 600, 0.8, 108 / 600, 0.86),
                                        (240 / 600, 0.1, 360 / 600, 0.4)]
    said = r._sweep_look(Run("r1", "转正"), NS(tool="sweep_look", think="", args={
        "look": "滑块", "to_look": "→", "watch": "圆形图片", "want": "图片转正"}), page.driver(), SCREEN)
    final = (100 + max(0, min(400, page.events[-1][1] - 100)) / 400 * 360) % 360
    pct = int(said.split("停在滑轨 ")[1].split("%")[0])
    assert _off(final) <= 4 and 0 <= pct <= 100, (said, final)


def test_sweep_look_finds_where_the_track_really_ends_when_the_recognised_end_is_short():
    """认出的终点只到滑轨一半（x≈300）：先量出滑块真正顶到头的地方，再在整条滑轨上滑，照样停在正的位置。"""
    page = _RotatePage(start=100)  # 要转 260°，只滑到一半（180°）是转不正的
    r = _runner(page)
    r.locate_many = lambda png, names: [(90 / 600, 0.8, 110 / 600, 0.86), (290 / 600, 0.8, 310 / 600, 0.86),
                                        (240 / 600, 0.1, 360 / 600, 0.4)]
    said = r._sweep_look(Run("r1", "转正"), NS(tool="sweep_look", think="", args={
        "look": "滑块", "to_look": "滑轨最右端", "watch": "圆形图片", "want": "图片转正"}), page.driver(), SCREEN)
    final = (100 + max(0, min(400, page.events[-1][1] - 100)) / 400 * 360) % 360
    assert _off(final) <= 4, (said, final)


def test_sweep_look_never_draws_the_hand_past_where_the_handle_stopped():
    """往外量滑轨时手会越过尽头，但直播窗里画的手（glide）不出滑轨。"""
    page = _RotatePage(start=100)
    r = _runner(page)
    ends: list[float] = []
    real = r._glide
    r._glide = lambda step, screen, hand, to: (ends.append(to[0]), real(step, screen, hand, to))  # type: ignore[method-assign]
    r._sweep_look(Run("r1", "转正"), NS(tool="sweep_look", think="", args={
        "look": "滑块", "to_look": "滑轨最右端", "watch": "圆形图片", "want": "图片转正"}), page.driver(), SCREEN)
    assert max(ends) <= 500 + 400 * 0.05 and max(x for k, x in page.events) > 500


def _smooth(seed: int, blur: float, size: int):
    rng = np.random.default_rng(seed)
    return cv2.normalize(cv2.GaussianBlur(rng.integers(0, 255, (size, size, 3)).astype(np.uint8), (0, 0), blur),
                         None, 0, 255, cv2.NORM_MINMAX)


def _rings(base, a: float, still: bool = False):
    """双环转正：里圈、外圈往相反方向各转了 a 度，滑块每格让两圈各转回 7.5 度（still：只有里圈转，每格 15 度）。"""
    yy, xx = np.mgrid[:200, :200]
    d = np.hypot(xx - 100, yy - 100)

    def turn(deg):
        return cv2.warpAffine(base, cv2.getRotationMatrix2D((100, 100), deg, 1), (200, 200))

    def frame(inner):
        img = np.where((d < 62)[..., None], turn(inner), base if still else turn(-inner))
        img[d >= 100] = 255
        cv2.circle(img, (100, 100), 62, (255, 255, 255), 3)  # 接缝上的描边
        return img
    step = 15 if still else 7.5
    return [frame(a - np.sign(a) * step * t) for t in range(25)]


def test_coherence_finds_where_the_moving_parts_join_up_whatever_their_shape():
    """几部分各动各的画面：转的（两圈各转、只转里圈）、平移的（下半条左右滑）都量得出对上的那一点；
    整张一起转、只变亮度的没有各动各的几部分，交回模型。"""
    from cyber_worker.automation.vision import coherence
    base = _smooth(24, 10, 200)
    assert abs(coherence.fit_zero(_rings(base, 70)) - 70 / 7.5) < 1  # 两圈各转
    assert abs(coherence.fit_zero(_rings(base, 150)) - 150 / 7.5) < 1
    assert abs(coherence.fit_zero(_rings(base, 70, still=True)) - 70 / 15) < 1  # 只转里圈
    wide = _smooth(21, 8, 400)

    def strip(dx):
        img = wide[100:300, 100:300].copy()
        img[100:] = wide[200:300, 100 + dx:300 + dx]
        return img
    ts = [0, 1, 2, 3, 5, 6, 8, 9, 10, 12, 14, 15, 16, 20]  # 到头那几张一样被去掉了：按滑轨位置算
    zero = coherence.fit_zero([strip(-30 + (t - 12) * 5) for t in ts], at=ts)
    assert zero is not None and abs(zero - 18) < 1
    assert coherence.fit_zero([cv2.warpAffine(base, cv2.getRotationMatrix2D((100, 100), t * 15, 1), (200, 200))
                               for t in range(25)]) is None
    assert coherence.fit_zero([np.clip(base.astype(int) + t * 6 - 70, 0, 255).astype(np.uint8)
                               for t in range(25)]) is None
