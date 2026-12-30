"""automation/feed：从页面快照里认出一条条记录（帖子、评论、聊天）。用造出来的快照测，不碰真页面。"""

from datetime import datetime

from cyber_worker.automation.feed import when
from cyber_worker.automation.feed.fields import from_nest
from cyber_worker.automation.feed.model import BOX, BUTTON, IMAGE, LINK, TEXT, Node, Snapshot
from cyber_worker.automation.feed.records import page_of, pick

NOW = datetime(2026, 12, 13, 10, 0)
VIEW = (0.0, 0.0, 1200.0, 4000.0)


class Page:
    """按先序加节点，自己记 id、父节点和深度。"""

    def __init__(self) -> None:
        self.nodes: list[Node] = []

    def add(self, parent: int, kind: str, text: str = "", rect=None, role: str = "") -> int:
        depth = self.nodes[parent].depth + 1 if parent >= 0 else 0
        self.nodes.append(Node(len(self.nodes), parent, kind, role or kind, text, rect, "", depth))
        return len(self.nodes) - 1

    def snap(self) -> Snapshot:
        return Snapshot(self.nodes, VIEW)


def nav(p: Page, root: int) -> None:
    bar = p.add(root, BOX, rect=(0, 0, 1200, 40))
    for i, word in enumerate(("首页", "热门", "消息", "我的")):
        link = p.add(bar, LINK, word, (20 + 80 * i, 10, 60, 20))
        p.add(link, TEXT, word, (20 + 80 * i, 10, 60, 20))


def comment(p: Page, parent: int, y: float, who: str, said: str, at: str, x: float = 100) -> int:
    box = p.add(parent, BOX, rect=(x, y, 600, 90))
    face = p.add(box, LINK, f"{who}的头像", (x, y, 40, 40))
    p.add(face, IMAGE, "", (x, y, 40, 40))
    name = p.add(box, LINK, who, (x + 50, y, 80, 18))
    p.add(name, TEXT, who, (x + 50, y, 80, 18))
    p.add(box, TEXT, said, (x + 50, y + 24, 400, 18))
    p.add(box, TEXT, at, (x + 50, y + 48, 90, 16))
    p.add(box, TEXT, "12", (x + 150, y + 48, 20, 16))
    p.add(box, BUTTON, "回复", (x + 180, y + 48, 40, 16))
    return box


PEOPLE = [("张三", "周末去爬山吗", "3分钟前"), ("李四", "我也想去，几点出发", "10分钟前"),
          ("王五", "带上相机，山顶风景好", "1小时前"), ("赵六", "天气预报说周六有雨", "昨天 21:30")]


def comments_page() -> Snapshot:
    p = Page()
    root = p.add(-1, BOX, rect=(0, 0, 1200, 4000))
    nav(p, root)
    lst = p.add(root, BOX, rect=(100, 60, 600, 600))
    for i, (who, said, at) in enumerate(PEOPLE):
        comment(p, lst, 60 + 110 * i, who, said, at)
    return p.snap()


def test_time_words():
    assert when.parse("3分钟前", NOW) == datetime(2026, 12, 13, 9, 57)
    assert when.parse("昨天 21:30", NOW) == datetime(2026, 12, 12, 21, 30)
    assert when.parse("2 hours ago", NOW) == datetime(2026, 12, 13, 8, 0)
    assert when.parse("Oct 16, 2020 at 14:04", NOW) == datetime(2020, 10, 16, 14, 4)
    assert when.parse("12-11 15:47", NOW) == datetime(2026, 12, 11, 15, 47)
    assert when.parse("发布于 2024-01-02 08:00 · IP 属地上海", NOW) == datetime(2024, 1, 2, 8, 0)
    for text in ("周末去爬山吗", "12", "3分", "version 2.0"):
        assert when.parse(text, NOW) is None


def test_comment_list_gives_who_what_when():
    recs = from_nest(pick(page_of(comments_page())))
    assert [(r.who, r.text, r.time) for r in recs] == PEOPLE
    assert all(r.avatar is not None and r.parent is None for r in recs)


def test_navigation_bar_is_not_the_list():
    recs = from_nest(pick(page_of(comments_page())))
    assert not any("首页" in r.text for r in recs)


def test_indented_replies_hang_under_their_comment():
    p = Page()
    root = p.add(-1, BOX, rect=(0, 0, 1200, 4000))
    lst = p.add(root, BOX, rect=(100, 60, 700, 800))
    comment(p, lst, 60, "张三", "周末去爬山吗", "3分钟前")
    comment(p, lst, 170, "李四", "回复 @张三 : 我也去", "2分钟前", x=160)
    comment(p, lst, 280, "王五", "算我一个", "1分钟前", x=160)
    comment(p, lst, 390, "赵六", "家庭群里说过了", "刚刚")
    recs = from_nest(pick(page_of(p.snap())))
    assert [r.who for r in recs] == ["张三", "李四", "王五", "赵六"]
    assert [r.parent for r in recs] == [None, 0, 0, None]
    assert recs[1].reply_to == "张三"


