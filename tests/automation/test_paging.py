"""刷视频、翻图：翻到第几个由程序数；列表里滚、往回翻、弹回原处都不算。"""
from types import SimpleNamespace

from cyber_worker.automation.agent.paging import PageCount, scroll_target, wanted_pages, watch
from cyber_worker.automation.io.android import pager
from cyber_worker.automation.io.android import ui_tree as ut

SIZE = (1000, 2000)


def node(parent, kind, box, text="", flags=0, order=0):
    return [parent, kind, text, "", "", "", box, flags, order]


def screen(words, sheet=False, kind="ViewPager"):
    full = [0, 0, 1000, 2000]
    nodes = [node(-1, "FrameLayout", full), node(0, "CustomViewPager", full, flags=ut.SCROLLABLE), node(1, "FrameLayout", full),
             node(2, "TextView", [0, 1900, 200, 2000], "首页"), node(2, kind, [0, 0, 1000, 1900], flags=ut.SCROLLABLE),
             node(4, "FrameLayout", [0, 0, 1000, 1900])]
    nodes += [node(5, "TextView", [0, 100 * i, 300, 100 * i + 80], w) for i, w in enumerate(words, 1)]
    if sheet:
        nodes += [node(0, "RecyclerView", [0, 900, 1000, 1900], flags=ut.SCROLLABLE, order=9)]
        at = len(nodes) - 1
        nodes += [node(at, "TextView", [0, 900 + 200 * i, 1000, 1100 + 200 * i], f"评论{i}") for i in range(4)]
    return ut.parse({"windows": [{"type": 1, "layer": 1, "package": "app", "box": full, "nodes": nodes}]})


class Phone:
    def __init__(self, *feed):
        self.feed, self.i, self.sheet = feed, 0, False

    def page_shown(self, way):
        return pager.page_at(screen(self.feed[self.i], self.sheet), SIZE, way in ("up", "down"))

    page_turned = staticmethod(pager.turned)

    def go(self, count, tool, way, step):
        after = watch(self, tool, {"direction": way}, lambda s: None)
        self.i = min(max(self.i + step, 0), len(self.feed) - 1)
        return after(count) if after else None


FEED = [("甲", "晚风", "关注", "1.2万"), ("乙", "直播间", "关注"), ("丙", "小桔子", "关注"), ("丁", "果宝", "关注")]


def test_only_new_pages_count():
    p, n = Phone(*FEED), PageCount()
    assert "第 1 个" in p.go(n, "swipe", "up", 1)
    assert "第 2 个" in p.go(n, "scroll", "down", 1)  # scroll 说的是看哪边，swipe 说的是手指往哪走
    back = p.go(n, "swipe", "down", -1)
    assert "现在在第 1 个" in back and "还是一共 2 个" in back
    assert "往编号小的翻 swipe 写 down，往编号大的写 up" in back
    assert "还是一共 2 个" in p.go(n, "swipe", "up", 1)
    assert "第 3 个" in p.go(n, "swipe", "up", 1)
    assert p.go(n, "swipe", "up", 1) == "" and n.most == 3  # 到头了弹回来


def test_scrolling_a_sheet_over_the_page_is_not_turning():
    p, n = Phone(*FEED), PageCount()
    p.sheet = True
    assert p.go(n, "scroll", "down", 0) is None and n.most == 0


def test_numbers_changing_on_the_same_page_are_not_a_turn():
    a = pager.page_at(screen(("甲", "晚风", "关注", "喜欢1.2万")), SIZE, True)
    b = pager.page_at(screen(("甲", "晚风", "关注", "喜欢1.3万")), SIZE, True)
    assert not pager.turned(a, b)


def test_a_computer_window_and_a_jump_to_the_end_are_not_counted():
    assert watch(SimpleNamespace(), "scroll", {"direction": "down"}) is None
    assert watch(Phone(*FEED), "scroll", {"direction": "down", "edge": True}) is None


def test_how_many_the_user_wants():
    assert wanted_pages("往下刷 20 个视频，挑 4 个看评论，滚两三屏") == 20
    assert wanted_pages("刷十五个视频") == 15 and wanted_pages("往右翻三张图") == 3
    assert wanted_pages("往下刷两个视频，再往回刷一个") is None and wanted_pages("看看评论") is None
    assert wanted_pages("是直播间就往下刷到一个普通视频") is None


