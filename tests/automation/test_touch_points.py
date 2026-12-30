"""触点：手势的真实轨迹怎么变成直播窗、录像里画的手指。"""
from __future__ import annotations

import math
import random
import threading
from types import SimpleNamespace

import numpy as np

from cyber_worker.automation.act import gestures, human, multi_touch
from cyber_worker.automation.act.actions import Pause, PointerDown, PointerMove, PointerSequence, PointerUp, contacts
from cyber_worker.automation.agent.updates import RunUpdates
from cyber_worker.automation.broadcast.cursor import CursorTrack, draw
from cyber_worker.automation.broadcast.touch_points import Morph, _tail
from cyber_worker.automation.live import Step


def _swipe(hold: float = 0.0) -> PointerSequence:
    return PointerSequence(actions=[PointerMove(10, 100), PointerDown(), *([Pause(hold)] if hold else []),
                                    *[PointerMove(10, 100 - i * 8, 0.02) for i in range(1, 11)], PointerUp()])


def test_a_contact_runs_from_down_to_up_and_stays_put_while_holding():
    path = contacts([_swipe(hold=0.7)])[0]
    assert path[0] == (10, 100, 0.0) and path[1] == (10, 100, 0.7)
    assert path[-1][:2] == (10, 20) and abs(path[-1][2] - 0.9) < 1e-6


def test_two_taps_are_two_contacts_and_a_pinch_has_one_per_finger():
    tap = [PointerDown(), Pause(0.05), PointerUp()]
    assert len(contacts([PointerSequence(actions=[PointerMove(5, 5), *tap, Pause(0.1), *tap])])) == 2
    assert len(contacts(multi_touch.pinch((200, 400), 2.0, (0, 0, 400, 800), random.Random(1)))) == 2


def _track(ops: list[dict]) -> CursorTrack:
    st = Step("划", "")
    st.at, st.touch = (0.5, 0.8), (0.3, 0.0, 0.4, 1.0)
    track = CursorTrack(lambda: [st], ops=lambda: list(ops), sound=lambda: False)
    track.tick(0.0)
    return track


def test_a_phone_shows_a_finger_instead_of_the_cursor():
    ops: list[dict] = []
    track = _track(ops)
    state, _ = track.tick(1.0)
    assert "dart" not in state and "arrow" not in state and not state["fingers"]["fingers"][0]["on"]
    ops.append({"n": 1, "kind": "scroll", "t": 1.0, "dy": 5, "touch": True})
    ops.append({"n": 2, "kind": "touch", "t": 1.0, "contacts": [[[0.5, 0.8, 0.0], [0.5, 0.3, 0.2]]]})
    track.tick(1.0)
    state, _ = track.tick(1.1)
    finger, = state["fingers"]["fingers"]
    assert finger["on"] and 0.5 < finger["y"] < 0.6 and finger["trail"] and not state["tags"] and not state["ripples"]
    state, _ = track.tick(2.5)  # 抬起后淡点停在手指离开的地方，不回到这一步的位置
    assert [(f["on"], f["y"]) for f in state["fingers"]["fingers"]] == [(False, 0.3)]


def test_the_tail_is_gone_before_the_finger_fades():
    ops: list[dict] = []
    track = _track(ops)
    ops.append({"n": 1, "kind": "touch", "t": 1.0, "contacts": [[[x, 0.8, 0.0], [x, 0.3, 0.3]] for x in (0.45, 0.55)]})
    track.tick(1.0)
    seen = [track.tick(1.0 + i / 50)[0]["fingers"]["fingers"] for i in range(1, 50)]
    for fingers in seen:
        assert not (any(f["trail"] for f in fingers) and any(f["solid"] < 1 for f in fingers))
    fades = [min(f["solid"] for f in fingers) for fingers in seen]
    assert fades == sorted(fades, reverse=True) and 0 < fades[26] < 1 and fades[-1] == 0


def test_the_tail_never_shows_through_the_dot():
    mask = np.asarray(_tail([(20.0, 180.0 - i * 8) for i in range(16)], (100, 200), 1.0, 16.0))
    assert mask[60, 20] == 0 and mask[90, 20] > mask[130, 20] > 0 and mask[90].astype(bool).sum() > mask[130].astype(bool).sum()


