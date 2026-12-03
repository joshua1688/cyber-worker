"""认自己（按键后谁的运动跟着变了）：所有控制器共用，不看是什么游戏。"""
from cyber_worker.game import contingency as cg

FPS = 30


def _tracks(movers, seconds=1.0, press=0.3):
    """movers：名字 → f(t) 给出框；按 FPS 采样，按键在 press 秒。返回接好的跟踪和按键时间。"""
    tracks, nid = [], 0
    for i in range(int(seconds * FPS)):
        t = i / FPS
        nid = cg.associate(tracks, [(f(t), name) for name, f in movers.items()], t, nid)
    return tracks, press


def _jump(start, x=40, y=200, w=60, h=60, height=120, air=0.5):
    def at(t):
        s = t - start
        lift = 0 if s < 0 or s > air else 4 * height * (s / air) * (1 - s / air)
        return (x, y - lift, w, h)
    return at


def _walk(x0, vx, y=220, w=30, h=40, vy=0.0, turn=None):
    """匀速走；turn = (几秒, 新速度 (vx, vy))：那一刻起换方向。"""
    def at(t):
        if turn and t > turn[0]:
            t0 = turn[0]
            return (x0 + vx * t0 + turn[1][0] * (t - t0), y + vy * t0 + turn[1][1] * (t - t0), w, h)
        return (x0 + vx * t, y + vy * t, w, h)
    return at


def test_the_one_that_jumps_right_after_the_press_is_me():
    tracks, pressed = _tracks({"dino": _jump(0.3 + 0.06), "cactus": _walk(600, -300), "star": _walk(300, 0, y=40, w=8, h=8)})
    got, why = cg.respond(tracks, pressed, (0, -1))
    assert got is not None, why
    assert got.tag == "dino" and 0.0 < got.latency < 0.15 and got.moved[1] < -60


def test_moving_long_after_the_press_is_not_me():
    tracks, pressed = _tracks({"dino": _jump(0.3 + 1.2), "cactus": _walk(600, -300)}, seconds=2.0)
    got, why = cg.respond(tracks, pressed, (0, -1))
    assert got is None and "太晚" in why


def test_everything_changing_at_once_is_a_new_scene_not_me():
    movers = {f"thing{i}": _jump(0.35, x=40 + 80 * i) for i in range(5)}
    got, why = cg.respond(*_tracks(movers), (0, -1))
    assert got is None and "整个画面" in why


def test_something_already_moving_that_turns_with_the_key_is_me():
    """一直往右走的（贪吃蛇的头）按「上」以后改往上走；别的照常走。"""
    movers = {"head": _walk(100, 120, y=300, w=20, h=20, turn=(0.4, (0, -120))), "other": _walk(500, -60)}
    got, why = cg.respond(*_tracks(movers), (0, -1))
    assert got is not None and got.tag == "head", why


def test_already_moving_the_pressed_way_tells_nothing():
    movers = {"head": _walk(100, 0, y=300, w=20, h=20, vy=-120)}
    got, why = cg.respond(*_tracks(movers), (0, -1))
    assert got is None and "没有哪样东西" in why


def test_two_things_answering_alike_is_not_decided():
    movers = {"a": _jump(0.36, x=40), "b": _jump(0.36, x=400)}
    got, why = cg.respond(*_tracks(movers), (0, -1))
    assert got is None and "分不清" in why


def test_head_and_body_moving_together_are_one_me_and_the_head_wins():
    """头和身子挨着、按键后一起拐：算同一个我，取小的那个（头）。"""
    movers = {"head": _walk(100, 120, y=300, w=20, h=20, turn=(0.36, (0, -120))),
              "body": _walk(40, 120, y=300, w=62, h=20, turn=(0.36, (0, -120)))}
    got, why = cg.respond(*_tracks(movers), (0, -1))
    assert got is not None and got.tag == "head", why


def test_wrong_direction_is_not_me_and_no_direction_takes_any_move():
    movers = {"a": _walk(100, 0, y=300, w=20, h=20, turn=(0.4, (150, 0)))}
    assert cg.respond(*_tracks(movers), (0, -1))[0] is None
    got, _ = cg.respond(*_tracks(movers), None)
    assert got is not None and got.tag == "a"


def test_a_slow_stepping_game_gets_more_time():
    """一步要 0.4 秒的游戏：按键后 0.6 秒才走出第一步也算。"""
    def stepper(t):  # 往右一步一步走；按键后又往右走了一步（那一步早就定了），再往上
        if t < 0.9:
            return (100 + 20 * int(t / 0.4), 300, 20, 20)
        return (100 + 20 * 2, 300 - 20 * (1 + int((t - 0.9) / 0.4)), 20, 20)
    got, why = cg.respond(*_tracks({"me": stepper}, seconds=2.0), (0, -1))
    assert got is not None, why


def test_probe_presses_once_and_reads_frames_around_it():
    pressed = []
    clock = {"t": 0.0}

    def grab():
        clock["t"] += 1 / FPS
        return object(), clock["t"]

    jump = _jump(0.0)

    def segment(_):
        t = clock["t"] - (pressed[0] if pressed else 1e9)
        return [(jump(t + 0.0) if pressed else (40, 200, 60, 60), "me"), ((600 - 300 * clock["t"], 220, 30, 40), "x")]

    orig = cg.time.monotonic
    cg.time.monotonic = lambda: clock["t"]
    try:
        got, why = cg.probe(grab, lambda: pressed.append(clock["t"]), segment, (0, -1), before=0.2, after=0.6)
    finally:
        cg.time.monotonic = orig
    assert len(pressed) == 1 and got is not None and got.tag == "me", why


def test_things_that_were_erratic_before_the_press_are_left_out():
    """地上很多小碎点往左滚，每帧挪得比自己还远（前后帧接不上）：不算「整个画面换了」，照样认出跳起来的我。"""
    movers = {"dino": _jump(0.36)}
    for i in range(20):
        movers[f"pebble{i}"] = lambda t, i=i: ((45 * i - 600 * t) % 900, 280 + (i % 3), 5, 3)
    got, why = cg.respond(*_tracks(movers), (0, -1))
    assert got is not None and got.tag == "dino", why


def test_me_merged_with_the_ground_before_the_press_is_found_once_it_jumps_off():
    """按键前我和地面连成一大块；跳起来才分出来：照样认出是我。"""
    press, start = 0.3, 0.36
    tracks, nid = [], 0
    jump = _jump(start, x=20, y=120, w=38, h=40)
    for i in range(int(1.0 * FPS)):
        t = i / FPS
        me = jump(t)
        items = [((600 - 300 * t, 140, 20, 20), "cactus")]
        if me[1] >= 120 - 2:  # 在地上：和地面连成一块
            items.append(((4, 120, 480, 42), "ground+me"))
        else:
            items += [((4, 150, 480, 12), "ground"), (me, "me")]
        nid = cg.associate(tracks, items, t, nid)
    got, why = cg.respond(tracks, press, (0, -1))
    assert got is not None and got.tag == "me", why


def test_the_press_also_starting_the_scroll_does_not_hide_me():
    """这一下按键同时让游戏开跑：地上的碎点原来不动、按键后都往左滚；我往上跳，照样认出来。"""
    movers = {"dino": _jump(0.36)}
    for i in range(20):
        movers[f"pebble{i}"] = lambda t, i=i: (40 + 45 * i - (0 if t < 0.33 else 200 * (t - 0.33)), 300, 6, 5)
    got, why = cg.respond(*_tracks(movers), (0, -1))
    assert got is not None and got.tag == "dino", why
