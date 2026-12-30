"""刚借到设备、点名了一个装着的应用：程序直接打开，不问模型。"""
from cyber_worker.automation.agent import named_app

PHONE = ("手机（Pixel 6）：微信、下厨房、铁路 12306、腾讯新闻、腾讯", "平板：雪球")
BORROWED = ["借用 手机（Pixel 6） 的窗口（投屏已经连好）"]


def test_the_only_app_named_is_opened_next():
    d = named_app.next_step("在手机上打开下厨房，搜红烧排骨", PHONE, BORROWED)
    assert d is not None and d.tool == "device" and d.args == {"action": "open_app", "app": "下厨房"}
    assert named_app.named("用手机上的12306看明天的车", ["铁路 12306"]) == "铁路 12306"
    assert named_app.named("打开腾讯新闻看热点", ["腾讯新闻", "腾讯"]) == "腾讯新闻"  # 短的只是长的一截


def test_anything_unclear_is_left_to_the_model():
    apps = ["微信", "下厨房", "雪球"]
    for text in ("手机上看看有什么好吃的", "打开下厨房，把菜谱发到微信", "把手机上的下厨房卸载了", "用手机浏览器看下厨房的网站",
                 "手机里那张雪球的照片找出来"):
        assert named_app.named(text, apps) == "", text


def test_only_right_after_the_device_was_borrowed():
    text = "在手机上打开下厨房"
    assert named_app.next_step(text, PHONE, []) is None
    assert named_app.next_step(text, PHONE, [*BORROWED, "打开「下厨房」"]) is None
    assert named_app.next_step(text, PHONE, ["借用 平板 的窗口"]) is None  # 这台上没装
    assert named_app.next_step(text, PHONE, ["借用 手机（Pixel 6） 失败：没连上"]) is None


def test_opening_a_phone_app_never_looks_for_a_desktop_program():
    from types import SimpleNamespace as NS

    from cyber_worker.engine import planner
    again = planner.Decision("卡住了", "open", {"target": "下厨房", "again": True})
    first = planner.Decision("换一个", "open", {"target": "下厨房"})
    phone, mac, text = NS(touch=lambda: True), NS(), "在手机上打开下厨房"

    def go(d, driver=phone, said=text, done=()):
        got = named_app.on_device(d, driver, said, PHONE, list(done))
        return got.args if got.tool == "device" else None

    assert go(again, done=["打开「下厨房」（画面没有变化）"]) == {"action": "open_app", "app": "下厨房", "again": True}
    assert go(first) == {"action": "open_app", "app": "下厨房"}
    assert go(again) == {"action": "open_app", "app": "下厨房"}      # 不是这次打开的：只切过去，不关
    assert go(first, mac) is None and go(first, said="打开下厨房") is None
    assert go(planner.Decision("", "open", {"target": "计算器"})) is None
