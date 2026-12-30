"""手机上要从一列里比出「最怎么样」的：程序从头读完整个列表，不看一两屏就下结论。"""
from dataclasses import dataclass, field
from types import SimpleNamespace

from live_fakes import FakeDriver, agent_runner, wait_end

from cyber_worker.automation.agent import ranked_rows
from cyber_worker.automation.agent.whole_list import drop_correction, read_instead, whole_answer
from cyber_worker.automation.io.mac import app_scroll
from cyber_worker.engine import row_facts


@dataclass(frozen=True)
class D:
    tool: str
    args: dict = field(default_factory=dict)
    think: str = ""
    reply: str = ""
    refine: object = None


FILMS = (("e1", "甲片 评分 9.6 24万人评"), ("e2", "乙片 评分 9.5 8万人评"), ("e3", "丙片 评分 9.1 2626人评"))
ASK = "正在上映的里评分最高的三部"


def _state(touch=True, done=(), viewed=()):
    once: set = set()
    return SimpleNamespace(returned="", done=list(done), viewed=dict.fromkeys(viewed),
                           once=once, first=lambda k: k not in once and not once.add(k),
                           driver=SimpleNamespace(touch=lambda: touch, place_note=str))


def test_a_list_is_several_rows_with_the_same_kind_of_number():
    assert row_facts.is_list(t for _, t in FILMS)
    assert not row_facts.is_list(["首页", "我的", "甲片 评分 9.6"])
    assert not row_facts.is_list(["甲 5元", "乙 5元", "丙 5元"])  # 全一样，没什么可比


def test_a_swipe_or_an_early_answer_becomes_one_read_of_the_whole_list():
    for first in (D("scroll", {"direction": "down"}), D("scroll", {"direction": "up"}), D("finish", {"result": "最高的是甲片"})):
        st = _state()
        got = read_instead(first, FILMS, st, ASK)
        assert got.tool == "read_all" and got.args["from_top"] and st.done
        assert read_instead(first, FILMS, st, ASK) is first  # 只换一次


def test_what_is_left_alone():
    down, end = D("scroll", {"direction": "down"}), D("finish", {"result": "好"})
    assert read_instead(down, FILMS, _state(touch=False), ASK) is down
    assert read_instead(down, FILMS, _state(), "看看甲片讲什么") is down
    assert read_instead(down, (("e1", "一段介绍"),), _state(), ASK) is down
    assert read_instead(down, FILMS, _state(done=["滚动读全部（到头了）"]), ASK) is down
    assert read_instead(end, FILMS, _state(done=["点击 e1（甲片）"]), ASK) is end  # 停在详情页
    edge = D("scroll", {"direction": "up", "edge": True})
    assert read_instead(edge, FILMS, _state(), ASK) is edge


def test_looking_up_what_one_screen_shows_waits_for_the_whole_list():
    look, ask, opened = D("web_search", {"query": "乙片 剧情"}), "在手机上看看" + ASK, ["打开「淘票票」"]
    assert read_instead(look, FILMS, _state(done=opened), ask).tool == "read_all"
    assert read_instead(look, FILMS, _state(done=opened), ASK) is look  # 没说在手机上看：可能是上一件事留下的画面
    assert read_instead(look, FILMS, _state(), ask) is look
    assert read_instead(look, FILMS, _state(done=[*opened, "滚动读全部（到头了）"]), ask) is look


def test_a_correction_of_a_draft_nobody_saw_is_dropped():
    said = "刚才只看了列表下半截，漏了上面评分更高的，更正一下。最高的是甲片"
    st = _state()
    st.returned, st.steers = "", []
    assert drop_correction(said, ASK, st) == said  # 没有退回过的稿子：说的是聊天里的上一句
    st.first("whole_list")
    assert drop_correction(said, ASK, st) == "最高的是甲片"
    assert drop_correction("最高的是甲片。刚才漏了乙片。", ASK, st).startswith("最高的是甲片。刚才")
    assert drop_correction(said, "你刚才说错了，再看看", st) == said


