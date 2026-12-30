"""滚动截图合成：不重不漏，悬浮按钮挡住的从别的屏补回来。"""
import numpy as np

from cyber_worker.automation.vision.scroll_capture import STEPS, ScrollCapture

W, VIEW, HEAD, FOOT = 300, 500, 40, 30
BODY = VIEW - HEAD - FOOT


def page(height=2400, blank=False):
    """像聊天页：深底色上一行行字；blank：左边留一条空白。"""
    rng = np.random.default_rng(3)
    img = np.full((height, W, 3), 30, np.uint8)
    for y in range(4, height - 16, 22):
        for x in range(60 if blank else 6, W - 14, 12):
            if rng.random() < 0.8:
                img[y:y + 14, x:x + 9] = rng.integers(90, 255, 3)
    return img


def view(content, top, button=None, side=0):
    head, foot = np.full((HEAD, W, 3), 200, np.uint8), np.full((FOOT, W, 3), 90, np.uint8)
    shot = np.vstack([head, content[top:top + BODY], foot])
    if button is not None:
        x, y = button
        shot[y:y + 40, x:x + 40] = 0
        shot[y + 15:y + 25, x + 15:x + 25] = 255
    if side:
        shot = np.hstack([page(VIEW)[:, :side], shot])  # 左边导航：有字、不动
    return shot


def tops(height):
    out, top = [0], 0
    while top < height - BODY:
        top = min(height - BODY, top + round(BODY * STEPS[(len(out) - 1) % len(STEPS)]))
        out.append(top)
    return out


def shoot(content, **kw):
    cap = ScrollCapture()
    assert all(cap.add(view(content, t, **kw)) == "new" for t in tops(len(content)))
    return cap


def test_frames_join_with_one_header_and_one_footer():
    content = page()
    cap = shoot(content)
    got = cap.image()
    assert not cap.gaps and not cap.overlay().any()
    assert np.array_equal(got[HEAD:-FOOT], content) and (got[:HEAD] == 200).all() and (got[-FOOT:] == 90).all()


def test_a_range_keeps_the_header_and_the_input_bar():
    content = page()
    got = shoot(content).image(start=HEAD + 300, end=HEAD + 1500)
    assert np.array_equal(got[HEAD:-FOOT], content[300:1500])
    assert (got[:HEAD] == 200).all() and (got[-FOOT:] == 90).all()


def test_a_floating_button_is_filled_in_from_other_frames():
    content = page()
    got = shoot(content, button=(130, 300)).image()
    last = len(content) - BODY + 300 - HEAD  # 最后一屏里它挡着的地方别的屏也看得到
    assert last < len(content) and np.array_equal(got[HEAD:-FOOT], content)


def test_blank_ground_is_not_taken_for_a_floating_button():
    content = page(blank=True)
    cap = shoot(content, button=(40, 200))  # 一半在空白上，一半压着字
    mask = cap.overlay()
    ys, xs = np.where(mask)
    assert mask.any() and ys.min() >= 190 and ys.max() <= 250 and xs.max() <= 90
    x0, x1 = cap.span
    assert np.array_equal(cap.image()[HEAD:-FOOT], content[:, x0:x1])


def test_only_the_scrolling_column_is_kept():
    content = page()
    got = shoot(content, side=120).image()
    assert abs(got.shape[1] - W) <= 8 and got.shape[0] == HEAD + len(content) + FOOT


def test_a_jump_is_refused_until_forced():
    content = page()
    cap = ScrollCapture()
    cap.add(view(content, 0))
    cap.add(view(content, 150))
    assert cap.add(view(content, 1200)) == "lost" and len(cap) == 2
    assert cap.add(view(content, 320)) == "new" and not cap.gaps  # 滚回去重截就接上了
    assert cap.add(view(content, 1500), force=True) == "new" and len(cap.gaps) == 1


def test_a_frame_that_did_not_move_is_not_kept():
    content = page()
    cap = ScrollCapture()
    assert [cap.add(view(content, t)) for t in (0, 150, 150)] == ["new", "new", "still"]
    assert len(cap) == 2


def test_the_scroll_bar_goes_but_words_near_the_edge_stay():
    from cyber_worker.automation.vision.scroll_capture import clear_bar
    img = np.full((400, W, 3), 255, np.uint8)
    for y in (40, 140, 240):  # 贴着右边的气泡，里面有字
        img[y:y + 34, 120:-10] = (220, 255, 220)
        img[y + 10:y + 24:3, W - 40:W - 14] = 20
    img[100:112:3, W - 20:W - 6] = 20  # 没有底色的字
    want = img.copy()
    img[290:360, W - 9:W - 2] = 110
    clear_bar(img, 28)
    assert np.array_equal(img, want)
