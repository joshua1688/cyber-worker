"""设备上的控件树 → 画面上的各项；滚轮选择器按读数拨到位。"""
from types import SimpleNamespace

import numpy as np
import pytest

from cyber_worker.automation.act import picker_wheel as pw
from cyber_worker.automation.io.android import ui_tree as ut
from cyber_worker.engine.planner.checks import Rejected
from cyber_worker.engine.planner.tools.screen import by_words

SIZE = (1000, 2000)


def node(parent, kind, box, text="", desc="", flags=0):
    return [parent, kind, text, desc, "", "", box, flags]


def window(nodes, type=1, layer=1, box=(0, 0, 1000, 2000)):
    return {"type": type, "layer": layer, "package": "app", "box": list(box), "nodes": nodes}


def test_a_row_is_named_by_the_words_inside_and_keeps_its_own_button():
    got = ut.items(ut.parse({"windows": [window([
        node(-1, "FrameLayout", [0, 0, 1000, 2000]),
        node(0, "LinearLayout", [0, 200, 1000, 350], flags=ut.CLICKABLE),
        node(1, "TextView", [20, 210, 600, 260], "闹钟"),
        node(1, "TextView", [20, 270, 600, 320], "每天"),
        node(1, "Switch", [800, 220, 950, 330], flags=ut.CLICKABLE | ut.CHECKABLE | ut.CHECKED),
        node(0, "TextView", [20, 400, 600, 460], "没有更多了")])]}), SIZE)
    assert [i.label for i in got] == ["闹钟 每天", "「闹钟 每天」的开关", "没有更多了"]
    assert got[1].flags & ut.CHECKED


def test_words_repeated_inside_a_button_are_listed_once():
    got = ut.items(ut.parse({"windows": [window([
        node(-1, "FrameLayout", [0, 0, 1000, 2000]),
        node(0, "LinearLayout", [0, 100, 200, 300], desc="评论20，按钮", flags=ut.CLICKABLE),
        node(1, "FrameLayout", [0, 100, 200, 200], desc="评论20，按钮", flags=ut.CLICKABLE),
        node(1, "TextView", [50, 220, 150, 280], "20")])]}), SIZE)
    assert [(i.label, i.box) for i in got] == [("评论20，按钮", (0, 100, 200, 300))]


def tap_of(nodes):
    got = ut.items(ut.parse({"windows": [window([node(-1, "FrameLayout", [0, 0, 1000, 2000]), *nodes])]}), SIZE)
    return got[0].tap


def test_a_tap_goes_to_the_icon_not_the_blank_around_it():
    """竖排的图标 + 数字：点图标。图标外面那层自己也能点（盖着正中间），照样是这个按钮，不躲到角上去点。"""
    assert tap_of([node(0, "LinearLayout", [820, 1351, 980, 1528], desc="评论682，按钮", flags=ut.CLICKABLE),
                   node(1, "FrameLayout", [820, 1351, 980, 1488], flags=ut.CLICKABLE),
                   node(2, "ImageView", [853, 1372, 948, 1467]),
                   node(1, "TextView", [875, 1467, 926, 1504], "682")]) == (853, 1372, 948, 1467)


def test_a_tap_keeps_off_another_button_inside():
    row = node(0, "LinearLayout", [0, 200, 1000, 400], flags=ut.CLICKABLE)
    name = node(1, "TextView", [220, 220, 600, 270], "视频标题")
    cover = node(1, "ImageView", [0, 200, 200, 400])
    assert tap_of([row, name, node(1, "ImageView", [850, 210, 990, 390], flags=ut.CLICKABLE)]) == (220, 220, 600, 270)
    play = node(1, "ImageView", [70, 270, 130, 330], flags=ut.CLICKABLE)
    assert tap_of([row, cover, name, play]) == (220, 220, 600, 270)  # 封面正中间压着播放键：不点封面
    assert tap_of([row, cover, name]) == (0, 200, 200, 400)


