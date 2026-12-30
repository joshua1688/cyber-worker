"""read_all 边滚边读：「接着看」控件分类、一条记录的字段、停在哪、一屏的展开一起点、闭环滚动、滚回去对准。"""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from cyber_worker.automation.agent.continuation import (
    END,
    FULL_TEXT,
    MORE,
    REPLIES,
    WALL,
    compile_words,
    count_of,
    kind_of,
    leaves,
)
from cyber_worker.automation.agent.feed_record import is_item, record_of
from cyber_worker.automation.agent.tools import read_scroll
from cyber_worker.automation.agent.tools.read_scroll import counted, fold_count, reply_cap
from cyber_worker.automation.live import LiveRunner, Run


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    monkeypatch.setattr(read_scroll, "READ_SETTLE", 0.02)


def test_continuation_controls_are_told_apart_across_platforms():
    assert kind_of("展开") == FULL_TEXT and kind_of("阅读全文") == FULL_TEXT and kind_of("See more") == FULL_TEXT
    assert kind_of("共548条回复，") == REPLIES and kind_of("点击查看") == REPLIES and kind_of("View 3 replies") == REPLIES
    assert kind_of("加载更多") == MORE and kind_of("下一页") == MORE and kind_of("Load more") == MORE
    assert kind_of("登录后查看 2.1万+ 条评论") == WALL and kind_of("没有更多了") == END
    assert kind_of("收起") is None and kind_of("上一页") is None and kind_of("我昨天展开了一下这个话题聊了很久很久很久") is None
    assert count_of("3.2万条回复") == 32000 and count_of("共 12 条回复") == 12 and count_of("三条回复") == 3
    assert kind_of("看看楼中楼") is None
    assert kind_of("看看楼中楼", compile_words({"replies": ["看看楼中楼"]})) == REPLIES  # 平台补的说法


def test_one_entry_becomes_who_when_what_likes_and_replies():
    rec = record_of("甲一 | LV6 | 东西用两天就坏了 | 2天前 | 26 | 共3条回复 | 回复")
    assert rec == {"who": "甲一", "time": "2天前", "text": "东西用两天就坏了", "likes": "26", "replies": 3}
    assert is_item("甲一 | 东西用两天就坏了") and not is_item("首页") and not is_item("回复 | 26")


def test_reply_policy_and_counting():
    assert reply_cap(None) == 20 and reply_cap("none") == 0 and reply_cap("all") > 10**6 and reply_cap(5) == 5
    assert fold_count(["共548条回复，", "点击查看"], 1) == 548 and fold_count(["点击查看"], 0) is None
    assert counted(["甲 | 好看", "乙 | 不好", "丙 | 一般", "标题"]) == 3 and counted(["好的", "收到"]) == 2


class _Feed:
    """一个评论区：每屏 4 条，有楼中楼和展开；按距离滚，实际只走 dist × rate（量出来要修正）。"""

    def __init__(self, n: int = 40, rate: float = 0.5, wall_at: int | None = None) -> None:
        self.rows = [f"用户{i} | 评论{i} 有点意思" for i in range(n)]
        self.pos, self.rate, self.wall_at = 0.0, rate, wall_at
        self.clicks: list[str] = []
        self.dists: list[float] = []
        self.opened: set[int] = set()

    def elements(self):
        out = []
        for i in range(len(self.rows)):
            if not (i * 100 - self.pos + 40 > 0 and i * 100 - self.pos < 400):  # 露出一截就看得见
                continue
            out.append((f"e{i}", self.rows[i]))
            if i in self.opened:
                out.append((f"x{i}", f"回复{i}：同意"))
            if i % 5 == 0 and i not in self.opened:
                out.append((f"r{i}", "共3条回复，点击查看"))
            if i % 7 == 0 and i not in self.opened:
                out.append((f"b{i}", "共900条回复，点击查看"))
            if self.wall_at is not None and i >= self.wall_at:
                out.append(("w", "登录后查看更多评论"))
                break
        return out

    def groups(self):
        return {r: int(r[1:]) for r, _ in self.elements() if r[0] in "erb"}

    def rect(self, ref):
        if ref[0] != "e":
            return None
        return (0.0, int(ref[1:]) * 100 - self.pos, 300.0, 40.0)

    def frame(self):
        return (0.0, 0.0, 400.0, 400.0)

    def view_height(self, ref=None):
        return 400.0

    def scroll_by(self, direction, points, ref=None):
        self.dists.append(points)
        end = max(0.0, len(self.rows) * 100.0 - 400)
        self.pos = max(0.0, min(end, self.pos + (points if direction == "down" else -points) * self.rate))

    def scroll(self, direction, amount=5, ref=None):
        self.scroll_by(direction, 300, ref)

    def click(self, ref):
        self.clicks.append(ref)
        if ref.startswith(("r", "b")):
            self.opened.add(int(ref[1:]))

    def app_name(self):
        return "社区"


