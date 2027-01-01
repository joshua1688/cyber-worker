"""同样的东西有好几个：挑最可能是要拖的那个，拖不动换下一个。"""
from types import SimpleNamespace as NS

import numpy as np

from cyber_worker.automation.agent.tools import candidates

GEO = NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0)


def test_the_icon_inside_the_question_is_dropped_and_the_rest_ranked_by_the_vision_model():
    img = np.zeros((400, 600, 3), np.uint8)
    asked = []
    rt = NS(locate_all=lambda png, what: [(0.1, 0.05, 0.15, 0.12), (0.3, 0.6, 0.4, 0.75), (0.7, 0.6, 0.8, 0.75)],
            rank_marks=lambda png, what, want, n: asked.append(n) or {1: 0.2, 2: 0.9}, _touch=lambda: None)
    question = (60.0, 20.0, 30.0, 28.0)  # 题目条里的那个（屏幕上的点）
    driver = NS(in_sentence=lambda r: abs(r[0] - question[0]) < 1 and abs(r[1] - question[1]) < 1)
    boxes, found = candidates.ranked(rt, driver, img, GEO, b"", "苹果", "能拖的苹果", first=(60, 20, 90, 48))
    assert found == 3 and asked == [2]                       # 题目里那个去掉，剩两个才标号让模型打分
    assert boxes == [(420.0, 240.0, 480.0, 300.0), (180.0, 240.0, 240.0, 300.0)]   # 2 号把握高，排前面


def test_one_candidate_needs_no_extra_question():
    rt = NS(locate_all=lambda png, what: [(0.3, 0.6, 0.4, 0.75)],
            rank_marks=lambda *a: (_ for _ in ()).throw(AssertionError("不该问")), _touch=lambda: None)
    boxes, found = candidates.ranked(rt, NS(), np.zeros((400, 600, 3), np.uint8), GEO, b"", "苹果", "要拖的",
                                     first=(181, 241, 239, 299))
    assert found == 1 and len(boxes) == 1                    # 直接问到的和框出来的是同一个：并成一个


def test_the_target_itself_is_not_a_candidate():
    rt = NS(locate_all=lambda png, what: [(0.6, 0.2, 0.7, 0.4)], rank_marks=None, _touch=lambda: None)
    boxes, _ = candidates.ranked(rt, NS(), np.zeros((400, 600, 3), np.uint8), GEO, b"", "圆", "要拖的",
                                 first=(30, 320, 72, 352), goal=(360, 80, 420, 160))
    assert boxes == [(30, 320, 72, 352)]


