"""读触屏设备上的列表：逐屏接上、回复点开读完再回来、没读全照实说。"""
import threading

import pytest

from cyber_worker.automation.agent.tools import read_listing
from cyber_worker.automation.agent.tools.read_listing import ListingReadTools, feed_of
from cyber_worker.automation.feed import listing
from cyber_worker.automation.feed.listing import Leaf, Listing, Row
from cyber_worker.automation.io.android import list_rows
from cyber_worker.automation.io.android import ui_tree as ut

HIGH = 500.0


def comment(who, text, time="2天前 山东"):
    return [who, text, time, "回复", "赞 3"]


class Phone:
    """假手机：一串行，每行高 100；「共 N 条回复」点开是另一页。"""

    def __init__(self, rows, threads=None, inline=False, stuck=False):
        self.pages = [("评论", rows, 0.0)]
        self.threads, self.inline, self.stuck, self.taps = threads or {}, inline, stuck, []

    def device_list(self):
        title, rows, at = self.pages[-1]
        out = []
        for i, texts in enumerate(rows):
            y = i * 100 - at
            lines = [Leaf(t, (0, y + 18 * k, 300, 16)) for k, t in enumerate(texts) if y + 18 * k > -16 and y + 18 * k < HIGH]
            if lines and y + 100 > 0:
                out.append(Row(lines, (0, max(y, 0), 300, 100), y <= 0, y + 100 >= HIGH))
        return Listing(out, (0, 0, 300, HIGH), frozenset({title}))

    def scroll_list(self, _box, points):
        title, rows, at = self.pages[-1]
        self.pages[-1] = (title, rows, min(max(0.0, at + points), max(0.0, len(rows) * 100 - HIGH)))

    def click_at(self, _x, y):
        title, rows, at = self.pages[-1]
        i = int((y + at) // 100)
        self.taps.append(rows[i][0])
        got = self.threads[rows[i - 1][0]]
        if self.inline:
            self.pages[-1] = (title, rows[:i] + got + rows[i + 1:], at)
        else:
            self.pages.append(("评论详情", [rows[i - 1], ["相关回复共几条", "按时间"], *got], 0.0))

    def press_key(self, key):
        assert key == "back"
        if not self.stuck:
            self.pages.pop()


class Reader(ListingReadTools):
    capture_dir = None

    def __init__(self):
        self._cancel = threading.Event()
        self._check = self._touch = lambda: None
        self._sleep = lambda _s: None
        self._progress = lambda *_a: None
        self._op = lambda *_a, **_k: None


class FakeRun:
    feed: list
    screen = None
    page = None


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(read_listing, "LOAD_WAIT", 0.01)
    monkeypatch.setattr(read_listing, "SETTLE", 0.05)
    monkeypatch.setattr(read_listing, "STILL", 0.0)


def read(phone, cap=20, limit=None):
    run, viewed = FakeRun(), {}
    said = Reader()._read_listing(run, phone, viewed, None, limit, 60.0, cap, [])
    return said, getattr(run, "feed", None)


ROWS = [comment(f"人{i}", f"我觉得方案{i}更靠谱一些") for i in range(12)]


def test_every_screen_joins_and_nothing_is_lost_or_doubled():
    said, feed = read(Phone([["热门评论", "按热度"], *ROWS, ["再怎么找也没有啦"]]))
    assert [f["who"] for f in feed] == [f"人{i}" for i in range(12)] and feed[3]["likes"] == "3"
    assert "一共 12 条" in said and "都接上了" in said


def test_replies_are_opened_read_and_hung_under_their_comment():
    rows = [*ROWS[:3], ["共2条回复"], *ROWS[3:8], ["共1条回复"], *ROWS[8:]]
    threads = {"人2": [comment("甲", "同意这个说法"), comment("乙", "回复 甲: 我不同意")], "人7": [comment("丙", "说得对啊")]}
    phone = Phone(rows, threads)
    said, feed = read(phone)
    assert phone.taps == ["共2条回复", "共1条回复"] and len(phone.pages) == 1
    assert [f["who"] for f in feed][2:6] == ["人2", "甲", "乙", "人3"] and feed[4]["parent"] == 2 and len(feed) == 15
    assert "其中 3 条是点开 2 处回复读到的" in said and "没读到" not in said

    said, feed = read(Phone(rows, threads, inline=True))  # 就在原处展开的：也一条不少、不重复
    assert len(feed) == 15 and "都接上了" in said


def test_what_was_not_read_is_said_plainly():
    rows = [*ROWS[:3], ["共9条回复"], *ROWS[3:]]
    said, feed = read(Phone(rows), cap=5)
    assert len(feed) == 12 and "有 1 楼的回复没读到（约 9 条）" in said and "不能说全部看完了" in said
    said, feed = read(Phone(ROWS), limit=4)
    assert len(feed) == 4 and "后面还有" in said
    said, feed = read(Phone([*ROWS[:3], ["共1条回复"], *ROWS[3:]], {"人2": [comment("甲", "同意这个说法")]}, stuck=True))
    assert "中途列表不见了" in said and len(feed) == 5  # 按了返回没回到原来的列表：不在别的页面上接着滚


def test_a_screen_that_is_not_a_feed_is_left_to_the_other_readers():
    assert read(Phone([["设置"], ["通用"], ["关于本机"]]))[0] is None


def test_rows_cut_by_the_edge_are_joined_with_their_other_half():
    whole = Row([Leaf(t, (0, 0, 1, 1)) for t in comment("张三", "今天天气不错")], (0, 0, 1, 1))
    head = Row([Leaf("张三", (0, 0, 1, 1))], (0, 0, 1, 1), bottom_cut=True)
    tail = Row([Leaf(t, (0, 0, 1, 1)) for t in ["今天天气不错", "2天前 山东"]], (0, 0, 1, 1), top_cut=True)
    acc = [whole, head]
    assert listing.append(acc, [Row(whole.leaves, whole.box), whole]) == 0 and len(acc) == 2
    assert listing.same(whole, tail) and listing.same(head, whole) and len(acc[1].leaves) == 5
    other = Row([Leaf(t, (0, 0, 1, 1)) for t in comment("李四", "今天天气不错")], (0, 0, 1, 1))
    assert not listing.same(whole, other)  # 两个人说了一样的话：是两条
    assert len(feed_of([whole, other])) == 2


def test_the_inner_list_is_read_and_counts_are_named():
    def node(parent, kind, text, box, flags=0, res=""):
        return [parent, kind, text, "", "", res, box, flags, 0]
    nodes = [node(-1, "FrameLayout", "", [0, 0, 1000, 2000]),
             node(0, "ScrollView", "", [0, 100, 1000, 1900], ut.SCROLLABLE),
             node(1, "TextView", "视频标题", [0, 100, 1000, 200]),
             node(1, "RecyclerView", "", [0, 800, 1000, 1900], ut.SCROLLABLE),
             node(3, "FrameLayout", "", [0, 900, 1000, 1200]),
             node(4, "TextView", "张三", [0, 900, 200, 950]),
             node(4, "ImageView", "", [0, 960, 500, 1150]),
             node(4, "TextView", "19", [800, 1150, 900, 1200], 0, "app:id/like_count"),
             node(4, "TextView", "7", [900, 1150, 1000, 1200], 0, "app:id/share_count"),
             node(3, "FrameLayout", "", [0, 1200, 1000, 1900]),
             node(9, "TextView", "李四", [0, 1200, 200, 1250])]
    tree = ut.parse({"windows": [{"type": 1, "layer": 1, "package": "app", "box": [0, 0, 1000, 2000], "nodes": nodes}]})
    got = list_rows.find(tree, (1000, 2000))
    assert got.box == (0, 800, 1000, 1100) and got.outside == {"视频标题"}
    assert [r.texts for r in got.rows] == [["张三", "赞 19"], ["李四"]] and len(got.rows[0].pics) == 1
    assert got.rows[1].bottom_cut and not got.rows[0].top_cut


def test_claiming_it_all_was_read_is_caught_when_it_was_not():
    from cyber_worker.automation.agent.guards.finish import claims_whole
    partial = ["截长图读全部（到头了，有 40 处没接上。回答时照实说可能漏了几条，不能说全部看完了）"]
    assert claims_whole("一共 39 条评论，全部看完了", partial)
    assert not claims_whole("看了 35 条，有几处没接上，可能漏了几条，其余全部看完了", partial)
    assert not claims_whole("一共 39 条评论，全部看完了", [*partial, "读列表（到头了）：一共 39 条；每一屏都接上了"])


def test_a_page_is_told_by_top_and_bottom_not_by_stale_side_edges():
    was, now = Listing([], (0, 100, 380, 400), frozenset({"评论"})), Listing([], (0, 100, 450, 400), frozenset({"评论"}))
    assert was.same_page(now) and not was.same_page(Listing([], (0, 60, 450, 440), frozenset({"评论"})))


def test_a_list_left_half_read_goes_on_from_where_it_stopped():
    phone, reader = Phone([["热门评论", "按热度"], *ROWS, ["再怎么找也没有啦"]]), Reader()
    run = FakeRun()
    first = reader._read_listing(run, phone, {}, None, 4, 60.0, 20, [])
    assert len(run.feed) == 4 and "后面还有" in first
    then = reader._read_listing(run, phone, {}, None, None, 60.0, 20, [], go_on=True)
    assert [f["who"] for f in run.feed] == [f"人{i}" for i in range(12)] and "一共 12 条" in then
    other = Phone([["热门评论", "按热度"], *[comment(f"客{i}", f"另一条视频的第 {i} 条评论") for i in range(8)]])
    reader._list_part = ("", Phone([["热门评论", "按热度"], *ROWS]).device_list().rows)
    reader._read_listing(run, other, {}, None, None, 60.0, 20, [], go_on=True)
    assert run.feed and all("客" in f["text"] for f in run.feed)