def _read(driver, **args):
    r = LiveRunner(None, sleep=lambda s: None)
    run = Run("r1", "看评论")
    said = r._read_all(run, NS(args=args, think=""), driver, {})
    return r, run, said


def test_small_threads_open_big_ones_are_left_and_said():
    d = _Feed(n=16)
    _r, run, said = _read(d)
    assert "到头了" in said, said
    assert {c for c in d.clicks if c.startswith("r")} == {"r0", "r5", "r10", "r15"}
    assert not any(c.startswith("b") for c in d.clicks)  # 900 条的楼不点
    assert "楼的回复没点开" in said and "共约 2700 条" in said
    assert run.feed and run.feed[0]["who"] == "用户0"


def test_stops_at_the_limit_and_more_goes_on_from_there():
    d = _Feed(n=60)
    r, _run, said = _read(d, limit=10, replies="none")
    assert "读够了 10 条" in said and "more" in said, said
    stopped = d.pos
    said = r._read_all(Run("r2", "再看10条"), NS(args={"limit": 10, "more": True, "replies": "none"}, think=""), d, {})
    assert d.pos > stopped and "前面已读" in said, said


def test_a_login_wall_stops_the_read():
    _r, _run, said = _read(_Feed(n=40, wall_at=9), replies="none")
    assert "要登录才能看" in said, said


def test_each_scroll_is_corrected_by_what_was_measured():
    """第一下按高度的 85% 滚（340），量出内容只走了一半：之后每下按 680 滚，内容正好走 340。"""
    d = _Feed(n=40, rate=0.5)
    _read(d, replies="none")
    assert round(d.dists[0]) == 340 and all(round(x) == 680 for x in d.dists[1:-1]), d.dists


def test_jumping_back_lands_the_item_at_the_top():
    d = _Feed(n=40, rate=1.0)
    r, _run, _ = _read(d, replies="none")
    d.view_rect = lambda ref=None: (0.0, 0.0, 400.0, 400.0)
    said = r._scroll_to_item(Run("r3", "回到那条"), NS(args={"item": "评论17"}, think=""), d)
    assert "滚到了" in said, said
    assert abs(d.rect("e17")[1] - 12) <= 4  # 停在顶下 12 点，误差 4 点以内


def test_screens_join_even_when_likes_and_times_changed():
    from cyber_worker.automation.agent.tools.read_scroll import merge_keyed
    acc = ["甲 | 第一条评论 | 刚刚 | 3", "乙 | 第二条评论 | 2分钟前 | 10"]
    assert merge_keyed(acc, ["甲 | 第一条评论 | 1分钟前 | 5", "乙 | 第二条评论 | 3分钟前 | 12", "丙 | 第三条评论"])
    assert acc == ["甲 | 第一条评论 | 1分钟前 | 5", "乙 | 第二条评论 | 3分钟前 | 12", "丙 | 第三条评论"]
    long = ["丁 | 一条很长很长的帖子正文"]
    assert merge_keyed(long, ["丁 | 一条很长很长的帖子正文", "戊 | 下一条"])  # 高的那条两屏只共有它一条
    assert long == ["丁 | 一条很长很长的帖子正文", "戊 | 下一条"]