def test_a_draft_held_back_for_a_full_read_is_not_lost():
    st = _state(done=["打开「淘票票」"])
    st.returned = ""
    draft = "评分最高的三部：\n1. 甲片 9.6 分，讲一家人的故事\n2. 乙片 9.5 分\n3. 丙片 9.1 分，历史题材"
    assert read_instead(D("finish", {"result": draft}), FILMS, st, ASK).tool == "read_all"
    assert "还没给用户看到" in st.done[-1]
    assert whole_answer("已经查完了，上面那条就是完整答案：甲片。", st) == draft
    assert whole_answer("最高的是甲片，9.6 分。", st) == "最高的是甲片，9.6 分。"  # 真改短了的照它的
    st.returned = ""
    assert whole_answer("上面那条就是答案。", st) == "上面那条就是答案。"


def test_its_own_read_starts_from_the_top_when_the_place_is_unknown():
    opened = ["打开「淘票票」"]
    assert read_instead(D("read_all"), FILMS, _state(done=opened), ASK).args == {"from_top": True}
    more = D("read_all", {"more": True})
    assert read_instead(more, FILMS, _state(done=opened), ASK) is more
    after = D("read_all")
    assert read_instead(after, FILMS, _state(done=[*opened, "滚动 up到尽头（到头了）"]), ASK) is after


class _Phone(app_scroll.ScrollMixin):
    """到顶以后再往下拉会刷新：「下拉刷新」一直在动，每次读到的位置都不一样。"""

    def __init__(self, screens):
        self.left, self.swipes = screens, 0

    def at_edge(self, _way):
        return False

    def swipe(self, *_a, **_k):
        self.left, self.swipes = max(0, self.left - 3), self.swipes + 1

    def pulse(self):
        at = self.swipes if not self.left else 0
        rows = tuple((f"第{self.left}屏第{i}条", (0, i * 100 + at, 1, 1)) for i in range(9))
        return (("筛选", (0, 0, 1, 1)), *rows, *((("下拉刷新", (0, at, 1, 1)),) if at else ()))


def test_the_top_is_recognised_while_pull_to_refresh_keeps_moving(monkeypatch):
    monkeypatch.setattr(app_scroll, "RUSH_GAP", 0)
    phone = _Phone(12)
    assert phone._rush_to_edge("up", None, None, phone.pulse())
    assert not phone.left and phone.swipes <= 4 + app_scroll.RUSH_STILL and phone.scroll_moved


class _Films(FakeDriver):
    """手机上一列 20 部电影，一屏 4 部，打开时停在中段；最高分在最上面。"""

    def __init__(self):
        super().__init__()
        self.at, self.tops = 8.0, 0
        self.rows = [f"影片{i:02d} 评分 {9.9 - i * 0.1:.1f} {i + 2}万人评" for i in range(20)]

    def touch(self):
        return True

    def elements(self):
        first = round(self.at)
        return [(f"e{i}", self.rows[i]) for i in range(first, min(len(self.rows), first + 4))]

    def rect(self, ref):
        return (0.0, (int(ref[1:]) - self.at) * 100, 300.0, 90.0)

    def frame(self):
        return (0.0, 0.0, 400.0, 400.0)

    def view_height(self, ref=None):
        return 400.0

    def scroll_by(self, direction, points, ref=None):
        self.at = min(16.0, max(0.0, self.at + (points if direction == "down" else -points) / 100))

    def scroll_edge(self, direction, ref=None, moved=None):
        self.at, self.tops = 0.0 if direction == "up" else 16.0, self.tops + 1
        return True


def test_in_a_whole_task_one_swipe_reads_the_list_from_its_top_to_its_end():
    """整件事从主循环走一遍：模型只划了一下，交差前整列都读到了。"""
    phone = _Films()
    r, _, _, asked = agent_runner([D("create_workflow", {"name": "x", "app": "电影", "inputs": {}}),
                                   D("scroll", {"direction": "down"}), D("finish", {"result": "看完了"})], phone)
    r.start(ASK)
    st = wait_end(r, 20)
    assert st["status"] == "done", st["note"]
    done = asked[-1]["done"]
    assert phone.tops and any("从头读一遍" in x for x in done) and any("到头了" in x for x in done), done
    assert "影片00" in str(asked[-1]) and "影片19" in str(asked[-1])