def test_a_card_is_not_tapped_on_the_named_button_in_its_middle():
    tap = tap_of([node(0, "FrameLayout", [0, 200, 400, 600], flags=ut.CLICKABLE),
                  node(1, "TextView", [20, 210, 300, 260], "小乌咔哇"),
                  node(1, "FrameLayout", [0, 350, 400, 450], flags=ut.CLICKABLE),
                  node(3, "TextView", [150, 360, 250, 440], "关注")])
    assert tap == (20, 210, 300, 260)


def test_a_button_with_nothing_inside_is_tapped_as_a_whole():
    assert tap_of([node(0, "Button", [0, 300, 200, 400], "确定", flags=ut.CLICKABLE)]) is None


def test_bars_and_covered_things_are_left_out():
    page = window([node(-1, "FrameLayout", [0, 0, 1000, 2000]),
                   node(0, "Button", [0, 300, 200, 400], "上面的", flags=ut.CLICKABLE),
                   node(0, "Button", [0, 1500, 200, 1600], "被盖住的", flags=ut.CLICKABLE)])
    sheet = window([node(-1, "FrameLayout", [0, 1200, 1000, 2000]),
                    node(0, "Button", [0, 1700, 200, 1800], "确定", flags=ut.CLICKABLE)], layer=2, box=(0, 1200, 1000, 2000))
    bar = window([node(-1, "TextView", [0, 0, 300, 80], "12:00")], type=ut.SYSTEM, layer=3, box=(0, 0, 1000, 80))
    assert [i.label for i in ut.items(ut.parse({"windows": [page, sheet, bar]}), SIZE)] == ["上面的", "确定"]


class Wheel:
    """假滚轮：一行 40 点，露出 5 行，拖动后停在最近的一行。"""

    def __init__(self, values, at, loop=False):
        self.values, self.at, self.loop, self.drags = values, at, loop, 0

    def read(self):
        out = []
        for k in range(-2, 3):
            i = self.at + k
            if self.loop or 0 <= i < len(self.values):
                out.append(pw.Row(self.values[i % len(self.values)], 500.0 + k * 40))
        return out

    def drag(self, points):
        self.drags += 1
        at = self.at - round(points / 40)
        self.at = at % len(self.values) if self.loop else min(len(self.values) - 1, max(0, at))

    def turn(self, value):
        return pw.turn_to(value, self.read, self.drag, 500.0, 200.0, 40.0, sleep=lambda s: None)


@pytest.mark.parametrize("loop", [False, True])
@pytest.mark.parametrize(("at", "value", "shown"), [(50, "7", "07"), (3, "45", "45"), (58, "01", "01"), (20, "20", "20")])
def test_number_wheels_land_on_the_value(loop, at, value, shown):
    w = Wheel([f"{i:02d}" for i in range(60)], at, loop)
    assert w.turn(value) == shown and w.values[w.at] == shown