def test_a_scroll_that_skipped_content_goes_back_and_reads_the_middle():
    """内容实际走得比滚的多一倍：第一下就跳过了一段，退回去补读，一条不漏。"""
    d = _Feed(n=30, rate=2.0)
    _r, run, said = _read(d, replies="none")
    whos = [f["who"] for f in run.feed]
    assert whos == [f"用户{i}" for i in range(30)], whos
    assert "没接上" not in said, said


def test_only_the_main_column_inside_the_page_counts():
    """浏览器标签页、地址栏在滚动区外；右边推荐栏窄、内容短：都不算评论。"""
    from cyber_worker.automation.agent.tools.read_scroll import main_column
    got = [("t", "标签页：B站 | 关闭标签页"), ("a", "输入框：https://www.bilibili.com/video/x"),
           ("c1", "甲 | 这个视频讲得真好，我看了三遍还想再看 | 2小时前"), ("c2", "乙 | 同意楼上，讲得清楚 | 1小时前"),
           ("c3", "丙 | 收藏了慢慢看 | 刚刚"), ("s1", "推荐视频一 | 作者A | 95万"), ("s2", "推荐视频二 | 作者B | 3万")]
    rects = {"t": (0, 10, 300, 30), "a": (0, 50, 900, 20), "c1": (100, 200, 600, 60), "c2": (100, 300, 600, 40),
             "c3": (100, 380, 600, 40), "s1": (800, 200, 200, 80), "s2": (800, 300, 200, 80)}
    kept = main_column(got, rects.get, (0, 100, 1100, 800))
    assert [r for r, _ in kept] == ["c1", "c2", "c3"]
    assert len(main_column(got[:4], rects.get, (0, 100, 1100, 800))) == 2  # 像内容的不到 3 条：滚动区里的都留


def test_feed_trimmed_to_list_and_limit():
    from cyber_worker.automation.agent.feed_record import inside_list
    from cyber_worker.automation.agent.tools.read_scroll import up_to
    lines = ["首页 | 番剧", "甲 | 第一条评论内容", "乙 | 第二条评论内容", "丁 | 好", "丙 | 第三条评论内容", "关于我们 | 帮助"]
    feed = [{"text": x, "known": i in (1, 2, 4), "parent": 1 if i == 2 else None} for i, x in enumerate(lines)]
    inner = inside_list(feed)
    assert [f["text"] for f in inner] == lines[1:5] and inner[1]["parent"] == 0
    assert [f["text"] for f in up_to(inner, 2)] == lines[1:3]


def test_entries_drop_repeated_text():
    from cyber_worker.automation.agent.tools.read import entries
    assert entries({"e1": "首页", "e2": "首页", "e3": "番剧"}, {"e1": 0, "e2": 0, "e3": 0}) == [("e1", "首页 | 番剧")]


def test_read_card_marks_replies():
    from cyber_worker.automation.agent.tools.feed_pics import expand_read
    feed = [{"who": "甲", "text": "主楼", "time": "", "pics": []},
            {"who": "乙", "text": "回一句", "time": "", "pics": [], "parent": 0}]
    out = expand_read([{"type": "read"}], feed)
    assert "reply" not in out[0] and out[1]["reply"] is True



def test_main_column_keeps_indented_threads():
    from cyber_worker.automation.agent.tools.read_scroll import main_column
    got = [("n1", "甲 | 顶格的一条评论说了一些话"), ("n2", "乙 | 缩进的回复说了很长很长很长很长的一段话"),
           ("n3", "丙 | 又一条顶格评论"), ("side", "推荐 | 旁边的视频标题")]
    first = {"n1": (100, 0, 40, 10), "n2": (180, 50, 40, 10), "n3": (100, 100, 40, 10), "side": (900, 0, 200, 10)}
    whole = {"n1": (100, 0, 700, 40), "n2": (180, 50, 620, 40), "n3": (100, 100, 700, 40), "side": (900, 0, 200, 60)}
    assert [r for r, _ in main_column(got, first.get, None, None, whole)] == ["n1", "n2", "n3"]


