"""沿通道找路：随机迷宫（细墙、拐很多弯）里从起点走到终点，一路不穿墙；被墙封死的回 None。"""
import itertools
import random

import cv2
import numpy as np

from cyber_worker.automation.vision import passage

C, R, S, EDGE = 8, 5, 60, 4


def _maze(seed: int, sealed: bool = False):
    rnd, opened, seen, todo = random.Random(seed), set(), {0}, [0]
    while todo:
        c = todo[-1]
        r, k = divmod(c, C)
        nb = [a * C + b for a, b in ((r - 1, k), (r + 1, k), (r, k - 1), (r, k + 1))
              if 0 <= a < R and 0 <= b < C and a * C + b not in seen]
        if not nb:
            todo.pop()
            continue
        n = rnd.choice(nb)
        opened.add(frozenset((c, n)))
        seen.add(n)
        todo.append(n)
    img = np.full((R * S + 2 * EDGE, C * S + 2 * EDGE, 3), 250, np.uint8)
    for c in range(C * R):
        r, k = divmod(c, C)
        x, y = EDGE + k * S, EDGE + r * S
        if k == C - 1 or frozenset((c, c + 1)) not in opened:
            cv2.line(img, (x + S, y), (x + S, y + S), (60, 60, 60), 3)
        if r == R - 1 or frozenset((c, c + C)) not in opened:
            cv2.line(img, (x, y + S), (x + S, y + S), (60, 60, 60), 3)
    cv2.rectangle(img, (EDGE, EDGE), (EDGE + C * S, EDGE + R * S), (60, 60, 60), 3)
    if sealed:  # 终点那一格四面都是墙
        x, y = EDGE + (C - 1) * S, EDGE + (R - 1) * S
        cv2.rectangle(img, (x, y), (x + S, y + S), (60, 60, 60), 3)
    cv2.circle(img, (EDGE + S // 2, EDGE + S // 2), 16, (230, 120, 40), -1)
    start = (EDGE + S / 2 - 18, EDGE + S / 2 - 18, EDGE + S / 2 + 18, EDGE + S / 2 + 18)
    goal = (EDGE + (C - 1) * S + 14, EDGE + (R - 1) * S + 14, EDGE + C * S - 14, EDGE + R * S - 14)
    return img, opened, start, goal


def _cells(path):
    out = []
    for a, b in itertools.pairwise(path):
        n = max(2, int(np.hypot(b[0] - a[0], b[1] - a[1])))
        for i in range(n):
            x, y = a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n
            c = int((y - EDGE) // S) * C + int((x - EDGE) // S)
            if not out or out[-1] != c:
                out.append(c)
    return out


def test_route_walks_the_corridors_to_the_goal_without_crossing_a_wall():
    for seed in (1, 7):
        img, opened, start, goal = _maze(seed)
        path = passage.route(img, start, goal)
        assert path is not None
        cells = _cells([*path, ((goal[0] + goal[2]) / 2, (goal[1] + goal[3]) / 2)])
        assert cells[0] == 0 and cells[-1] == C * R - 1
        assert all(frozenset(p) in opened for p in itertools.pairwise(cells))


def test_a_goal_walled_off_has_no_route():
    img, _opened, start, goal = _maze(3, sealed=True)
    assert passage.route(img, start, goal) is None


def test_drag_look_with_path_holds_the_thing_and_walks_the_found_route_to_the_goal():
    """drag_look path：程序找路，按住一路拖到终点才松手，经过的格子都是通着的。"""
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import LiveRunner, Run
    img, opened, start, goal = _maze(5)
    h, w = img.shape[:2]
    events = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=float(w), height=float(h), scale=1.0), capture=lambda: img,
                elements=lambda: [], mouse_event=lambda kind, x, y: events.append((kind, x, y)), rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.0, 0.0, 1.0, 1.0)
    r.locate_many = lambda png, names: [(start[0] / w, start[1] / h, start[2] / w, start[3] / h),
                                        (goal[0] / w, goal[1] / h, goal[2] / w, goal[3] / h)]
    said = r._drag_look(Run("r1", "走迷宫"), NS(tool="drag_look", args={"look": "蓝球", "to_look": "出口", "path": True},
                                                think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "拖到了「出口」" in said
    assert events[0][0] == "down" and events[-1][0] == "up" and {e[0] for e in events[1:-1]} == {"drag"}
    cells = _cells([(x, y) for _k, x, y in events])
    assert cells[0] == 0 and cells[-1] == C * R - 1
    assert all(frozenset(p) in opened for p in itertools.pairwise(cells))