def test_drag_look_moves_on_to_the_next_candidate_when_the_first_does_not_follow():
    from cyber_worker.automation.live import LiveRunner, Run
    downs = []
    driver = NS(geometry=lambda: GEO, capture=lambda: np.zeros((400, 600, 3), np.uint8), elements=lambda: [("e1", "验证")],
                mouse_event=lambda kind, x, y: downs.append((round(x), round(y))) if kind == "down" else None,
                rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate_many = lambda png, names: [(0.1, 0.05, 0.15, 0.12), (0.7, 0.2, 0.8, 0.4)]   # 先认的是题目里那个
    r.locate_all = lambda png, what: [(0.1, 0.05, 0.15, 0.12), (0.3, 0.6, 0.4, 0.75)]
    r.rank_marks = lambda png, what, want, n: {1: 0.6, 2: 0.4}                            # 打分还偏向它
    tries = iter([False, None])                                                           # 第一个按住没东西动
    r._probe_mover = lambda *a, **k: next(tries)
    said = r._drag_look(Run("r1", "拖苹果"), NS(tool="drag_look", args={"look": "苹果", "to_look": "圆圈"}, think=""),
                        driver, (0.0, 0.0, 1920.0, 1080.0))
    assert downs[0] == (75, 34) and downs[1] == (210, 270), downs   # 先试题目里那个，不动就换画面里那个
    assert "第 2 个才是" in said, said


def test_clicking_one_of_several_lookalikes_picks_the_most_likely():
    big = np.zeros((500, 1000, 3), np.uint8)
    rt = NS(rank_marks=lambda png, what, want, n: {1: 0.1, 2: 0.3, 3: 0.95}, _touch=lambda: None)
    driver = NS(in_sentence=lambda r: r[1] < 50)  # 最上面一行是题目句子
    boxes = [(0.1, 0.02, 0.15, 0.08), (0.2, 0.5, 0.3, 0.6), (0.6, 0.5, 0.7, 0.6), (0.8, 0.5, 0.9, 0.6)]
    got = candidates.order(rt, driver, GEO, big, boxes, "苹果", "要点的苹果",
                           lambda b: (b[0] * 600, b[1] * 400, 30.0, 30.0))
    assert got[0] == (0.8, 0.5, 0.9, 0.6) and (0.1, 0.02, 0.15, 0.08) not in got


def test_grid_lines_over_a_bright_sky_are_still_found():
    """一张大图上画的白色细线，上半截压在发白的天上几乎看不见：按等距认出来，不被发白的天当成格子间的空缝切错。"""
    import cv2

    from cyber_worker.automation.vision.tiles import find_tiles
    rng = np.random.default_rng(3)
    img = np.zeros((840, 840, 3), np.uint8)
    img[:420] = 236 + rng.integers(0, 12, (420, 840, 3), dtype=np.uint8)           # 发白的天
    img[420:] = cv2.GaussianBlur(rng.integers(40, 160, (420, 840, 3), dtype=np.uint8), (9, 9), 0)  # 地面
    for k in (210, 420, 630):  # 85% 不透明的白线
        for sl in (np.s_[k - 1:k + 1, :], np.s_[:, k - 1:k + 1]):
            img[sl] = (0.15 * img[sl] + 0.85 * 255).astype(np.uint8)
    pad = cv2.copyMakeBorder(img, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    cells = find_tiles(pad)
    assert cells is not None and len(cells) == 16, None if cells is None else len(cells)


def test_candidate_places_are_measured_by_the_program():
    """候选在第几行第几列由程序量好写给模型；没有格子时写在图的哪一块。"""
    from cyber_worker.automation.agent.tools.candidates import places
    img = np.full((340, 340, 3), 255, np.uint8)
    rng = np.random.default_rng(1)
    for r in range(3):
        for c in range(3):
            y, x = 10 + r * 110, 10 + c * 110
            img[y:y + 100, x:x + 100] = rng.integers(30, 200, (100, 100, 3), dtype=np.uint8)
    said = places(img, [(120, 120, 210, 210), (230, 230, 320, 320)])
    assert "1 号在第 2 行第 2 列" in said and "2 号在第 3 行第 3 列" in said
    blank = np.full((300, 300, 3), 255, np.uint8)
    said = places(blank, [(10, 10, 40, 40), (130, 130, 170, 170)])
    assert "1 号在左上" in said and "2 号在正中" in said


def _ax_tree(monkeypatch, hit):
    """假读屏：元素是 dict（role、frame、value、kids、parent）；element_at 回 hit。"""
    from cyber_worker.automation.io.mac import app_read, ax
    for e in list(_walk(hit)):
        for k in e.get("kids", []):
            k["parent"] = e
    names = {"AXRole": "role", "AXValue": "value", "AXChildren": "kids", "AXParent": "parent"}
    monkeypatch.setattr(ax, "element_at", lambda pid, x, y: hit)
    monkeypatch.setattr(ax, "attr", lambda e, k: e.get(names.get(k, k)) if isinstance(e, dict) else None)
    monkeypatch.setattr(ax, "frame_of", lambda e: e.get("frame"))
    monkeypatch.setattr(ax, "inline", lambda e: e.get("inline", False))
    m = app_read.ReadMixin()
    m._pid = 1
    return m


def _walk(e):
    while e is not None:
        yield e
        e = e.get("parent")


def test_a_symbol_on_a_handle_is_not_a_prompt_icon(monkeypatch):
    """滑块手柄上的「→」、按钮上的字：候选就是那段字自己，是能操作的东西。"""
    glyph = {"role": "AXStaticText", "value": "→", "frame": (100, 300, 40, 40)}
    track = {"role": "AXGroup", "frame": (80, 300, 360, 44),
             "kids": [{"role": "AXStaticText", "value": "向右拖动滑块"}, glyph]}
    glyph["parent"] = track
    m = _ax_tree(monkeypatch, glyph)
    assert m.in_sentence((100, 300, 40, 40)) is False


def test_an_unnamed_picture_inside_a_question_line_is_a_prompt_icon(monkeypatch):
    """题目「把 [图] 拖进虚线圆圈里」：没名字的图读屏略过，点到的是那一行，那一行有一句话。"""
    line = {"role": "AXGroup", "frame": (20, 40, 380, 30),
            "kids": [{"role": "AXStaticText", "value": "把"}, {"role": "AXStaticText", "value": "拖进"},
                     {"role": "AXStaticText", "value": "虚线圆圈"}, {"role": "AXStaticText", "value": "里"}]}
    m = _ax_tree(monkeypatch, line)
    assert m.in_sentence((50, 44, 22, 22)) is True


def test_a_line_with_only_a_symbol_is_not_a_sentence(monkeypatch):
    box = {"role": "AXGroup", "frame": (100, 300, 40, 40), "kids": [{"role": "AXStaticText", "value": "→"}]}
    m = _ax_tree(monkeypatch, box)
    assert m.in_sentence((105, 305, 30, 30)) is False


def test_a_frame_is_not_fitted_to_a_smaller_picture_by_outline():
    """裁剪框比照片里的东西大得多：轮廓碰巧像的地方不能当成要对准的位置。"""
    import numpy as np

    from cyber_worker.automation.agent.tools import look_image

    rng = np.random.default_rng(3)
    img = np.full((500, 700, 3), 220, np.uint8)
    img[60:190, 300:303] = img[60:190, 427:430] = img[60:63, 300:430] = img[187:190, 300:430] = (230, 100, 40)
    img[250:330, 60:130] = rng.integers(0, 255, (80, 70, 3), np.uint8)
    img[230:340, 180:182] = img[230:232, 180:290] = (90, 90, 90)  # 旁边一道折线，像框的一角
    mover, goal = (300, 60, 430, 190), (60, 250, 130, 330)
    aim = look_image.fit_into(img, look_image.crop_box(img, mover), mover, goal)
    assert aim is None or (goal[0] <= aim[0] <= goal[2] and goal[1] <= aim[1] <= goal[3])
    assert look_image.alike(img[0:100, 0:100], (0, 0, 90, 110)) and not look_image.alike(img[0:130, 0:130], goal)


def test_outline_matching_does_not_settle_on_the_piece_itself():
    """目标紧挨着要挪的那块、大小也差不多：比中的是它自己就不算对准。"""
    import numpy as np

    from cyber_worker.automation.agent.tools import look_image

    img = np.full((500, 500, 3), 230, np.uint8)
    img[100:200, 100:103] = img[100:200, 197:200] = img[100:103, 100:200] = img[197:200, 100:200] = (200, 80, 30)
    mover, goal = (100, 100, 200, 200), (110, 190, 210, 290)
    assert look_image.fit_into(img, look_image.crop_box(img, mover), mover, goal) is None