def test_untimed_chrome_dropped_inside_list():
    from cyber_worker.automation.agent.feed_record import inside_list
    feed = [{"text": "甲说", "time": "1分钟前", "known": True}, {"text": "首页 番剧", "time": None},
            {"text": "乙说", "time": "2分钟前", "known": True}, {"text": "丙 好", "time": "3分钟前"},
            {"text": "丁说", "time": "4分钟前", "known": True, "parent": 2}]
    out = inside_list(feed)
    assert [f["text"] for f in out] == ["甲说", "乙说", "丙 好", "丁说"] and out[3]["parent"] == 1


def test_main_column_from_longest_text_when_few_groups():
    from cyber_worker.automation.agent.tools.read_scroll import main_column
    got = [("d", "简介" * 40), ("c", "甲 | 一条评论"), ("side", "推荐的视频标题"), ("side2", "另一个推荐")]
    rect = {"d": (100, 0, 1000, 40), "c": (100, 60, 900, 30), "side": (1300, 0, 300, 20), "side2": (1300, 40, 300, 20)}
    assert [r for r, _ in main_column(got, rect.get, None)] == ["d", "c"]


def test_pinned_bar_found_when_new_content_came():
    from cyber_worker.automation.agent.tools.read_scroll import pinned
    before = {"首页 | 番剧": 10.0, "甲 | 说": 500.0}
    now = {"首页 | 番剧": 10.0, "乙 | 说": 100.0, "丙 | 说": 300.0, "丁 | 说": 500.0, "甲 | 说": 500.0}
    assert pinned(before, now, (0, 0, 1000, 1000)) == {"首页 | 番剧"}  # 中间没动的那条不算
    assert pinned(before, dict(before)) == set()


def test_distinct_drops_repeats_and_remaps_parent():
    from cyber_worker.automation.agent.feed_record import distinct
    feed = [{"who": "甲", "text": "好", "time": "1分钟前"}, {"who": "乙", "text": "嗯", "time": "2分钟前"},
            {"who": "甲", "text": "好", "time": "1分钟前"}, {"who": "丙", "text": "对", "time": "3分钟前", "parent": 2}]
    out = distinct(feed)
    assert [f["who"] for f in out] == ["甲", "乙", "丙"] and out[2]["parent"] == 0


def test_untimed_known_head_dropped_when_list_is_timed():
    from cyber_worker.automation.agent.feed_record import inside_list
    feed = [{"text": "首页", "known": True}, {"text": "游戏中心", "known": True, "parent": 0},
            {"text": "甲说", "time": "1分钟前", "known": True}, {"text": "乙说", "time": "2分钟前", "known": True},
            {"text": "丙说", "time": "3分钟前", "known": True}]
    assert [f["text"] for f in inside_list(feed)] == ["甲说", "乙说", "丙说"]


def test_entry_boxes_union_per_entry():
    from cyber_worker.automation.agent.tools.read_scroll import entry_boxes
    seen = {"a": "甲", "b": "说", "c": "乙"}
    rect = {"a": (0, 0, 10, 10), "b": (20, 15, 100, 10), "c": (0, 40, 10, 10)}.get
    assert entry_boxes(seen, {"a": 1, "b": 1, "c": 2}, rect) == {"a": (0, 0, 120, 25), "c": (0, 40, 10, 10)}


