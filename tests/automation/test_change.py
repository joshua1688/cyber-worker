import numpy as np

from cyber_worker.automation.vision.change import Change, ChangeFeed, PixelChanges, where_in


def frame(*rects):
    img = np.full((400, 600, 3), 255, np.uint8)
    for x, y, w, h in rects:
        img[y:y + h, x:x + w] = 0
    return img


def test_a_new_block_is_boxed_where_it_appeared():
    p = PixelChanges()
    assert p.feed(frame(), t=0.0) == []
    boxes = p.feed(frame((400, 300, 120, 40)), t=0.1)
    assert len(boxes) == 1
    x, y, w, h = boxes[0]
    assert abs(x - 400) <= 8 and abs(y - 300) <= 8 and abs(w - 120) <= 16 and abs(h - 40) <= 16


def test_two_far_apart_changes_are_two_boxes_and_nothing_outside_the_dirty_rects():
    p = PixelChanges()
    p.feed(frame(), t=0.0)
    assert len(p.feed(frame((20, 20, 40, 40), (500, 300, 40, 40)), t=0.1)) == 2
    p.feed(frame(), t=0.2)
    assert len(p.feed(frame((20, 20, 40, 40), (500, 300, 40, 40)), dirty=[(0, 0, 100, 100)], t=0.3)) == 1


def test_something_that_keeps_changing_becomes_background_but_a_short_load_does_not():
    p = PixelChanges()
    t, on = 0.0, False
    p.feed(frame(), t=t)
    for _ in range(60):                       # 3 秒连着变（视频、转圈圈）：之后不再报
        t, on = t + 1 / 30, not on
        last = p.feed(frame((100, 100, 60, 60)) if on else frame(), t=t)
    for _ in range(60):
        t, on = t + 1 / 30, not on
        last = p.feed(frame((100, 100, 60, 60)) if on else frame(), t=t)
    assert last == []
    q = PixelChanges()                        # 网页加载一秒：每帧都在变，照样报
    q.feed(frame(), t=0.0)
    got = [q.feed(frame((50, 50, 20 + 10 * i, 30)), t=0.03 * i) for i in range(1, 30)]
    assert all(got)
    r = PixelChanges()                        # 静了十秒才变一下：不是噪声
    r.feed(frame(), t=0.0)
    assert r.feed(frame((300, 200, 50, 50)), t=10.0)


def test_subscribers_only_hear_changes_in_their_region_and_wait_for_quiet():
    feed, heard = ChangeFeed(), []
    feed.subscribe(lambda: (0, 0, 100, 100), heard.append)
    feed.post(Change(0.0, (500, 500, 10, 10), "pixels"))
    feed.post(Change(0.0, (50, 50, 10, 10), "pixels"))
    feed.post(Change(0.0, None, "ax", "load"))                       # 说不出位置的：都通知
    assert [c.box for c in heard] == [(50, 50, 10, 10), None]
    assert feed.wait(0, 0.01, lambda: (0, 0, 100, 100)) is True
    assert feed.wait(feed.seq, 0.01) is False
    assert feed.quiet(cap=0.05) == feed.seq


def test_where_in_names_the_part_of_the_window():
    win = (0, 0, 900, 600)
    assert where_in((800, 500, 50, 50), win) == "右下方"
    assert where_in((400, 250, 50, 50), win) == "中间"
    assert where_in((0, 0, 900, 600), win) == "整个画面"


def _bar(fill):
    img = np.full((20, 200, 3), 40, np.uint8)                 # 深色的底
    img[4:16, 0:int(200 * fill)] = (40, 40, 220)               # 红色的血条（BGR）
    return img


def test_a_health_bar_getting_shorter_or_longer_is_a_bar_change_with_its_sign():
    from cyber_worker.automation.vision.change_kind import classify
    hurt = classify(_bar(0.8), _bar(0.6))
    assert hurt.kind == "bar" and hurt.delta < 0 and "变短了" in hurt.detail and "80% → 60%" in hurt.detail
    healed = classify(_bar(0.6), _bar(0.85))
    assert healed.kind == "bar" and healed.delta > 0 and "变长了" in healed.detail


def test_a_number_that_changed_says_from_what_to_what():
    from types import SimpleNamespace as NS

    from cyber_worker.automation.vision.change_kind import classify
    before, after = np.full((30, 120, 3), 255, np.uint8), np.full((30, 120, 3), 250, np.uint8)
    read = lambda img: [NS(text="金币 120")] if img.mean() > 252 else [NS(text="金币 150")]  # noqa: E731
    got = classify(before, after, read)
    assert got.kind == "number" and got.detail == "数字 120 → 150（+30）" and got.delta == 30


def test_a_dialog_covering_plain_ground_is_something_appearing_and_back_is_disappearing():
    from cyber_worker.automation.vision.change_kind import classify
    plain = np.full((200, 300, 3), 245, np.uint8)
    dialog = plain.copy()
    cv2 = __import__("cv2")
    cv2.rectangle(dialog, (20, 20), (280, 180), (255, 255, 255), -1)
    cv2.rectangle(dialog, (20, 20), (280, 180), (60, 60, 60), 2)
    for y in range(50, 170, 20):
        cv2.putText(dialog, "Sign in to continue", (35, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (20, 20, 20), 1)
    assert classify(plain, dialog).kind == "appear"
    assert classify(dialog, plain).kind == "disappear"


def test_content_that_only_shifted_is_a_move():
    from cyber_worker.automation.vision.change_kind import classify
    rng = np.random.default_rng(1)
    page = (rng.random((300, 200)) * 255).astype(np.uint8)
    page = np.dstack([__import__("cv2").GaussianBlur(page, (5, 5), 0)] * 3)
    got = classify(page[40:240], page[0:200])                  # 内容往下挪了 40
    assert got.kind == "move" and "往下挪了" in got.detail
