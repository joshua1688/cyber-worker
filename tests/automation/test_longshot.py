"""长截图：一屏屏滚着截的图拼回一张，不重不漏。"""

import numpy as np

from cyber_worker.automation.vision.longshot import Long

W, VIEW, HEAD, FOOT = 300, 400, 40, 30


def page(height=2000, seed=1):
    rng = np.random.default_rng(seed)
    return rng.integers(0, 255, (height, W, 3), dtype=np.uint8)


def frames(content, tops):
    """窗口里看到的样子：顶上标题栏和底下输入框不动，中间是内容从 top 开始的一段。"""
    head = np.full((HEAD, W, 3), 200, np.uint8)
    foot = np.full((FOOT, W, 3), 90, np.uint8)
    body = VIEW - HEAD - FOOT
    return [np.vstack([head, content[t:t + body], foot]) for t in tops]


def test_overlapping_frames_join_into_the_whole_page():
    content = page()
    body = VIEW - HEAD - FOOT
    tops = [*range(0, len(content) - body, 250), len(content) - body]
    long = Long()
    added = [long.add(f) for f in frames(content, tops)]
    got = long.image()
    assert long.gaps == 0 and all(a > 0 for a in added)
    assert got.shape[0] == HEAD + len(content)  # 标题栏只留一份，输入框不要
    assert np.array_equal(got[HEAD:], content)


def test_a_frame_that_did_not_move_adds_nothing():
    content = page()
    shots = frames(content, [0, 250, 250])
    long = Long()
    assert [long.add(f) > 0 for f in shots] == [True, True, False]


def test_scrolling_up_puts_older_content_on_top():
    content = page(1200)
    body = VIEW - HEAD - FOOT
    tops = [len(content) - body, 600, 350, 100, 0]  # 聊天记录：从最新的往上翻
    long = Long(down=False)
    for f in frames(content, tops):
        long.add(f)
    assert long.gaps == 0 and np.array_equal(long.image()[HEAD:], content)


def test_a_jump_with_no_overlap_is_kept_and_counted():
    content = page()
    long = Long()
    for f in frames(content, [0, 900]):
        long.add(f)
    assert long.gaps == 1 and long.image().shape[0] == HEAD + 2 * (VIEW - HEAD - FOOT)


def test_one_frame_is_just_that_frame():
    shot = frames(page(), [0])[0]
    long = Long()
    long.add(shot)
    assert np.array_equal(long.image(), shot)


def test_repeating_content_is_never_lost_and_says_it_is_unsure():
    """一样的几行刷了好几屏：从画面上分不出滚了多少，宁可重几行也不漏，并说拿不准。"""
    block = page(120, seed=5)  # 这 120 行一直重复
    content = np.vstack([page(200, seed=6), *[block] * 12, page(200, seed=7)])
    body = VIEW - HEAD - FOOT
    tops = [*range(0, len(content) - body, 300), len(content) - body]
    long = Long()
    for f in frames(content, tops):
        long.add(f)
    got = long.image()[HEAD:]
    assert len(got) >= len(content) and long.unsure > 0
    assert np.array_equal(got[:200], content[:200]) and np.array_equal(got[-200:], content[-200:])


def test_photos_redrawn_a_shade_different_still_join():
    """照片每次重画明暗差一两个色阶：还是同一个位置，不算没接上。"""
    content = page()
    a, b = frames(content, [0, 250])
    b = b.copy()
    b[HEAD:VIEW - FOOT] = np.clip(b[HEAD:VIEW - FOOT].astype(int) + 2, 0, 255).astype(np.uint8)  # 整块亮了 2 个色阶
    long = Long()
    long.add(a)
    long.add(b)
    assert long.gaps == 0 and long.shift == 250


def test_a_plain_overlap_joins_where_the_scroll_said_it_would():
    """重叠处几乎是空白（字很少），按图样搜不到：按滚的距离估的位置核对，对上了就接。"""
    content = np.full((2000, W, 3), 30, np.uint8)
    content[::37, :] = 33                    # 深色底上淡淡几条线：图样搜不出位置
    content[1200:1300] = page(100, seed=2)  # 上一屏露出来的一条动态
    content[1600:1700] = page(100, seed=3)  # 这一屏新露出来的一条
    a, b = frames(content, [1150, 1430])   # 重叠的那 50 行是空白
    plain = Long()
    plain.add(a)
    plain.add(b)
    assert plain.gaps == 1                   # 不知道滚了多少：接不上
    long = Long()
    long.add(a)
    long.add(b, expect=280)
    assert long.gaps == 0 and long.shift == 280


def test_a_video_changing_in_the_overlap_still_joins_where_the_scroll_said():
    """重叠的那截正好是一段视频，滚的时候它在加载、换了样子：其余部分对上了就按滚的距离接上（拿不准）。"""
    content = np.full((2000, W, 3), 30, np.uint8)
    content[::9, :] = page(2000)[::9, :]               # 背景上零零碎碎的字
    a, b = frames(content, [500, 780])
    b = b.copy()
    b[HEAD:HEAD + 50, 100:180] = page(50, seed=4)[:, :80]  # 重叠处的视频换了一帧
    a = a.copy()
    a[VIEW - FOOT - 50:VIEW - FOOT, 100:180] = page(50, seed=5)[:, :80]
    long = Long()
    long.add(a)
    long.add(b, expect=280)
    assert long.gaps == 0 and long.shift == 280


def test_a_translucent_window_rim_does_not_hide_the_fixed_bars():
    """窗口最外面几行半透明，跟着背后的画面变：标题栏、输入框照样认得出是不动的，前后两屏接得上。"""
    rng = np.random.default_rng(3)
    page = rng.integers(0, 255, (900, 200, 3), dtype=np.uint8)
    bar, box = np.full((60, 200, 3), 30, np.uint8), np.full((80, 200, 3), 40, np.uint8)

    def view(top: int, rim: int) -> np.ndarray:
        shot = np.vstack([bar, page[top:top + 400], box])
        shot[:4] = shot[-3:] = rim
        return shot
    long = Long(down=False, whole=True)
    long.add(view(300, 20))
    assert long.add(view(120, 90)) == 180
    assert long.gaps == 0 and long.image().shape[0] == 60 + 400 + 180