def test_column_moves_to_dated_entries_once_they_show():
    """开始读时评论还没出来，先锁到了推荐栏（只有时长、没有发布时间）；评论一出来就换到评论那栏。"""
    from cyber_worker.automation.agent.tools.read_scroll import main_column
    rect = {"s1": (900, 100, 300, 80), "s2": (900, 200, 300, 80), "s3": (900, 300, 300, 80),
            "c1": (100, 400, 700, 60), "c2": (100, 480, 700, 60)}.get
    recs = [("s1", "推荐视频一的很长很长的标题 | 07:53 | 作者A | 95万"), ("s2", "推荐视频二的标题 | 1:14:09 | 作者B | 3万"),
            ("s3", "推荐视频三的标题 | 03:48 | 作者C | 1万")]
    col: list = []
    assert [r for r, _ in main_column(recs, rect, None, col)] == ["s1", "s2", "s3"] and col[1] is False
    comments = [("c1", "甲 | 这个视频讲得真好 | 2小时前 | 回复"), ("c2", "乙 | 同意 | 3 hours ago | reply"), *recs]
    assert [r for r, _ in main_column(comments, rect, None, col)] == ["c1", "c2"]
    assert col[1] is True and "switched" in col
    col.pop()
    assert [r for r, _ in main_column(recs + comments[:1], rect, None, col)] == ["c1"]  # 定了带时间的栏就不再换


def test_dated_ignores_video_lengths():
    from cyber_worker.automation.agent.tools.read_scroll import dated
    assert not dated("推荐视频 | 07:53 | 作者 | 1:14:09")
    assert dated("甲 | 说了一句 | 12-10") and dated("bob | nice | 3 hours ago")


def test_limit_counts_what_the_card_will_show():
    """读够没读够按整理完的条数数：同一条读进来两遍（页面上重复列出）只算一条。"""
    rows = [f"用户{i} | 评论{i} 有点意思" for i in range(10)]
    acc = rows + rows[:4]
    assert LiveRunner._kept_count(NS(), acc, 0) == 10


def test_comments_run_together_are_cut_after_their_time_and_buttons():
    """网页没给每条一个外框，一屏评论连成了一串：在「时间 → 赞 → 回复」那段末尾切开；只有一个时间的不动。"""
    from cyber_worker.automation.agent.feed_record import SEP, split_merged
    line = SEP.join(["甲", "说得对", "28分钟前", "回复", "乙", "@甲", "不同意", "35分钟前", "12", "回复",
                     "丙", "看看这个", "1小时前", "回复"])
    assert split_merged(line) == [SEP.join(["甲", "说得对", "28分钟前", "回复"]),
                                  SEP.join(["乙", "@甲", "不同意", "35分钟前", "12", "回复"]),
                                  SEP.join(["丙", "看看这个", "1小时前", "回复"])]
    one = SEP.join(["甲", "视频 | 07:53", "回复"])
    assert split_merged(one) == [one]
    hn = SEP.join(["bob", "3 hours ago", "nice work", "reply", "amy", "2 hours ago", "agreed", "reply"])
    assert split_merged(hn) == [SEP.join(["bob", "3 hours ago", "nice work", "reply"]),
                                SEP.join(["amy", "2 hours ago", "agreed", "reply"])]


def test_input_box_and_its_hint_are_not_content_and_split_items():
    from cyber_worker.automation.agent.tools.read_scroll import screen_lines
    lines = screen_lines(["甲 | 第一条说的话 | 2小时前 | 输入框：评论走一走 | 评论走一走 | 乙 | 第二条说的话 | 3小时前",
                          "评论走一走"], compile_words())
    assert lines == ["甲 | 第一条说的话 | 2小时前", "乙 | 第二条说的话 | 3小时前"]


def test_dated_only_drops_nav_and_duration_cards_in_a_timed_list():
    from cyber_worker.automation.agent.feed_record import dated_only
    feed = [{"who": "首页", "text": "番剧 直播 游戏中心"}, {"who": "甲", "text": "说一", "time": "5分钟前"},
            {"who": "爬爬虾", "text": "35 个 skill 讲透", "time": "08:44"}, {"who": "乙", "text": "说二", "time": "1小时前"},
            {"who": "丙", "text": "说三", "time": "2小时前", "parent": 1},
            {"who": "丁", "text": "说四", "time": "3小时前"}, {"who": "戊", "text": "说五", "time": "4小时前"}]
    out = dated_only(feed)
    assert [f["who"] for f in out] == ["甲", "乙", "丙", "丁", "戊"] and out[2]["parent"] == 0
    chat = [{"who": "甲", "text": "早", "time": "08:44"}, {"who": "乙", "text": "早啊", "time": "08:45"},
            {"who": "丙", "text": "在吗", "time": "08:46"}]
    assert dated_only(chat) == chat  # 聊天记录只写时:分：不去