def test_word_wheels_search_both_ways():
    cities = ["北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "西安", "南京", "长沙", "青岛", "厦门"]
    assert Wheel(cities, 9).turn("上海") == "上海"
    with pytest.raises(pw.PickerError, match="没拨到「拉萨」"):
        Wheel(cities, 5).turn("拉萨")


def test_values_with_and_without_units():
    assert pw.same("07", "7时") and pw.same("12月", "12") and not pw.same("12月", "12日") and not pw.same("7", "17")


def test_target_can_be_part_of_the_words():
    screen = (("e1", "设置"), ("e2", "新建闹钟 每天"), ("e3", "删除 一"), ("e4", "删除 二"))
    assert by_words({"target": "新建闹钟"}, screen)["target"] == "e2"
    assert by_words({"target": "设置"}, screen)["target"] == "设置"
    assert by_words({"target": "没有的"}, screen)["target"] == "没有的"
    with pytest.raises(Rejected, match=r"e3.*e4"):
        by_words({"target": "删除"}, screen)


def test_the_finger_always_starts_inside_the_wheel():
    for points in (-400, -60, 60, 400):
        start, end = pw.stroke(points, 500.0, 100.0)
        assert 400 < start < 600 and end - start == points


def test_rows_outside_the_wheel_are_not_on_screen():
    """网页里滚出框外的行也报在控件树里：不列；点偏到框外的也找得到这一列的滚轮。"""
    windows = ut.parse({"windows": [window([
        node(-1, "WebView", [0, 0, 1000, 2000], flags=ut.SCROLLABLE),
        node(0, "View", [50, 400, 300, 600], flags=ut.SCROLLABLE),
        node(1, "TextView", [50, 450, 300, 550], "2000年"),
        node(1, "TextView", [50, 750, 300, 850], "2003年")])]})
    assert [i.label for i in ut.items(windows, SIZE)] == ["2000年"]
    for y in (500, 780):
        assert ut.picker_at(windows, 100, y, 1000).box == (50, 400, 300, 600)
    assert ut.picker_at(windows, 600, 500, 1000) is None and ut.picker_at(windows, 100, 1500, 1000) is None


def test_a_covered_control_is_tapped_where_it_shows():
    """评论输入面板：「返回」是铺满屏幕的透明层，正中间压着表情排；列出来的先后和画的先后相反。"""
    def drawn(*a, order, **k):
        return [*node(*a, **k), order]
    w = window([drawn(-1, "FrameLayout", [0, 0, 1000, 2000], order=0),
                drawn(0, "FrameLayout", [0, 0, 1000, 2000], order=2),
                drawn(1, "View", [0, 0, 1000, 2000], desc="返回，按钮", flags=ut.CLICKABLE, order=1),
                drawn(1, "LinearLayout", [0, 900, 1000, 2000], flags=ut.CLICKABLE, order=2),
                drawn(3, "ImageView", [450, 950, 550, 1050], desc="[鼓掌]", flags=ut.CLICKABLE, order=1),
                drawn(0, "ImageView", [900, 700, 1000, 800], desc="关闭", flags=ut.CLICKABLE, order=1)])
    got = {i.label: i for i in ut.items(ut.parse({"windows": [w]}), SIZE)}
    assert got["返回，按钮"].tap == (0, 0, 1000, 900)
    assert got["[鼓掌]"].tap is None and got["关闭"].tap is None  # 没被盖的照旧；整个在透明层下面的没有露出来的


def test_a_server_without_drawing_order_still_works():
    got = ut.items(ut.parse({"windows": [window([node(-1, "Button", [0, 0, 300, 200], "确定", flags=ut.CLICKABLE)])]}), SIZE)
    assert got[0].label == "确定" and got[0].tap is None


def test_a_fully_covered_control_says_so():
    def drawn(*a, order, **k):
        return [*node(*a, **k), order]
    w = window([drawn(-1, "FrameLayout", [0, 0, 1000, 2000], order=0),
                drawn(0, "Button", [100, 1500, 400, 1600], "发送", flags=ut.CLICKABLE, order=1),
                drawn(0, "LinearLayout", [0, 1400, 1000, 1900], flags=ut.CLICKABLE, order=2),
                drawn(2, "TextView", [10, 1410, 300, 1450], "表情", order=1),
                drawn(0, "LinearLayout", [0, 100, 1000, 300], "一行", flags=ut.CLICKABLE, order=3),
                drawn(4, "Button", [0, 100, 1000, 300], "行里的按钮", flags=ut.CLICKABLE, order=1)])
    got = {i.label: i for i in ut.items(ut.parse({"windows": [w]}), SIZE)}
    assert got["发送"].covered and got["发送"].tap is None
    assert not got["表情"].covered and not got["一行"].covered  # 自己里面的按钮压着不算


def test_bare_numbers_and_icons_are_named_by_their_resource_names():
    """竖版视频右边那一排只有数字：分不清哪个是评论，点错就替用户收藏了。"""
    from cyber_worker.automation.io.android import res_names
    assert res_names.purpose("tv.app:id/comment_text") == "评论" and res_names.purpose("app:id/btnShare") == "分享"
    assert res_names.purpose("app:id/comment_like_count") == "点赞" and res_names.purpose("app:id/feedback_a1b") == ""

    def node(parent, kind, text, res, box, flags=0):
        return [parent, kind, text, "", "", res, box, flags, 0]
    full = [0, 0, 1000, 2000]
    nodes = [node(-1, "FrameLayout", "", "", full),
             node(0, "FrameLayout", "", "", [900, 1000, 1000, 1200], ut.CLICKABLE),
             node(1, "ImageView", "", "app:id/comment_icon", [900, 1000, 1000, 1100]),
             node(1, "TextView", "38", "app:id/comment_text", [900, 1100, 1000, 1200]),
             node(0, "TextView", "1.2万", "app:id/favorite_text", [900, 1300, 1000, 1400]),
             node(0, "ImageView", "", "app:id/top_back", [0, 100, 100, 200], ut.CLICKABLE),
             node(0, "TextView", "发条评论", "app:id/comment_input", [0, 1900, 500, 2000], ut.CLICKABLE),
             node(0, "ImageView", "", "app:id/qx7", [500, 1900, 600, 2000], ut.CLICKABLE)]
    tree = ut.parse({"windows": [{"type": 1, "layer": 1, "package": "app", "box": full, "nodes": nodes}]})
    assert {i.label for i in ut.items(tree, (1000, 2000))} == {"评论 38", "收藏 1.2万", "返回（图标）", "发条评论", ""}


def browser(*inside, kind="FrameLayout", name="网页视图", keyboard=False):
    """手机浏览器：地址栏有名字，网页是一块写着「网页视图」的空壳。"""
    ws = [window([node(-1, "FrameLayout", [0, 0, 1000, 2000]),
                  node(0, "EditText", [100, 100, 700, 200], "例子.com", flags=ut.EDITABLE | ut.CLICKABLE),
                  node(0, kind, [0, 50, 1000, 2000], desc=name), *inside])]
    if keyboard:
        ws.append(window([node(-1, "FrameLayout", [0, 1300, 1000, 2000])],
                         type=ut.INPUT_METHOD, layer=9, box=(0, 1300, 1000, 2000)))
    return ut.parse({"windows": ws})


def test_a_web_page_that_reports_nothing_is_a_blank():
    assert ut.blanks(browser(), SIZE) == [(0, 50, 1000, 2000)]
    assert ut.blanks(browser(keyboard=True), SIZE) == [(0, 50, 1000, 1300)]  # 键盘挡住的不认
    top = node(0, "Button", [800, 1700, 950, 1850], "回顶部", flags=ut.CLICKABLE)
    assert ut.blanks(browser(top), SIZE) == [(0, 50, 1000, 2000)]


def test_pages_with_words_pictures_and_backdrops_are_not_blank():
    assert ut.blanks(browser(node(2, "TextView", [20, 300, 600, 360], "你好")), SIZE) == []
    assert ut.blanks(browser(kind="SurfaceView"), SIZE) == []
    assert ut.blanks(browser(node(0, "TextView", [20, 300, 600, 360], "你好"), kind="View", name=""), SIZE) == []


def test_blank_parts_are_filled_from_the_picture():
    from cyber_worker.automation.io.mac.app_device_tree import DeviceTreeMixin
    from cyber_worker.automation.io.mac.ax import Spot

    long = "写一条留言" * 6
    tree = browser(node(0, "Button", [800, 1700, 950, 1850], long, flags=ut.CLICKABLE))
    phone = DeviceTreeMixin()
    phone._device_windows = lambda: (tree, SimpleNamespace(rect=(0, 0, 500, 1000), size=SIZE))
    phone._pictured = lambda _only=None: [(Spot(rect, text), text) for rect, text in (
        ((60, 60, 200, 30), "例子.com"), ((100, 600, 300, 50), "开始匹配"), ((405, 860, 60, 40), "写一条"))]
    phone.capture, phone._bounds = lambda: np.zeros((1000, 500, 3), np.uint8), lambda: (0, 0, 500, 1000)
    assert [label for _, label in phone._device_spots()] == ["输入框：例子.com", "开始匹配", long]


def test_a_date_strip_that_reports_nothing_is_marked_by_its_ground():
    from cyber_worker.automation.io.mac.app_device_tree import DeviceTreeMixin

    days = ["今天 12.26", "周日 12.27", "周一 12.28", "周二 12.29", "周三 12.30"]
    tree = ut.parse({"windows": [window([
        node(-1, "FrameLayout", [0, 0, 1000, 2000]),
        *(node(0, "TextView", [i * 200, 100, i * 200 + 200, 200], d, flags=ut.CLICKABLE) for i, d in enumerate(days)),
        node(0, "TextView", [20, 400, 900, 460], "17:34 上海松江 20:14 南京南 二等候补")])]})
    shot = np.full((1000, 500, 3), (60, 150, 250), np.uint8)
    shot[50:100, 100:200] = 255
    phone = DeviceTreeMixin()
    phone._device_windows = lambda: (tree, SimpleNamespace(rect=(0, 0, 500, 1000), size=SIZE))
    phone.capture, phone._bounds = lambda: shot, lambda: (0, 0, 500, 1000)
    labels = [label for _, label in phone._device_spots()]
    assert labels[:5] == [days[0], "周日 12.27（选中）", *days[2:]]


def test_scrolling_step_after_step_asks_for_the_scroll_area_once(monkeypatch):
    """读长内容时一下接一下滚的是同一块：不每下都问（手机忙时问一次等十秒）；问不到就沿用刚才那块。"""
    from cyber_worker.automation.io.mac import app_touch
    clock, asked = [100.0], []
    monkeypatch.setattr(app_touch.time, "monotonic", lambda: clock[0])
    found = SimpleNamespace(box=(0, 100, 500, 1000), avoid=(), system=False, start=None)
    monkeypatch.setattr(app_touch.scroll_area, "find", lambda *a, **k: found)
    tree = [([], SimpleNamespace(rect=(0, 0, 500, 1000), size=(500, 1000)))]
    phone = SimpleNamespace(_area_seen=None, _streak=True, _on_window=lambda box, sink: box,
                            _device_windows=lambda: asked.append(clock[0]) or tree[0])
    area = lambda: app_touch.TouchMixin._scroll_area(phone, "down")  # noqa: E731
    first = area()
    for _ in range(5):
        clock[0] += 3
        assert area() == first
    assert len(asked) == 1
    clock[0] += 30
    tree[0] = None
    assert area() == first and len(asked) == 2
    phone._streak = False
    clock[0] += 3
    assert area() is None and len(asked) == 3  # 平常的一划照旧现问


def test_a_precise_drag_rests_long_enough_not_to_be_a_fling():
    import random

    from cyber_worker.automation.act import human
    assert min(human.settle_hold(random.Random(i)) for i in range(300)) >= 0.1


def test_markup_and_invisible_characters_never_reach_a_name():
    from cyber_worker.automation.io.android.ui_tree import clean
    assert clean("<font color='@Color_Text_Brand'>杭州</font>东站") == "杭州东站"
    assert clean("第一行<br/>第二行") == "第一行 第二行"
    assert clean("应\u200b用\u200b名称") == "应用名称"
    assert clean("3 < 5 且 5 > 3") == "3 < 5 且 5 > 3"


def test_a_nameless_search_bar_with_buttons_inside_is_listed_by_what_it_is_for():
    def one(parent, kind, res, box, flags=0):
        return [parent, kind, "", "", "", res, box, flags, 0]
    nodes = [one(-1, "FrameLayout", "", [0, 0, 1000, 2000]),
             one(0, "LinearLayout", "app:id/search_bar_container", [0, 100, 1000, 240], ut.CLICKABLE),
             one(1, "RelativeLayout", "app:id/left_menu", [0, 100, 140, 240], ut.CLICKABLE),
             one(1, "ImageView", "", [170, 150, 210, 190]),
             one(0, "LinearLayout", "app:id/comment_list", [0, 300, 1000, 1200], ut.CLICKABLE),
             one(4, "RelativeLayout", "app:id/x", [0, 300, 140, 440], ut.CLICKABLE)]
    got = {i.label: i for i in ut.items(ut.parse({"windows": [window(nodes)]}), SIZE)}
    assert got["搜索（图标）"].tap == (170, 150, 210, 190)
    assert "菜单（图标）" in got and "评论（图标）" not in got     # 一大块内容不是一条


def test_everything_behind_a_dialog_with_a_scrim_cannot_be_tapped():
    full = [0, 0, 1000, 2000]

    def labels(dialog):
        page = [node(-1, "FrameLayout", full),
                node(0, "TextView", [0, 100, 300, 200], "公共交通", flags=ut.CLICKABLE),
                node(0, "TextView", [0, 300, 900, 400], "39 分钟"),
                node(0, "RelativeLayout", full, flags=ut.CLICKABLE), *dialog]
        return {i.label: i.covered for i in ut.items(ut.parse({"windows": [window(page)]}), SIZE)}
    asked = labels([node(3, "TextView", [200, 800, 800, 900], "需要打开定位"),
                    node(3, "TextView", [200, 1200, 500, 1300], "暂不开启", flags=ut.CLICKABLE)])
    assert asked == {"公共交通": True, "39 分钟": False, "需要打开定位": False, "暂不开启": False}
    video = labels([node(3, "TextView", [0, 0, 200, 80], "返回", flags=ut.CLICKABLE),
                    node(3, "TextView", [800, 1900, 1000, 2000], "全屏", flags=ut.CLICKABLE)])
    assert not video["公共交通"]                              # 按钮散在四边的透明层：下面的照点


def test_a_failed_service_is_tried_again_soon_and_then_less_often(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(ut.time, "monotonic", lambda: now[0])
    c = ut.UiTreeClient(SimpleNamespace(serial="x"))
    asked = []

    def broken(_request=b"T"):
        asked.append(now[0])
        raise ConnectionError("断开了")

    monkeypatch.setattr(c, "_ask", broken)
    assert c.windows() is None and len(asked) == 2
    now[0] += ut.RETRY_FIRST - 0.1
    assert c.windows() is None and len(asked) == 2, "还没到时候"
    now[0] += 0.2
    assert c.windows() is None and len(asked) == 4
    now[0] += ut.RETRY_FIRST + 0.1
    assert c.windows() is None and len(asked) == 4, "接连不行就隔得更久"
    now[0] += ut.RETRY_AFTER
    monkeypatch.setattr(c, "_ask", lambda *_a: {"windows": []})
    assert c.windows() == [] and c._pause == ut.RETRY_FIRST


def test_a_read_cut_off_by_a_page_change_is_asked_again_on_the_same_service(monkeypatch):
    c, answers, closed = ut.UiTreeClient(SimpleNamespace(serial="x")), [{}, {"windows": []}], []
    monkeypatch.setattr(c, "_ask", lambda *_a: answers.pop(0))
    monkeypatch.setattr(c, "_close", lambda: closed.append(1))
    assert c.windows() == [] and not closed


def test_a_picture_named_by_its_address_has_no_name():
    def named(kind, text):
        return ut.Node(kind, text, "", "", (0, 0, 9, 9), 0).label

    assert named("Image", "https://cdn.a.cn/x.png") == ""
    assert named("Image", "PalmPilot") == "PalmPilot"
    assert named("TextView", "https://a.cn") == "https://a.cn"