def test_pinch_links_two_fingers_and_a_hold_fills_its_ring():
    ops: list[dict] = []
    track = _track(ops)
    ops.append({"n": 1, "kind": "touch", "t": 1.0,
                "contacts": [[[0.4, 0.5, 0.0], [0.3, 0.5, 0.4]], [[0.6, 0.5, 0.0], [0.7, 0.5, 0.4]]]})
    track.tick(1.0)
    state, _ = track.tick(1.2)
    assert len(state["fingers"]["links"]) == 1 and draw(np.zeros((540, 960, 3), np.uint8), state).any()
    track.tick(3.0)
    ops.append({"n": 2, "kind": "touch", "t": 3.0, "contacts": [[[0.5, 0.5, 0.0], [0.5, 0.5, 0.8]]]})
    track.tick(3.0)
    state, _ = track.tick(3.4)
    assert abs(state["fingers"]["fingers"][0]["hold"] - 0.5) < 0.01


def test_a_step_by_step_press_follows_the_hand_until_it_lifts():
    ops: list[dict] = []
    track = _track(ops)
    ops.append({"n": 1, "kind": "press", "t": 1.0, "touch": True, "x": 0.2, "y": 0.5})
    state, _ = track.tick(1.0)
    assert state["fingers"]["fingers"][0]["on"] and not state["presses"]
    ops.append({"n": 2, "kind": "move", "t": 1.1, "x": 0.4, "y": 0.5})
    state, _ = track.tick(1.1)
    assert state["fingers"]["fingers"][0]["x"] == 0.4
    ops.append({"n": 3, "kind": "release", "t": 1.2, "touch": True, "x": 0.4, "y": 0.5})
    track.tick(1.2)
    state, _ = track.tick(3.0)
    assert not any(f["on"] for f in state["fingers"]["fingers"])


def test_a_computer_window_keeps_the_cursor():
    st = Step("点", "")
    st.at, st.glide = (0.5, 0.5), [(0.4, 0.4, 0.0), (0.5, 0.5, 0.2)]
    state, _ = CursorTrack(lambda: [st], sound=lambda: False).tick(1.0)
    assert "dart" in state and "fingers" not in state


def test_the_cursor_becomes_a_finger_at_the_screen_edge_and_back():
    """要去画面里：过边时变成触点；要去外面：游到边上才变回光标，很快变完，在边上多走一点点不来回变。"""
    m = Morph()
    m.aim((0.4, 0.0, 0.2, 1.0), (0.5, 0.5))
    assert m.tick(0.0, (0.2, 0.5), False) == 0 and m.tick(1.0, (0.39, 0.5), False) == 0
    assert 0 < m.tick(1.1, (0.41, 0.5), False) < 1
    assert m.tick(1.7, (0.5, 0.5), False) == 1
    m.aim(None, (0.9, 0.5))  # 下一步在电脑的窗口里
    assert m.tick(1.8, (0.55, 0.5), False) == 1 and m.tick(1.9, (0.602, 0.5), False) == 1
    assert 0 < m.tick(2.0, (0.62, 0.5), False) < 1 and m.tick(2.6, (0.9, 0.5), False) == 0
    assert m.tick(3.0, (0.5, 0.5), False) == 0  # 手机已经不在那儿了：再经过也不变


def test_a_computer_window_in_the_same_place_gets_the_cursor_at_once():
    m = Morph()
    m.aim((0.4, 0.0, 0.2, 1.0), (0.5, 0.5))
    assert m.tick(0.0, (0.5, 0.5), False) == 1
    m.aim(None, (0.45, 0.2))
    assert m.tick(0.1, (0.5, 0.5), False) < 1


def test_the_morph_is_drawn_on_the_way_in():
    st = Step("点", "")
    st.at, st.touch, st.glide = (0.5, 0.5), (0.4, 0.0, 0.2, 1.0), [(0.1, 0.5, 0.0), (0.5, 0.5, 1.0)]
    track = CursorTrack(lambda: [st], sound=lambda: False)
    seen = [track.tick(i / 50)[0] for i in range(80)]
    shapes = [s["dart"]["m"] if "dart" in s else 1.0 for s in seen]
    assert shapes[0] == 0 and shapes[-1] == 1 and shapes == sorted(shapes)
    assert 10 <= sum(0 < m < 1 for m in shapes) <= 25 and "fingers" in seen[-1]


def test_a_finger_never_leaves_the_device_screen():
    st = Step("划", "")
    st.touch = (0.4, 0.1, 0.2, 0.8)
    run = SimpleNamespace(steps=[st], screen=(0.0, 0.0, 1000.0, 1000.0))
    host = SimpleNamespace(_glider=None)
    got = RunUpdates._touch_place(host, run, "touch", {"contacts": [[(500, 500, 0.0), (700, 990, 0.2)]]})
    assert got["contacts"][0] == [(0.5, 0.5, 0.0), (0.6, 0.9, 0.2)]