def posts_page() -> Snapshot:
    p = Page()
    root = p.add(-1, BOX, rect=(0, 0, 1200, 4000))
    feed = p.add(root, BOX, rect=(100, 60, 700, 3000))
    y = 60.0
    for k, (who, said, at) in enumerate((("张三", "周末徒步群的照片", "1小时前"), ("李四", "今天的晚饭", "2小时前"),
                                         ("王五", "新买的相机到了", "3小时前"))):
        post = p.add(feed, BOX, rect=(100, y, 700, 400))
        face = p.add(post, LINK, f"{who}的头像", (100, y, 48, 48))
        p.add(face, IMAGE, "", (100, y, 48, 48))
        name = p.add(post, LINK, who, (160, y, 80, 20))
        p.add(name, TEXT, who, (160, y, 80, 20))
        p.add(post, TEXT, at, (250, y, 80, 16))
        p.add(post, TEXT, said + "，大家看看怎么样，欢迎留言", (160, y + 30, 500, 40))
        p.add(post, IMAGE, "", (160, y + 75, 300, 30))
        p.add(post, BUTTON, "点赞", (160, y + 80, 40, 20))
        inner = p.add(post, BOX, rect=(120, y + 110, 600, 250))
        for i in range(2):
            name, text, t = PEOPLE[(k + i) % len(PEOPLE)]
            row = p.add(inner, BOX, rect=(120, y + 110 + 60 * i, 600, 50))
            p.add(row, TEXT, "5", (120, y + 110 + 60 * i, 20, 16))
            p.add(row, BUTTON, "Reply", (150, y + 110 + 60 * i, 40, 16))
            p.add(row, LINK, name, (200, y + 110 + 60 * i, 60, 16))
            p.add(row, TEXT, t, (270, y + 110 + 60 * i, 80, 16))
            p.add(row, TEXT, text, (200, y + 130 + 60 * i, 400, 16))
        y += 420
    return p.snap()


def test_posts_with_comments_inside_become_two_levels():
    recs = from_nest(pick(page_of(posts_page())))
    tops = [r for r in recs if r.parent is None]
    assert [r.who for r in tops] == ["张三", "李四", "王五"]
    assert len(recs) == 9
    for r in recs:
        if r.parent is not None:
            assert recs[r.parent].parent is None


def test_offscreen_sidebar_loses_to_visible_list():
    snap = comments_page()
    p = Page()
    p.nodes = list(snap.nodes)
    side = p.add(0, BOX, rect=(900, 60, 250, 3000))
    for i in range(12):
        link = p.add(side, LINK, f"推荐视频 {i}", (900, 5000 + 60 * i, 250, 18))
        p.add(link, TEXT, f"推荐视频 {i} 播放 {i}万", (900, 5000 + 60 * i, 250, 18))
    recs = from_nest(pick(page_of(p.snap())))
    assert [r.who for r in recs] == [w for w, _, _ in PEOPLE]


def test_recognised_records_fill_names_and_parents_of_read_lines():
    from cyber_worker.automation.agent.feed_record import record_of, with_facts
    lines = ["张三 | 3 小时前 | 周六一起去爬山吗 | 回复",
             "LV5 | 李四 | 2 小时前 | 好啊，几点出发 | 回复",
             "置顶 | 周末徒步群公告"]
    feed = [record_of(x) for x in lines]
    facts = [{"who": "张三", "time": "3 小时前", "at": "", "text": "周六一起去爬山吗", "reply_to": "", "parent_text": ""},
             {"who": "李四", "time": "2 小时前", "at": "", "text": "好啊，几点出发", "reply_to": "",
              "parent_text": "周六一起去爬山吗"}]
    out = with_facts(feed, lines, facts)
    assert [r["who"] for r in out[:2]] == ["张三", "李四"]
    assert out[1]["parent"] == 0
    assert "parent" not in out[0] and out[2]["text"] == feed[2]["text"]


def test_records_with_two_post_times_are_not_trusted(monkeypatch):
    """一条里有两个发布时间 = 几条被并成了一条：不用这次认的，退回原来的分组。链接和它里面的字挨着，只算一个时间。"""
    from cyber_worker.automation.io.mac import feed_groups as fg
    monkeypatch.setattr(fg.ax, "text_of", lambda e, _n=0: e)
    seen = {"a": "甲", "b": "9小时前", "c": "9小时前", "d": "说了一句", "e": "07:53", "f": "乙", "g": "3小时前"}
    assert fg._merged({"a": 0, "b": 0, "c": 0, "d": 0, "e": 0, "f": 1, "g": 1}, seen) is False
    assert fg._merged({"a": 0, "b": 0, "c": 0, "d": 0, "f": 0, "g": 0}, seen) is True
