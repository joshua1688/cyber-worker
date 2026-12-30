"""按看到的拖：按住以后先试推一小段，看谁跟着动、能往哪边走（_probe_mover）。"""


def test_pressing_pushes_back_once_when_the_way_to_the_target_is_blocked():
    """朝目标那边推不动（顶到头了）：先别松手，反过来推一下，动了就照它实际怎么动的来。"""
    from types import SimpleNamespace as NS

    import numpy as np

    import cyber_worker.automation.agent.tools.look as look_tools
    from cyber_worker.automation.live import PROBE, LiveRunner
    frame = np.zeros((400, 600, 3), np.uint8)
    pushes, ups = [], []
    driver = NS(changed_boxes=lambda: [(10.0, 100.0, 120.0, 60.0)] if len(pushes) > 1 else [],   # 第二下（反推）才动
                capture=lambda: frame, next_change=lambda t: True, mouse_event=lambda kind, x, y: ups.append(kind))
    r = LiveRunner(None, sleep=lambda s: None)
    r._moved_block = lambda *a: ((PROBE, 0.0), (10, 100, 70, 160))
    old = look_tools.human_drag
    look_tools.human_drag = lambda d, sleep, x, y, ddx, ddy, **k: pushes.append((round(ddx), round(ddy))) or (x + ddx, y + ddy)
    try:
        got = r._probe_mover(driver, frame, NS(x=0.0, y=0.0, scale=1.0), 30.0, 380.0, -300.0, 0.0, (0, 360, 60, 400))
    finally:
        look_tools.human_drag = old
    # 往左推不动，往回推；再朝目标推一次确认（原处画面没变 = 回到原处就停住了，真的只能往右），挪回去；一直没松手
    p = round(PROBE)
    assert pushes == [(-p, 0), (2 * p, 0), (-2 * p, 0), (2 * p, 0)] and "up" not in ups
    (wx, wy), _, (tx, _ty), _box, _, free = got
    assert (round(wx), round(wy)) == (round(PROBE), 0) and tx == PROBE and free == (True, False)


def test_a_free_icon_that_shows_no_change_at_first_is_not_taken_for_a_one_way_slider():
    """随便拖的图标：头一下朝目标推时画面还没来得及变，反推才见变化。再朝目标推一次，它越过了原处：
    照原方向量，不当成「只能往一边挪」（第 13 关拖进圆圈因此认定目标认错了）。"""
    from types import SimpleNamespace as NS

    import numpy as np

    import cyber_worker.automation.agent.tools.look as look_tools
    from cyber_worker.automation.live import PROBE, LiveRunner
    before = np.zeros((400, 600, 3), np.uint8)
    moved = before.copy()
    moved[360:400, 0:60] = 200  # 原处那块变了：图标走开了
    pushes = []
    driver = NS(changed_boxes=lambda: [(10.0, 100.0, 120.0, 60.0)] if len(pushes) > 1 else [],
                capture=lambda: moved if len(pushes) >= 3 else before, next_change=lambda t: True,
                mouse_event=lambda kind, x, y: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r._moved_block = lambda *a: ((-PROBE, 0.0), (10, 100, 70, 160))
    old = look_tools.human_drag
    look_tools.human_drag = lambda d, sleep, x, y, ddx, ddy, **k: pushes.append((round(ddx), round(ddy))) or (x + ddx, y + ddy)
    try:
        got = r._probe_mover(driver, before, NS(x=0.0, y=0.0, scale=1.0), 30.0, 380.0, -300.0, 0.0, (0, 360, 60, 400))
    finally:
        look_tools.human_drag = old
    p = round(PROBE)
    assert pushes == [(-p, 0), (2 * p, 0), (-2 * p, 0)]  # 确认它能朝目标走，手留在目标那边
    (wx, _wy), *_ = got
    assert round(wx) == -p  # 手朝目标（左）挪了：照原方向量，不是「只能往右」


def test_when_only_the_handle_itself_moves_its_own_motion_tells_which_way_it_can_go():
    """被把手带着动的东西没认出来：看把手自己怎么动。手斜着推、它只横着走，就知道只能水平拖。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    import cyber_worker.automation.agent.tools.look as look_tools
    from cyber_worker.automation.live import LiveRunner
    rng = np.random.default_rng(2)
    ground = cv2.GaussianBlur(rng.integers(0, 255, (400, 600, 3), dtype=np.uint8), (0, 0), 6)

    def draw(x):
        img = ground.copy()
        cv2.rectangle(img, (round(x), 340), (round(x) + 60, 380), (220, 110, 30), -1)    # 把手
        cv2.rectangle(img, (round(x) + 20, 355), (round(x) + 40, 365), (255, 255, 255), -1)
        return img
    pos = {"x": 30.0}
    before = draw(30)

    def push(d, sleep, x, y, ddx, ddy, **k):
        pos["x"] += ddx                                                          # 只跟着横着走
        return x + ddx, y + ddy
    driver = NS(changed_boxes=lambda: [(30.0, 340.0, 90.0, 40.0)], capture=lambda: draw(pos["x"]),
                next_change=lambda t: True)
    old = look_tools.human_drag
    look_tools.human_drag = push
    try:
        got = LiveRunner(None, sleep=lambda s: None)._probe_mover(
            driver, before, NS(x=0.0, y=0.0, scale=1.0), 60.0, 360.0, 300.0, -200.0, (30, 340, 90, 380))
    finally:
        look_tools.human_drag = old
    (wx, wy), _, (tx, ty), _box, _, free = got
    assert wy < -5 and abs(ty) <= 1 and abs(tx - wx) <= 1 and free == (True, False)   # 手往上推了，它没往上走


def test_the_model_only_sees_the_web_page_when_finding_things():
    """网页上的题：标签栏、地址栏涂灰（题目说「＋」时不会圈到新建标签页的「＋」）；量不出网页就整张给。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.automation.agent.tools.look_image import page_only
    img = np.full((400, 600, 3), 30, np.uint8)
    geo = NS(x=100.0, y=50.0, scale=2.0)
    out = page_only(img, geo, (100.0, 90.0, 300.0, 160.0))  # 窗口顶上 40 点是浏览器自己的
    assert (out[:80] == 128).all() and (out[80:] == 30).all()
    assert page_only(img, geo, None) is img
    assert page_only(img, geo, (100.0, 90.0, 20.0, 20.0)) is img  # 小得不像网页：不涂


def test_a_drag_follows_a_human_path_and_can_stop_once_something_moves():
    """拖动走人手的轨迹：不是直线、按给的时长发完、终点准；边拖边问，拖过一半见变化就收住（前一半不问）。"""
    from types import SimpleNamespace as NS

    from cyber_worker.automation.agent.common import human_drag
    events, slept = [], []
    driver = NS(mouse_event=lambda kind, x, y: events.append((x, y)))
    end = human_drag(driver, slept.append, 100.0, 300.0, 300.0, 0.0, seconds=0.6)
    assert end == (400.0, 300.0) and events[-1] == (400.0, 300.0)
    assert max(abs(y - 300.0) for _, y in events[:-1]) > 0.5  # 带点弧度、手抖：不是一条直线
    assert abs(sum(slept) - 0.6) < 1e-6
    events.clear()
    asked = []
    stop = human_drag(driver, lambda s: None, 0.0, 0.0, 200.0, 0.0, until=lambda: asked.append(len(events)) or True)
    assert asked and asked[0] >= len(events) // 2 and stop == events[-1] and stop[0] < 200.0