def test_distinct_same_long_text_with_different_times_is_one():
    from cyber_worker.automation.agent.feed_record import distinct
    words = "但凡有过项目工程管理经验这些东西都是常识啊，零上下文恢复"
    feed = [{"who": "甲", "text": words, "time": "01:14"}, {"who": "甲", "text": words, "time": "58分钟前"}]
    assert len(distinct(feed)) == 1


def test_link_cards_glued_after_a_comment_are_cut_off():
    from cyber_worker.automation.agent.tools.read_scroll import screen_lines
    lines = screen_lines(["甲 | 说的话 | 2小时前 | 回复 | 某视频标题 | [图片：某视频标题] | 15:38 | 叶小十 | 33.2万"],
                         compile_words())
    assert lines[0].startswith("甲 | 说的话 | 2小时前") and "某视频标题" not in lines[0]
    assert lines[1].startswith("某视频标题 | [图片：某视频标题]")


def test_distinct_merges_same_words_when_one_name_is_unsure():
    from cyber_worker.automation.agent.feed_record import distinct
    words = "整套里我最认同两点：垂直切片的 ticket 和消融实验，前者本质是把上下文预算"
    feed = [{"who": "@某人", "text": words, "time": "5小时前"}, {"who": "甲", "text": words, "time": "5小时前"},
            {"who": "乙", "text": words, "time": "6小时前"}]
    out = distinct(feed)
    assert [f["who"] for f in out] == ["甲", "乙"]  # 两个真名字说同一段话（复读）各算一条


def test_leading_likes_and_reply_button_belong_to_the_previous_item():
    from cyber_worker.automation.agent.tools.read_scroll import screen_lines
    assert screen_lines(["1 | 回复 | 甲 | 说的话 | 39分钟前"], compile_words()) == ["甲 | 说的话 | 39分钟前"]


def test_dated_only_still_acts_when_side_cards_are_half_the_list():
    from cyber_worker.automation.agent.feed_record import dated_only
    feed = [{"who": f"人{i}", "text": f"评论{i}", "time": f"{i}小时前"} for i in range(1, 7)]
    feed += [{"who": f"卡{i}", "text": f"推荐视频{i}", "time": "02:44"} for i in range(7)]
    assert [f["who"] for f in dated_only(feed)] == [f"人{i}" for i in range(1, 7)]


def test_newest_timed_items_before_the_first_known_one_are_kept():
    from cyber_worker.automation.agent.feed_record import inside_list
    feed = [{"text": "首页 番剧"}, {"who": "甲", "text": "最新一条", "time": "45分钟前"},
            {"who": "乙", "text": "第二条", "time": "58分钟前"},
            *({"who": f"人{i}", "text": f"说{i}", "time": f"{i}小时前", "known": True} for i in range(1, 5)),
            {"text": "推荐视频", "time": "02:44"}]
    assert [f["who"] for f in inside_list(feed)] == ["甲", "乙", "人1", "人2", "人3", "人4"]


def test_names_in_short_replies_mentions_and_avatars():
    assert record_of("拾光软件社 | up | 1小时前 | 回复")["who"] == "拾光软件社"
    rec = record_of("@hshzhxn | 整套里我最认同两点 | 5小时前")
    assert rec["who"] == "" and rec["text"].startswith("@hshzhxn")
    rec = record_of("[图片，没写名字：要知道是什么得放大看] | 阿猫三 | @MilkyAi | 总结邮箱 | 5小时前")
    assert rec["who"] == "阿猫三" and rec["text"] == "@MilkyAi 总结邮箱"
    assert record_of("这个视频不错。 | 我们出去玩 | 2小时前")["who"] == ""


