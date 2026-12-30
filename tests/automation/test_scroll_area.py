"""手指在哪块里划：只在真正能滚的控件露出来的范围里起手，和标准做法（UiScrollable）一样。"""
import random

import pytest

from cyber_worker.automation.act import actions, gestures
from cyber_worker.automation.io.android import scroll_area as sa
from cyber_worker.automation.io.android import ui_tree as ut

SIZE = (1080, 2400)


def node(parent, kind, box, flags=0):
    return [parent, kind, "", "", "", "", box, flags]


def window(nodes, type=1, layer=1, box=(0, 0, 1080, 2400)):
    return {"type": type, "layer": layer, "package": "app", "box": list(box), "nodes": nodes}


NAV = window([node(-1, "FrameLayout", [0, 2274, 1080, 2400])], ut.SYSTEM, 9, (0, 2274, 1080, 2400))
# 视频上面盖着评论区：翻视频的页面和评论列表都报能滚
COMMENTS = window([node(-1, "FrameLayout", [0, 0, 1080, 2400]),
                   node(0, "ViewPager", [0, 0, 1080, 2145], ut.SCROLLABLE),
                   node(1, "FrameLayout", [0, 0, 1080, 2145]),
                   node(0, "RecyclerView", [0, 1015, 1080, 2400], ut.SCROLLABLE),
                   node(3, "FrameLayout", [0, 1015, 1080, 1300]),
                   node(3, "FrameLayout", [0, 1300, 1080, 1700])])


def find(*windows, vertical=True, at=None):
    return sa.find(ut.parse({"windows": list(windows)}), SIZE, vertical, at)


def test_a_sheet_on_top_is_what_gets_scrolled():
    assert find(COMMENTS, NAV).box == (0, 1015, 1080, 2274)  # 不是下面的视频，也不伸到导航条
    assert find(COMMENTS, NAV, vertical=False) is None       # 评论列表不能横着滚


def test_a_title_above_the_list_does_not_pick_the_page_under_the_sheet():
    assert find(COMMENTS, NAV, at=(540, 957)) is None  # 「2064条评论」这行标题：在评论区上，不在列表里
    assert find(COMMENTS, NAV, at=(540, 1500)).box == (0, 1015, 1080, 2274)


def test_without_the_sheet_the_feed_itself_is_scrolled():
    feed = window(COMMENTS["nodes"][:3])
    assert find(feed, NAV).box == (0, 0, 1080, 2145)


def test_the_keyboard_is_not_part_of_the_list():
    keys = window([node(-1, "FrameLayout", [0, 1600, 1080, 2400])], ut.INPUT_METHOD, 8, (0, 1600, 1080, 2400))
    assert find(COMMENTS, keys, NAV).box == (0, 1015, 1080, 1600)


def test_a_dialog_covering_everything_hides_the_list_under_it():
    dialog = window([node(-1, "FrameLayout", [0, 0, 1080, 2400])], layer=5)
    assert find(COMMENTS, dialog, NAV) is None


def test_sideways_rows_are_told_from_the_page():
    page = window([node(-1, "ScrollView", [0, 0, 1080, 2400], ut.SCROLLABLE | ut.SCROLL_DOWN),
                   node(0, "RecyclerView", [0, 300, 1080, 800], ut.SCROLLABLE),
                   node(1, "Card", [0, 300, 500, 800]), node(1, "Card", [500, 300, 1000, 800]),
                   node(0, "SeekBar", [100, 1500, 980, 1560], ut.SLIDER)])
    got = find(page)
    assert got.box == (0, 0, 1080, 2400) and got.avoid == ((100, 1500, 980, 1560),)
    assert find(page, vertical=False).box == (0, 300, 1080, 800)
    assert find(page, vertical=False, at=(500, 2000)) is None


@pytest.mark.parametrize("direction", ["up", "down"])
@pytest.mark.parametrize("fling", [True, False])
def test_every_touch_stays_inside_the_area_and_off_what_must_not_be_pressed(direction, fling):
    area = (0.0, 400.0, 450.0, 500.0)
    bar = (0.0, 700.0, 450.0, 60.0) if direction == "down" else (0.0, 540.0, 450.0, 60.0)
    for seed in range(60):
        seq = gestures.scroll_swipes(direction, 200.0, area, random.Random(seed), fling=fling, avoid=[bar])
        points = [(a.x, a.y) for a in seq.actions if isinstance(a, actions.PointerMove)]
        assert all(0 <= x <= 450 and 400 <= y <= 900 for x, y in points)
        assert not bar[1] <= points[0][1] <= bar[1] + bar[3]


def test_a_list_peeking_out_under_a_video_is_where_the_finger_starts():
    """评论列表只露出一点、上面是视频：在视频上划带不动，要从列表上起手，整页才往上收。"""
    page = window([node(-1, "FrameLayout", [0, 0, 1080, 2400]),
                   node(0, "ScrollView", [0, 128, 1080, 2274], ut.SCROLLABLE),
                   node(1, "FrameLayout", [0, 128, 1080, 1800]),
                   node(1, "RecyclerView", [0, 1923, 1080, 2274], ut.SCROLLABLE),
                   node(3, "FrameLayout", [0, 1923, 1080, 2200])])
    got = find(page, NAV)
    assert got.box == (0, 128, 1080, 2274) and got.start == (0, 1923, 1080, 2274) and got.avoid == ((0, 128, 1080, 1923),)
    area, above, at = (0.0, 128.0, 1080.0, 2146.0), (0.0, 128.0, 1080.0, 1795.0), (540.0, 2098.0)
    for seed in range(30):
        seq = gestures.scroll_swipes("down", 750.0, area, random.Random(seed), at=at, avoid=[above])
        first = next(a for a in seq.actions if isinstance(a, actions.PointerMove))
        assert first.y > 1923


def _list(flags, kind="GridView", outer=0):
    from cyber_worker.automation.io.android import ui_tree as ut
    full = [0, 0, 1000, 2000]
    nodes = [[-1, "ScrollView", "", "", "", "", full, ut.SCROLLABLE | outer],
             [0, "ViewPager", "", "", "", "", full, ut.SCROLLABLE | ut.FORWARD | ut.BACKWARD],
             [1, kind, "", "", "", "", full, ut.SCROLLABLE | flags],
             [2, "TextView", "第一条", "", "", "", [0, 0, 1000, 300], 0],
             [2, "TextView", "第二条", "", "", "", [0, 300, 1000, 600], 0]]
    return ut.parse({"windows": [{"type": 1, "layer": 1, "package": "app", "box": full, "nodes": nodes}]})


def test_the_end_is_what_the_app_itself_reports():
    from cyber_worker.automation.io.android import scroll_area
    from cyber_worker.automation.io.android import ui_tree as ut
    size = (1000, 2000)
    assert scroll_area.ended(_list(ut.FORWARD), size, "up")                      # 只能往后：在顶上
    assert not scroll_area.ended(_list(ut.FORWARD), size, "down")
    assert not scroll_area.ended(_list(ut.FORWARD | ut.BACKWARD), size, "up")
    assert not scroll_area.ended(_list(ut.FORWARD, outer=ut.BACKWARD), size, "up")  # 外面那层还能往上收
    assert not scroll_area.ended(_list(0), size, "up")                           # 什么都没报：不知道
    assert scroll_area.left(_list(ut.FORWARD | ut.BACKWARD), size) == (True, True)
    assert scroll_area.left(_list(0), size) is None