class _Trains(_Films):
    """按用时从短到长排的车票列表：每张卡片三段字，票价和车次那句差不多同高，先后不固定；同一趟车从两个站上有两张卡片。"""

    def __init__(self):
        FakeDriver.__init__(self)
        self.at, self.tops, self.deepest = 20.0, 0, 0
        cards = [(f"G{9000 + i}", 8 * 60 + (i * 397) % (11 * 60), 30 + i, 50 + i) for i in range(60)]
        cards[5:5] = [("G9004", 9 * 60, 80, 99)]  # 同一趟车的另一站
        self.cards = cards

    def elements(self):
        first = round(self.at)
        out = []
        for n in range(first, min(len(self.cards), first + 4)):
            code, start, took, price = self.cards[n]
            self.deepest = max(self.deepest, n)
            end = start + took
            said = (f"s{n}", f"{code}次列车{start // 60}点{start % 60}分从甲站出发,"
                             f"{end // 60}点{end % 60}分到达乙站,历时{took}分")
            fare = (f"p{n}", f"{price}元起 {code}次列车二等席位有票")
            out += [said, fare] if n % 2 else [fare, said]
        return out

    def rect(self, ref):
        return (0.0 if ref[0] == "s" else 200.0, (int(ref[1:]) - self.at) * 100, 200.0, 90.0 if ref[0] == "s" else 80.0)

    def scroll_by(self, direction, points, ref=None):
        self.at = min(57.0, max(0.0, self.at + (points if direction == "down" else -points) / 100))


def test_a_list_already_sorted_by_what_was_asked_is_read_only_as_far_as_needed():
    phone = _Trains()
    r, _, _, asked = agent_runner([D("create_workflow", {"name": "x", "app": "车票", "inputs": {}}),
                                   D("scroll", {"direction": "down"}), D("finish", {"result": "看完了"})], phone)
    r.start("最快的三趟几点开、多少钱")
    assert wait_end(r, 20)["status"] == "done"
    said = next(x for x in asked[-1]["done"] if "读到这里就够了" in x)
    assert "要的 3 个已经齐了" in said and phone.deepest < 30  # 一共 61 张卡片
    ranked = said[said.index("用时最短"):]
    assert ranked.index("G9000") < ranked.index("G9001") < ranked.index("G9002")
    assert "30 分 ¥50" in ranked and "32 分 ¥52" in ranked  # 票价按位置接上了


def test_a_blank_moment_during_a_fast_fling_is_not_the_end_of_the_controls(monkeypatch):
    """甩得快，列表有一瞬间没画出字：不能当成读不到控件、报没到顶。"""
    monkeypatch.setattr(app_scroll, "RUSH_GAP", 0)

    class Blinks(_Phone):
        def pulse(self):
            return None if self.swipes in (2, 3) and self.left else super().pulse()

    phone = Blinks(15)
    assert phone._rush_to_edge("up", None, None, phone.pulse()) and not phone.left
    dead = _Phone(15)
    first = dead.pulse()
    dead.pulse = lambda: None
    assert not dead._rush_to_edge("up", None, None, first)


def test_no_price_ranking_when_something_else_is_compared():
    run = SimpleNamespace(feed=[], text="评分最高的三部电影")
    rows = [f"影片{i} 主演甲 {5 + i}元" for i in range(12)]
    assert not ranked_rows.told(run, lines=rows)
    run.text = "最便宜的三个"
    assert ranked_rows.told(run, lines=rows).startswith("程序从读到的里排好了")


def test_a_screen_with_few_numbers_counts_together_with_the_ones_before():
    """淘票票真出过：这一屏多半「暂无评分」，没认出是列表，自己来回翻了二十多步。"""
    sparse, down = (("e1", "丁片 暂无评分"), ("e2", "戊片 评分 8.5 3万人评")), D("scroll", {"direction": "down"})
    assert read_instead(down, sparse, _state(), ASK) is down
    assert read_instead(down, sparse, _state(viewed=[t for _, t in FILMS]), ASK).tool == "read_all"
    assert read_instead(down, (("e1", "丁片 暂无评分"),), _state(viewed=[t for _, t in FILMS]), ASK) is down


def test_in_a_whole_task_an_answer_that_only_points_up_becomes_the_held_draft():
    draft = "评分最高的三部：\n1. 甲片 9.6 分，24 万人评\n2. 乙片 9.5 分，8 万人评\n3. 丙片 9.1 分，2626 人评"
    r, *_ = agent_runner([D("finish", {"result": draft}),
                          *[D("finish", {"result": "已经查完了，上面那条就是完整答案。"})] * 4], _Films())
    r.start("在手机上看看" + ASK)
    st = wait_end(r, 20)
    assert "甲片" in str(st) and "丙片" in str(st) and "上面那条" not in str(st.get("note") or st)