def test_an_item_after_time_and_reply_button_starts_a_new_one():
    from cyber_worker.automation.agent.feed_record import split_merged
    line = "阿猫三 | @MilkyAi 总结邮箱 | 5小时前 | 1 | 回复 | OnlyClaws | 整套里我最认同两点"
    assert split_merged(line) == ["阿猫三 | @MilkyAi 总结邮箱 | 5小时前 | 1 | 回复", "OnlyClaws | 整套里我最认同两点"]


def test_a_line_of_only_time_likes_and_reply_is_not_an_item():
    from cyber_worker.automation.agent.feed_record import is_item
    assert not is_item("21分钟前 | 1 | 回复")
    assert is_item("张三 | 有点意思 | 21分钟前 | 1 | 回复")


def test_a_name_repeated_at_the_start_of_the_text_is_dropped():
    from cyber_worker.automation.agent.feed_record import distinct
    feed = distinct([{"who": "张三", "text": "张三 周末去爬山吗", "time": "1小时前"},
                     {"who": "李四", "text": "李四说的", "time": "1小时前"}])
    assert feed[0]["text"] == "周末去爬山吗"
    assert feed[1]["text"] == "李四说的"  # 名字后面紧跟着字的不是重复的名字


def test_a_short_line_with_the_name_missing_merges_when_the_time_matches():
    from cyber_worker.automation.agent.feed_record import distinct
    feed = distinct([{"who": "周末徒步群", "text": "明天几点集合？", "time": "4小时前"},
                     {"who": "", "text": "明天几点集合？", "time": "4小时前"},
                     {"who": "", "text": "明天几点集合？", "time": "5小时前"}])
    assert [f["who"] for f in feed] == ["周末徒步群", ""]


def test_sort_already_chosen_is_not_clicked_again():
    clicks = []
    driver = NS(elements=lambda: [("e1", "最热"), ("e2", "最新")], click=clicks.append,
                selected=lambda ref: ref == "e2")
    said = read_scroll.ScrollReadTools._sort_by(NS(), driver, "最新")
    assert said == "已经是按「最新」排的" and clicks == []  # 模型自己先点过「最新」：再点可能切回去


def test_decoration_numbers_beside_the_name_are_not_text_or_likes():
    pic = "[图片，没写名字：要知道是什么得放大看]"
    rec = record_of(f"{pic} | 一起奏乐一起蛊 | NO. 004411 | {pic} | NO. | 004411 | 意思是做了AI视频？ | 23分钟前 | 2 | 回复")
    assert rec["who"] == "一起奏乐一起蛊" and rec["text"] == "意思是做了AI视频？" and rec["likes"] == "2"


def test_a_picture_comment_keeps_its_picture():
    assert record_of("甲一 | [图片，没写名字：要知道是什么得放大看] | 2小时前 | 回复")["text"]


def test_author_tag_after_the_name_is_not_part_of_it():
    assert record_of("拾光软件社 up | 谢谢大家支持 | 3小时前")["who"] == "拾光软件社"


def test_a_post_header_of_only_buttons_has_no_text():
    assert record_of("dhouston | past | favorite | 71 comments | on April 4, 2007")["text"] == ""


def test_ip_region_and_zero_width_separators_are_not_text():
    rec = record_of("mono | 看懂了1% · 浙江 ​ 回复 ​ 4 | 45 分钟前")
    assert rec["who"] == "mono" and rec["text"] == "看懂了1%" and rec["likes"] == "4"
    assert record_of("夜沧澜 | 完蛋了，我竟然看不懂。 上海 | 48 分钟前")["text"] == "完蛋了，我竟然看不懂。"
    assert record_of("· | 上海 ​ 回复 ​ 3 | 57 分钟前")["text"] == ""


def test_a_short_comment_read_twice_a_minute_apart_is_one():
    from cyber_worker.automation.agent.feed_record import distinct
    feed = [{"who": "若非雨", "text": "不明觉厉", "time": "16 分钟前"},
            {"who": "若非雨", "text": "不明觉厉", "time": "17 分钟前"}]
    assert len(distinct(feed)) == 1