def test_swiping_on_to_new_things_is_progress_but_swiping_in_place_is_not():
    from cyber_worker.automation.agent.guards.progress import Stuck, brought_new
    new = "手指往上划（程序数的：这是翻到的第 3 个，开始时屏上那个不算）（新出现：甲）"
    going, stopped = Stuck(), Stuck()
    for _ in range(30):
        assert going.after("swipe", "up", new, brought_new([new, "已经一下一下做了好几次"])) == ""
    same = "手指往上划（整个画面换了）"
    assert Stuck.STOP in [stopped.after("swipe", "up", same, brought_new([new, same])) for _ in range(10)]


def test_live_rooms_and_ads_on_the_way_must_be_reported():
    from cyber_worker.automation.agent.guards.finish import unreported_kinds
    ask, thoughts = "往下刷 20 个视频，最后告诉我一共刷了几个", ["这是直播间，继续往下刷", "不是广告，是普通视频"]
    assert unreported_kinds(ask, "一共刷了 20 个视频", thoughts) == ["这是直播间，继续往下刷"]
    assert unreported_kinds(ask, "一共 20 个，其中 1 个直播间", thoughts) == []
    assert unreported_kinds("找个视频把评论全部看完，告诉我一共看了多少条", "一共 11 条评论", thoughts) == []
    assert unreported_kinds("往下刷几下，停在猫的视频上", "停好了", ["这是直播间"]) == []


def test_doing_something_along_the_way_is_reminded_on_every_new_page():
    from cyber_worker.automation.agent.paging import in_passing
    assert in_passing("往下刷 20 个视频，中间挑 4 个评论多的视频点开评论区")
    assert in_passing("往右翻十张图，碰到猫就停下来看看")
    assert not in_passing("往下刷 4 个视频，再回到第 2 个") and not in_passing("看看评论，碰到广告就关掉")


def test_swiping_away_from_what_you_are_reading_is_pointed_out():
    def go(p, n, said, way, step):
        after = watch(p, "scroll", {"direction": way}, lambda s: None, said)
        p.i += step
        return after(n)
    reading = "找个评论不多的视频，把评论全部看完，告诉我一共看了多少条"
    p, n = Phone(*FEED), PageCount()
    first = go(p, n, reading, "down", 1)
    assert "第 1 个" in first and "scroll 写 up 回去" in first and "评论数" in first and "第 2 次" not in first
    p.i, p.feed = 0, (FEED[0], FEED[2])  # 退出去重新点进同一个，下面换了别的推荐
    n.at.clear()
    assert "第 2 次从同一个内容划走" in go(p, n, reading, "down", 1)
    assert "不在屏上" not in go(Phone(*FEED), PageCount(), "往下刷 20 个视频", "down", 1)


def test_a_scroll_target_may_be_a_few_words_only_one_item_has():
    seen = {"e1": "订单 20", "e2": "第20条：在吗，货到了没", "e3": "第21条：到了"}
    assert scroll_target(seen, "e3") == "e3"
    assert scroll_target(seen, "第 20 条") == "e2"
    assert scroll_target(seen, "条") is None and scroll_target(seen, "第99条") is None


def test_a_web_page_that_fills_the_screen_scrolls_and_is_not_a_page():
    full = [0, 0, 1000, 2000]

    def at(*nodes):
        app = {"type": 1, "layer": 1, "package": "app", "box": full, "nodes": [node(-1, "FrameLayout", full), *nodes]}
        return pager.page_at(ut.parse({"windows": [app]}), SIZE, True)

    def text(parent):
        return node(parent, "TextView", full, "提及青岛，便少不了崂山")

    feed = node(0, "RecyclerView", full, flags=ut.SCROLLABLE)
    inside = at(node(0, "WebView", full), node(1, "View", full, flags=ut.SCROLLABLE), node(2, "View", full), text(3))
    around = at(feed, node(1, "WebView", full), text(2))
    plain = at(feed, node(1, "FrameLayout", full), text(2))
    assert inside is None and around is None and plain is not None
