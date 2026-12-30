"""截图效果：框住、快门按什么顺序出，直播和录像拿到的是不是画面上的位置，周围有没有被动到。"""
from types import SimpleNamespace

import numpy as np

from cyber_worker.automation.agent.shot_cue import FRAME_MIN, ShotCue
from cyber_worker.automation.broadcast import shot_frame
from cyber_worker.automation.broadcast.cursor import CursorTrack, draw
from cyber_worker.automation.io.sounds import bank, cues


def _cue(screen=(0, 0, 1000, 500)):
    out = []
    geo = SimpleNamespace(x=100, y=50, width=500, height=400, scale=1.0)
    cue = ShotCue(SimpleNamespace(screen=screen), lambda run, kind, info, at=None: out.append((kind, info, at)),
                  SimpleNamespace(geometry=lambda: geo))
    return cue, out


def test_cue_places_box_on_live_screen_and_holds_the_frame():
    cue, out = _cue()
    cue.frame((0.0, 0.0, 1.0, 0.5))
    began = cue.since
    cue.shutter((0.0, 0.0, 1.0, 0.5))
    assert [k for k, _, _ in out] == ["frame", "shutter"]
    assert out[0][1]["box"] == [0.1, 0.1, 0.6, 0.5]
    assert out[1][2] >= began + FRAME_MIN


def test_cue_cancel_and_no_live_screen():
    cue, out = _cue()
    cue.frame((0, 0, 1, 1))
    cue.cancel()
    assert out[-1][:2] == ("frame", {})
    cue, out = _cue(screen=None)
    cue.frame((0, 0, 1, 1))
    cue.shutter((0, 0, 1, 1))
    cue.cancel()
    assert out == []


def test_track_flashes_and_sounds_at_the_same_moment():
    ops: list[dict] = []
    track = CursorTrack(lambda: [], ops=lambda: list(ops))
    track.tick(10.0)
    ops.append({"n": 1, "kind": "frame", "t": 10.0, "box": [0.2, 0.2, 0.5, 0.6]})
    state, sounds = track.tick(10.0)
    assert state is not None and state["shot"]["shot"] is None and not sounds
    ops.append({"n": 2, "kind": "shutter", "t": 11.2, "box": [0.2, 0.2, 0.5, 0.6]})
    state, sounds = track.tick(10.3)
    assert state["shot"]["shot"] is None and [at for at, _ in sounds] == [11.2]
    assert track.tick(11.3)[0]["shot"]["shot"] == 0.1
    after = track.tick(20.0)[0]
    assert after is None or after.get("shot") is None  # 光标还在，截图的效果收了
    ops.append({"n": 3, "kind": "frame", "t": 21.0, "box": [0.2, 0.2, 0.5, 0.6]})
    assert track.tick(21.0)[0]
    ops.append({"n": 4, "kind": "frame", "t": 21.5})
    after = track.tick(21.5)[0]
    assert after is None or after.get("shot") is None


def test_drawn_frame_leaves_the_rest_alone():
    img = np.full((540, 960, 3), 200, np.uint8)
    base = {"box": [0.3, 0.3, 0.6, 0.7], "screens": 0, "n": 7}
    out = draw(img.copy(), {"shot": {**base, "t": 1.0, "shot": None}})
    changed = np.abs(out.astype(int) - img).max(2) > 0
    assert changed.any() and not changed[230:310, 340:520].any() and not changed[:120].any() and not changed[:, 700:].any()
    late = draw(img.copy(), {"shot": {**base, "t": 3.0, "shot": 1.5}})
    assert (np.abs(late.astype(int) - img).max(2) > 0)[:, 780:].any() and (late[270, 430] == 200).all()


def test_outline_is_even_and_two_beams_are_opposite():
    pts, total = shot_frame.outline(10, 20, 300, 100, 14, 400)
    steps = np.hypot(*(np.roll(pts, -1, axis=0) - pts).T)
    assert abs(steps - total / 400).max() < 0.05
    bright, which = shot_frame.beams(400, 0.7)
    assert set(which[bright > 0.5]) == {0, 1} and np.allclose(bright, np.roll(bright, 200))


def test_shutter_sound():
    assert cues("shutter", {}) == [("shutter", 0.0)] and not cues("frame", {})
    assert 0.2 < len(bank()["shutter"][0]) / 44100 < 0.6