def test_region_and_button_words_stuck_to_text_are_dropped():
    from cyber_worker.automation.agent.feed_record import distinct
    feed = distinct([{"who": "夜沧澜", "text": "完蛋了，我竟然看不懂。 上海", "time": "1 小时前"},
                     {"who": "深空", "text": "看不懂但大受震撼 喜欢", "time": "8 分钟前"},
                     {"who": "PU3PLE", "text": "​ 差不多看懂了 浙江", "time": "1 分钟前"}])
    assert [f["text"] for f in feed] == ["完蛋了，我竟然看不懂。", "看不懂但大受震撼", "差不多看懂了"]


def test_the_words_to_click_in_a_fold_line():
    from cyber_worker.automation.agent.continuation import clickable_words
    assert clickable_words("共4条回复，点击查看") == "点击查看"
    assert clickable_words("3 comments · view all 3 replies") == "view all 3 replies"
    assert clickable_words("展开") == "" and clickable_words("see more") == ""  # 整个就是按钮：按整个控件点


def test_the_answer_below_the_comments_is_not_a_comment():
    from cyber_worker.automation.agent.feed_record import same_list_edges
    feed = [{"who": w, "text": "说了一句", "time": f"{n} 分钟前"} for n, w in enumerate("甲乙丙丁戊", 1)]
    feed += [{"who": "答主", "text": "此外，上周跟同事讨论…", "time": "发布于2026-12-13 12:09"},
             {"who": ".", "text": "back ^ https://example.com/x", "time": "发布于2026-12-14 00:18"}]
    assert [f["who"] for f in same_list_edges(feed)] == list("甲乙丙丁戊")
    posts = [{"who": w, "text": "一篇", "time": "发布于2026-12-13"} for w in "甲乙丙丁"]
    assert same_list_edges(posts) == posts  # 整列都是「发布于」：不动


def test_a_more_link_that_leads_away_from_the_page_is_not_clicked():
    page = "https://www.example.com/a/1_2"
    assert kind_of("返回首页，查看更多") is None
    assert leaves("查看更多", "https://www.example.com/", page) and leaves("展开全文", "https://m.example.com/a/1_2", page)
    assert not leaves("下一页", "https://www.example.com/a/1_3", page)  # 本来就是换一页接着读
    assert not leaves("展开", page + "#more", page) and not leaves("展开", "javascript:void(0)", page)
    assert not leaves("展开", "", page) and not leaves("查看更多", "https://www.example.com/", "")

    class Linked(_Feed):
        def page_url(self):
            return page

        def link_url(self, ref):
            return "https://www.example.com/" if ref == "r5" else ""

    d = Linked(12)
    _read(d)
    assert "r5" not in d.clicks and "r0" in d.clicks


def test_a_clock_range_read_upwards_in_a_list_sorted_by_duration_covers_the_whole_list():
    """手机车票列表真出过：按用时排、停在中段，往上读「12:00 到 18:00」碰到一个 12 点的就说读全了，最快的没看到。"""
    d = _Feed(n=24, rate=1.0)
    starts = [13 * 60 + 5 if i == 1 else (7 * 60 + i * 397) % (14 * 60) + 6 * 60 for i in range(24)]
    ends = [s + 39 + i for i, s in enumerate(starts)]
    d.rows = [f"G{9001 + i}次列车{s // 60}点{s % 60}分从甲站出发,{e // 60}点{e % 60}分到达乙站,历时{39 + i}分"
              for i, (s, e) in enumerate(zip(starts, ends, strict=True))]
    d.pos = 1000.0
    r, run = LiveRunner(None, sleep=lambda s: None), Run("r1", "下午最快的三趟")
    viewed: dict = {}
    said = r._read_all(run, NS(args={"direction": "up", "from": "12:00", "to": "18:00"}, think=""), d, viewed)
    assert any("G9002" in x for x in viewed) and any("G9024" in x for x in viewed), said
    assert said.index("用时最短") < said.rindex("G9002")  # 手机上读控件的也由程序排好