def test_a_flick_lifts_without_a_sideways_jerk():
    """抬手前最后一小段和前面一段方向差不多，不会为了落在终点上横着拐。"""
    for seed in range(40):
        path = human.flick_path((500, 900), (480, 300), random.Random(seed))
        assert math.dist(path[-1][:2], (480, 300)) < 1e-6
        a, b, c = (p[:2] for p in path[-3:])
        turn = math.atan2(c[1] - b[1], c[0] - b[0]) - math.atan2(b[1] - a[1], b[0] - a[0])
        assert abs(math.remainder(turn, math.tau)) < 0.35, seed


def test_a_flick_moves_before_the_row_under_it_lights_up():
    """放上去约 0.1 秒还没挪开，系统会把手指下的那一项显示成按下：快划绝大多数时候要赶在前面。"""
    late = 0
    for seed in range(300):
        path = contacts([gestures.finger_swipe("up", (0, 0, 400, 870), random.Random(seed))])[0]
        late += next(t for _, y, t in path if abs(y - path[0][1]) > 8) > 0.1
    assert late == 0


def test_the_resting_dot_hides_itself_and_comes_back_with_the_next_touch():
    ops: list[dict] = []
    track = _track(ops)
    ops.append({"n": 1, "kind": "touch", "t": 1.0, "contacts": [[[0.5, 0.8, 0.0], [0.5, 0.3, 0.2]]]})
    seen = {t / 10: ((track.tick(t / 10)[0] or {}).get("fingers") or {}).get("fingers") or [] for t in range(10, 60)}
    assert seen[3.0][0]["a"] == 1.0 and 0 < seen[3.5][0]["a"] < 1 and not seen[4.5]
    ops.append({"n": 2, "kind": "touch", "t": 6.0, "contacts": [[[0.5, 0.3, 0.0], [0.5, 0.6, 0.3]]]})
    track.tick(6.0)
    assert track.tick(6.1)[0]["fingers"]["fingers"][0]["on"]


def test_strokes_in_a_row_are_one_finger():
    """一次滑动里连着划三下：画面上从头到尾只有一个触点，停在刚划完的地方。"""
    ops: list[dict] = []
    track = _track(ops)
    ops.append({"n": 1, "kind": "touch", "t": 1.0, "contacts": [
        [[0.52, 0.62, 0.0], [0.52, 0.39, 0.1]], [[0.50, 0.62, 0.3], [0.50, 0.44, 0.4]], [[0.49, 0.61, 2.0], [0.49, 0.47, 2.1]]]})
    track.tick(1.0)
    for i in range(1, 220):
        fingers = track.tick(1.0 + i / 60)[0].get("fingers", {"fingers": []})["fingers"]
        assert len({(f["x"], f["y"]) for f in fingers}) <= 1, i  # 尾巴和触点在同一处
    ops.append({"n": 2, "kind": "touch", "t": 6.0, "contacts": ops[0]["contacts"]})
    track.tick(6.0)
    assert {(f["x"], f["y"]) for f in track.tick(7.8)[0]["fingers"]["fingers"]} == {(0.5, 0.44)}  # 等下一下：停在第二下抬手处


def test_a_scroll_that_moves_no_cursor_first_still_rests_as_a_finger():
    """触屏上滚动不先移光标（步骤没有 at）：手指一动就记下触屏的画面在哪，抬手后停着的是触点。"""
    st = Step("往下划", "")
    run = SimpleNamespace(steps=[st], screen=(0.0, 0.0, 1000.0, 1000.0))
    driver = SimpleNamespace(touch_area=lambda: (400.0, 0.0, 200.0, 1000.0))
    host = SimpleNamespace(_w=SimpleNamespace(driver=driver), _lock=threading.Lock())
    RunUpdates._mark_touch(host, run)
    assert st.touch == (0.4, 0.0, 0.2, 1.0) and st.at is None
    ops = []
    track = CursorTrack(lambda: [st], ops=lambda: ops, sound=lambda: False)
    track.tick(0.0)
    ops.append({"n": 1, "kind": "touch", "t": 0.1, "contacts": [[(0.5, 0.8, 0.0), (0.5, 0.3, 0.3)]]})
    seen = [track.tick(0.1 + i / 50)[0] for i in range(60)]
    assert "fingers" in seen[-1] and not any("dart" in s for s in seen if s)


def test_a_computer_window_gets_no_touch_mark():
    st = Step("滚动", "")
    host = SimpleNamespace(_w=SimpleNamespace(driver=SimpleNamespace(touch_area=lambda: None)))
    RunUpdates._mark_touch(host, SimpleNamespace(steps=[st], screen=(0.0, 0.0, 1000.0, 1000.0)))
    assert st.touch is None