def test_the_cursor_goes_to_the_corner_and_pulls_the_box_open():
    from cyber_worker.automation.broadcast import shot_frame
    from cyber_worker.automation.broadcast.cursor import CursorTrack
    ops: list[dict] = []
    track = CursorTrack(lambda: [], ops=lambda: ops)
    track.tick(10.0)
    ops.append({"n": 1, "kind": "frame", "box": [0.2, 0.3, 0.6, 0.7], "t": 10.0})
    track.tick(10.0)
    at = lambda t: (round(track._pos(10.0 + t)["x"], 3), round(track._pos(10.0 + t)["y"], 3))  # noqa: E731
    assert at(shot_frame.REACH) == (0.2, 0.3) and at(shot_frame.REACH + shot_frame.GROW) == (0.6, 0.7)
    half = track.shot.state(10.0 + shot_frame.REACH + shot_frame.GROW / 2)
    x, y, w, h = shot_frame.grown((0.2, 0.3, 0.4, 0.4), half["t"], 1.0)
    got = at(shot_frame.REACH + shot_frame.GROW / 2)
    assert abs(got[0] - x - w) < 0.01 and abs(got[1] - y - h) < 0.01  # 光标就在框的右下角
    assert track.shot.state(10.2)["t"] < 0  # 光标还没到：框不出来


def test_after_the_pull_the_next_move_starts_from_the_corner():
    from cyber_worker.automation.live import LiveRunner, Run
    r = LiveRunner(None, sleep=lambda s: None, motion=lambda: True)
    run = Run("r1", "截长图")
    run.screen = (100.0, 50.0, 1000.0, 500.0)
    step = r._begin(run, "截图", "")
    r._mark(step, run.screen, (300.0, 200.0, 100.0, 40.0))  # 拉框以前光标停在这
    r._op(run, "frame", {"box": [0.2, 0.3, 0.6, 0.7], "screens": 0.0})
    assert run.ops[-1]["glide"] is True
    r._go_to(run, (300.0, 200.0, 100.0, 40.0))  # 滚动又要回到那里
    assert step.glide is not None and [round(v, 3) for v in step.glide[0][:2]] == [0.6, 0.7]
    r._op(run, "frame", {"box": [0.2, 0.3, 0.6, 0.7], "screens": 1.5})  # 只是报截了几屏：光标没动
    assert [round(v / 100, 1) for v in r._glider.pos] == [2.5, 1.7]


def test_the_system_arrow_pulls_along_the_same_path():
    ops: list[dict] = []
    track = CursorTrack(lambda: [], motion=lambda: False, ops=lambda: ops)
    track.tick(10.0)
    ops.append({"n": 1, "kind": "frame", "box": [0.2, 0.3, 0.6, 0.7], "t": 10.0})
    track.tick(10.0)
    corner = track.tick(10.0 + shot_frame.REACH)[0]["arrow"]
    assert (round(corner["x"], 3), round(corner["y"], 3)) == (0.2, 0.3)
    end = track.tick(12.0)[0]
    assert "dart" not in end and (round(end["arrow"]["x"], 3), round(end["arrow"]["y"], 3)) == (0.6, 0.7)


def test_a_long_shot_flies_the_whole_picture_to_the_corner(tmp_path):
    import cv2
    H, W = 1080, 1920
    long = np.zeros((2000, 400, 3), np.uint8)
    long[:1000], long[1000:] = (0, 0, 255), (255, 0, 0)  # 上半截红、下半截蓝（BGR）
    cv2.imwrite(str(tmp_path / "a.png"), long)
    box = [0.2, 0.3, 0.2 + 400 / W, 0.3 + 400 / H]
    ops: list[dict] = []
    track = CursorTrack(lambda: [], ops=lambda: ops, pics=tmp_path)
    track.tick(10.0)
    ops.append({"n": 1, "kind": "frame", "box": box, "t": 10.0})
    track.tick(10.0)
    ops.append({"n": 2, "kind": "shutter", "box": box, "t": 13.0, "pic": "a.png"})
    first = track.tick(13.0)[0]["shot"]
    page = np.full((H, W, 3), 90, np.uint8)
    shot_frame.draw(page.copy(), first, 1.0, lambda *a: None)
    landed = page.copy()
    shot_frame.draw(landed, {**first, "shot": 1.5}, 1.0, lambda *a: None)
    corner = landed[:, W - 160:W - 24]
    red, blue = (corner == (255, 0, 0)).all(2).any(1).sum(), (corner == (0, 0, 255)).all(2).any(1).sum()
    assert red > 200 and blue > 200  # 整张长图都在，不只是最后一屏


def test_a_long_shot_leaves_from_the_last_screen_and_unrolls():
    area, size, box = (1920, 1080), (400, 2000), (384.0, 324.0, 400.0, 400.0)
    x, y, w, h, rows = shot_frame.flying(box, size, 0.0, area, 1.0)
    assert (x, y, w, h, rows) == (384, 324, 400, 400, 400)  # 起飞时就是框里的最后一屏
    x, y, w, h, rows = shot_frame.flying(box, size, 1.0, area, 1.0)
    assert round(rows) == 2000 and abs(h - 0.55 * 1080) < 1 and x + w <= 1920 - 24 and y + h <= 1080 - 64
    *_, w, h, rows = shot_frame.flying(box, (400, 40000), 1.0, area, 1.0)
    assert w >= 0.05 * 1920 - 1 and h <= 0.55 * 1080 + 1 and rows < 40000  # 太长的：不缩成一条线，露出最后一截


def test_the_page_scrolls_back_only_after_the_picture_lands():
    cue, _ = _cue()
    assert cue.landing() == 0
    cue.frame((0.0, 0.0, 1.0, 0.5))
    cue.shutter((0.0, 0.0, 1.0, 0.5), "a.png")
    assert cue.landing() > shot_frame.FLY_AT + shot_frame.FLY


def test_the_frame_is_exactly_the_picture_that_is_taken():
    img = np.full((1080, 1920, 3), 200, np.uint8)
    box = (480, 270, 960, 810)
    st = {"box": [480 / 1920, 270 / 1080, 960 / 1920, 810 / 1080], "shot": None, "screens": 0, "n": 9, "pic": ""}
    for t in (0.3, 1.0, 1.7, 2.6):  # 拉框的时候、光绕到各处的时候
        out = img.copy()
        shot_frame.draw(out, {**st, "t": t}, 1.0, lambda *a: None)
        ys, xs = np.nonzero((out != img).any(2))
        assert xs.min() == box[0] and ys.min() == box[1] and xs.max() < box[2] and ys.max() < box[3]
    assert xs.max() == box[2] - 1 and ys.max() == box[3] - 1  # 拉好以后四边都贴着截图的边


def test_the_picture_stays_five_seconds_in_the_corner():
    ops: list[dict] = []
    track = CursorTrack(lambda: [], ops=lambda: ops)
    track.tick(10.0)
    ops.append({"n": 1, "kind": "frame", "box": [0.2, 0.3, 0.4, 0.6], "t": 10.0})
    track.tick(10.0)
    ops.append({"n": 2, "kind": "shutter", "box": [0.2, 0.3, 0.4, 0.6], "t": 13.0})
    landed = 13.0 + shot_frame.FLY_AT + shot_frame.FLY
    img = np.full((1080, 1920, 3), 90, np.uint8)
    shot_frame.draw(img.copy(), track.tick(13.0)[0]["shot"], 1.0, lambda *a: None)
    seen = []
    for t in (landed + 0.1, landed + 4.9, landed + 5.5):
        out, st = img.copy(), track.tick(t)[0] or {}
        if "shot" in st:
            shot_frame.draw(out, st["shot"], 1.0, lambda *a: None)
        seen.append(bool((out[700:, 1500:] != 90).any()))
    assert seen == [True, True, False]


def test_every_screenshot_goes_through_the_same_effect():
    """凡是截画面存下来的，都要走 shot_cue（框住、闪一下、快门响一声）：新写的工具漏了，这里会说是哪个。"""
    import re
    from pathlib import Path
    tools = Path(shot_frame.__file__).parents[1] / "agent" / "tools"
    takes = re.compile(r"captures\.save\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\"capture\"|\bsave_pics\(")
    own = {"feed_pics.py"}  # 只管切图：谁叫它谁出效果
    silent = [f.name for f in tools.glob("*.py") if f.name not in own and takes.search(t := f.read_text("utf-8"))
              and not re.search(r"\.shutter\(|click_only\(run", t)]
    assert not silent, silent
    assert sum(bool(takes.search(f.read_text("utf-8"))) for f in tools.glob("*.py")) >= 6  # 认得出那些截图的地方


def test_a_shutter_off_the_live_screen_only_sounds():
    """截的不在直播画面上：响一声，角上还停着的上一张小图不动。"""
    track = shot_frame.ShotFrame()
    track.add({"kind": "shutter", "box": [0.1, 0.1, 0.5, 0.5], "t": 1.0}, 1.0)
    track.add({"kind": "shutter", "t": 2.0}, 2.0)
    assert track.box == [0.1, 0.1, 0.5, 0.5]
