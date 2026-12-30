"""Reading: read_all, ranges, scrolling, find / extract, marks on the page, walk / route."""

from __future__ import annotations

import re
import sys

import numpy as np
import pytest
from live_fakes import (
    D,
    FakeDisplay,
    FakeDriver,
    FakeLibrary,
    FakeTarget,
    _built,
    _Chat,
    _chat_lines,
    agent_runner,
    wait_end,
)

from cyber_worker.automation import live as live_module
from cyber_worker.automation.live import (
    LiveRunner,
    off_screen,
    relocated,
    remember_viewed,
    said_names,
    target_moved,
)


def test_agent_walks_step_by_step_and_tells_the_model_what_happened():
    r, driver, display, asked = agent_runner([
        D("create_workflow", name="算一下", inputs={"式子": "1加"}), D("open", target="计算器"),
        D("click", target="e1"), D("type", text="{式子}"), D("save_workflow"), D("finish", result="等于 2")])
    r.start("用计算器算点东西")
    st = wait_end(r)
    assert st["status"] == "done" and st["note"] == "等于 2"
    assert [c[0] for c in driver.calls] == ["open", "click", "type", "type"]
    assert asked[0]["screen"] == () and asked[2]["screen"][0] == ("e1", "1")
    assert asked[3]["done"][-1] == "点击 e1（1）（新出现：变了）"  # 点完画面上新出现的字跟在后面
    assert [s["typed"] for s in st["steps"] if s["typed"]] == ["1加"]
    assert driver.closed and display.stopped


def test_what_scrolled_away_is_still_remembered():
    viewed = {}
    remember_viewed(viewed, (("e1", "大胡：我要退款"), ("e2", "下一页"), ("e3", "x")))
    remember_viewed(viewed, (("e1", "阿南：在申请退款"), ("e2", "下一页")))
    assert off_screen(viewed, (("e1", "阿南：在申请退款"), ("e2", "下一页"))) == ("大胡：我要退款",)


def test_too_much_viewed_keeps_the_newest(monkeypatch):
    monkeypatch.setattr(sys.modules[off_screen.__module__], "VIEWED_MAX", 5)
    viewed = dict.fromkeys(["旧的内容很长很长", "新的", "最新"])
    assert off_screen(viewed, ()) == ("新的", "最新")


def test_route_presses_the_whole_way_in_one_go():
    driver = FakeDriver(page=(("e1", "第0行： 口 口 果"), ("e2", "第1行： 头 墙 口")))
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="游戏", inputs={}),
                                   D("route", to="果", me="头", avoid=["墙"]), D("finish", result="好")], driver)
    r.start("吃果子")
    wait_end(r)
    sent = [c for c in driver.calls if c[0] in ("tap", "key")]
    assert sent == [("tap", "Up"), ("tap", "Right"), ("key", "Right")] and len(asked) == 3
    assert any("走到「果」：按了 Up Right Right" in x for x in asked[-1]["done"])


def test_read_all_opens_folds_then_scrolls_to_the_end():
    driver = FakeDriver(page=[("e1", "一楼：好"), ("e2", "共 2 条回复，点击查看")])
    def click(ref):
        driver.calls.append(("click", ref))
        if ref == "e2":
            driver.page[:] = [("e1", "一楼：好"), ("e3", "回复：我要退款"), ("e4", "收起")]
    driver.click = click
    driver.scroll = lambda *a, **k: driver.calls.append(("scroll",))  # 滚不动：到头了
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="社区", inputs={}), D("read_all"),
                                   D("finish", result="好")], driver)
    r.start("看完全部评论")
    wait_end(r)
    told = asked[-1]
    assert ("click", "e2") in driver.calls and ("click", "e4") not in driver.calls  # 收起不点
    assert any("到头了" in x for x in told["done"]) and "回复：我要退款" in str(told)


def test_a_stated_total_must_match_what_read_all_counted():
    page = [(f"e{i}", f"{i}楼：评论{i}") for i in range(40)]
    driver = FakeDriver(page=page)
    driver.scroll = lambda *a, **k: driver.calls.append(("scroll",))
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="社区", inputs={}), D("read_all"),
                                   D("finish", result="全部 12 条评论都看了"), D("finish", result="找到 2 条")], driver)
    r.start("看完全部评论")
    wait_end(r)
    assert any("一共读到 40 段" in x for x in asked[-1]["done"])
    assert any("一共 12" in x and "40 段" in x for x in asked[-1]["done"])


def test_read_all_keeps_each_entry_together():
    from cyber_worker.automation.live import entries
    seen = {"e1": "3楼 甲一", "e2": "我要退款", "e3": "4楼 老陈", "e4": "太真实了"}
    assert entries(seen, {"e1": 1, "e2": 1, "e3": 2, "e4": 2}) == [("e1", "3楼 甲一 | 我要退款"), ("e3", "4楼 老陈 | 太真实了")]


def test_a_redrawn_control_is_found_again_by_its_name():
    """棋盘、手牌每动一下就整个重画，编号全换：只有一个同名的就是它，一次多步不用停。"""
    planned = {"e1": "5行1列未开", "e2": "5行2列未开"}
    now = {"e9": "5行1列=1", "e10": "5行2列未开"}
    args, seen = relocated({"target": "e2"}, planned, now)
    assert args == {"target": "e10"} and target_moved(args, seen, now) == ""
    same = {"e9": "空", "e10": "空"}  # 同名的有两个：分不清，照旧不做
    args, seen = relocated({"target": "e2"}, {"e2": "空"}, same)
    assert args == {"target": "e2"} and "已经不在" in target_moved(args, seen, same)
    args, _ = relocated({"target": "e1"}, {"e1": "保存"}, {"e1": "保存", "e5": "保存"})  # 还在原处的不动
    assert args == {"target": "e1"}


def test_find_is_not_recorded_and_tells_the_model():
    driver = FakeDriver()
    driver.note = "还有约 3 项没列出"
    r, driver, _, asked = agent_runner(_built(D("find", text="加")), driver)
    r.start("试试")
    wait_end(r)
    assert ("find", "加") in driver.calls
    assert any("找到 1 项" in x for x in asked[-1]["done"])
    assert asked[-1]["note"] == "还有约 3 项没列出"


def test_said_names_finds_the_users_full_name_for_a_program():
    assert said_names("扫雷", ["打开练习扫雷，点开所有没有雷的格子"]) == ["练习扫雷"]
    assert said_names("便签", ["打开练习便签，把单号写进去"]) == ["练习便签"]
    assert said_names("练习扫雷", ["打开练习扫雷"]) == []
    assert said_names("QQ", ["给张三发消息"]) == []


def test_route_needs_exactly_one_me():
    driver = FakeDriver(page=(("e1", "第0行： 2 口 4"), ("e2", "第1行： 2 口 口")))
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="游戏", inputs={}),
                                   D("route", to="4", me="2"), D("finish", result="好")], driver)
    r.start("合出 64")
    wait_end(r)
    assert not [c for c in driver.calls if c[0] in ("tap", "key")]
    assert any("有 2 个" in x for x in asked[-1]["done"])


def test_walk_goes_on_without_asking_and_the_map_reaches_the_model():
    from test_walk import Maze

    maze = Maze()
    driver = FakeDriver()
    driver.elements = lambda: [(f"e{i}", t) for i, t in enumerate(maze.texts())]
    driver.press_key = lambda key: (driver.calls.append(("key", key)), maze.press(key))
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="迷宫", inputs={}), D("walk", key="Up"),
                                   D("walk", key="Up"), D("finish", result="好")], driver)
    r.start("走迷宫找钥匙")
    wait_end(r)
    first = next(x for x in asked[2]["done"] if x.startswith("walk"))
    assert "前进 2 下" in first and "右边通路" in first  # 一次走到岔路口
    assert "自己的地图" in asked[2]["note"] and "(2,0)" in asked[2]["note"]
    assert len(asked) == 4  # 一共只问了 4 次模型


def test_walk_turns_to_a_compass_direction_by_itself():
    from test_walk import Maze

    maze = Maze()
    driver = FakeDriver()
    driver.elements = lambda: [(f"e{i}", t) for i, t in enumerate(maze.texts())]
    driver.press_key = lambda key: (driver.calls.append(("key", key)), maze.press(key))
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="迷宫", inputs={}), D("walk", key="Up"),
                                   D("walk", dir="南"), D("walk", to="2,0"), D("finish", result="好")], driver)
    r.start("走迷宫找钥匙")
    wait_end(r)
    keys = [c[1] for c in driver.calls if c[0] == "key"]
    assert keys[:3] == ["Up", "Up", "Right"]  # 面朝东，往南 = 先右转
    said = [x for x in asked[-1]["done"] if x.startswith("walk")]
    assert "已经在" in said[-1] or "到了" in said[-1]


def test_batch_goes_on_when_the_program_redraws_every_control():
    """扫雷、数独这类每点一下整盘重画、编号全换：按名字认得出就接着点，不用点一下问一次。"""
    driver = FakeDriver(page=(("e1", "1行1列未开"), ("e2", "1行2列未开"), ("e3", "1行3列未开")))
    clicked = []

    def click(ref):
        name = dict(driver.page)[ref]
        clicked.append(name)
        n = len(clicked) * 10  # 整盘重画：编号全是新的，点过的那格变成数字
        driver.page = [(f"e{n + i}", "已开" if t == name else t) for i, (_, t) in enumerate(driver.page)]

    driver.click = click
    batch = D("steps", list=[{"tool": "click", "args": {"target": r}} for r in ("e1", "e2", "e3")])
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="扫雷", inputs={}), batch, D("finish", result="好")],
                                  driver)
    r.start("点开")
    assert wait_end(r)["status"] == "done"
    assert clicked == ["1行1列未开", "1行2列未开", "1行3列未开"] and len(asked) == 3


def test_read_all_stitches_screenshots_when_controls_have_no_text():
    """读不到控件上的字的程序：程序自己一屏屏滚着截图拼成长图，认一次字，中间不问模型。"""
    content = np.random.default_rng(3).integers(0, 255, (900, 100, 3), dtype=np.uint8)
    driver = FakeDriver(page=(("e1", ""),))
    top = {"y": 0}
    driver.capture = lambda: content[top["y"]:top["y"] + 300]
    driver.scroll = lambda direction, amount=5, ref=None: top.update(y=min(top["y"] + 200, 600))
    seen_heights = []

    def read(image):
        seen_heights.append(image.shape[0])
        return "张三：周六爬山\n李四：好的"

    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="聊天", inputs={}), D("read_all"), D("finish",
                                                                                                         result="好")],
                                  driver)
    r._read_text = read
    r.start("看看群里说了什么")
    assert wait_end(r)["status"] == "done"
    assert seen_heights == [900] and len(asked) == 3  # 整页拼成一张，只认一次、只问三次模型
    assert any("截长图读全部" in x and "到头了" in x for x in asked[-1]["done"])


def test_reading_upwards_is_remembered_top_to_bottom_and_says_both_ends():
    from cyber_worker.automation.live import both_ends, keep_in_order

    viewed = {"最新的一条": None, "中间一条": None}
    keep_in_order(viewed, ["最早的一条", "中间一条", "最新的一条"])
    assert list(viewed) == ["最早的一条", "中间一条", "最新的一条"]
    assert "最上面是：「最早的一条" in both_ends(list(viewed)) and "最新的一条」" in both_ends(list(viewed))


def test_walk_on_a_whole_map_points_to_route():
    """整张地图都在画面上（没有「面朝东」这类字）：走路工具用不了，提示要指向寻路，不能让它自己数格子按方向键。"""
    driver = FakeDriver()
    rows = ["#####", "#我.G#", "#####"]
    driver.elements = lambda: [(f"e{i}", t) for i, t in enumerate(rows)]
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="迷宫", inputs={}), D("walk", dir="东"),
                                   D("finish", result="好")], driver)
    r.start("走到出口")
    wait_end(r)
    told = next(x for x in asked[2]["done"] if x.startswith("walk 失败"))
    assert "route" in told and "用 key、turn 走" not in told


def test_a_found_shot_comes_with_the_lines_around_it():
    from cyber_worker.automation.live import around
    brief = {"shots": [{"index": 1, "text": "家人们被黄牛骗了，"}, {"index": 2, "text": "被我妈从家里面赶出来了，"},
                       {"index": 2, "repeat": True, "text": ""}, {"index": 3, "text": "她说再找不到男朋友，以后就别回去了，"},
                       {"index": 4, "text": "不回就不回。"}, {"index": 5, "text": "进山露营"}]}
    got = around(brief, 2)  # 原因在下一句：带上前后说的话
    assert "前一句：家人们被黄牛骗了" in got and "后面接着说：她说再找不到男朋友，以后就别回去了，不回就不回。" in got
    assert "进山露营" not in got and around(brief, 99) == ""


def test_a_video_named_with_other_brackets_is_still_found(tmp_path):
    from cyber_worker.automation.live import name_key
    assert name_key("【小白】新Mac mini 实测！") == name_key("「小白」新Mac mini实测!")
    folder = tmp_path / "「小白」新Mac mini Mac Studio实测！主观选购指南！"
    folder.mkdir()
    (folder / "brief.json").write_text("{}")
    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), FakeLibrary(), sleep=lambda s: None)
    r.video_dir = tmp_path
    assert r._brief_folder("【小白】新Mac mini Mac Studio实测！主观选购指南！") == folder


def test_controls_are_scrolled_into_view_before_acting():
    """画面外的控件先滚进来再点：光标、录像和你看到的都在它身上。"""

    class Revealing(FakeDriver):
        def reveal(self, ref):
            self.calls.append(("reveal", ref))

    driver = Revealing(page=(("e1", "打开"),))
    r, driver, _, _ = agent_runner(_built(D("click", target="e1")), driver)
    r.start("试试")
    wait_end(r)
    assert driver.calls.index(("reveal", "e1")) < driver.calls.index(("click", "e1"))


def test_scroll_to_the_end_uses_the_driver_edge_and_says_so():
    class Edge(FakeDriver):
        def scroll_edge(self, direction, ref=None, moved=None):
            self.calls.append(("edge", direction))
            moved()
            return True

    driver = Edge(page=(("e1", "第1集"),))
    r, driver, _, asked = agent_runner(_built(D("scroll", direction="down", edge=True)), driver)
    r.start("看最新一集")
    wait_end(r)
    assert ("edge", "down") in driver.calls
    assert any("到尽头" in x and "到头了" in x for x in asked[-1]["done"])


def test_find_by_pattern_hands_back_every_match():
    class Finder(FakeDriver):
        def find(self, text, pattern=""):
            self.calls.append(("find", text, pattern))
            self._got = [f"第{n}集$https://v/{n}.m3u8" for n in range(700, 801)]
            return len(self._got)

        def found(self):
            return self._got

    driver = Finder(page=(("e1", "第5集"),))
    r, driver, _, asked = agent_runner(_built(D("find", pattern=r"第(7\d\d|800)集")), driver)
    r.start("要700到800集的链接")
    wait_end(r)
    line = next(x for x in asked[-1]["done"] if x.startswith("找「"))
    assert "整页找到 101 处" in line and "第700集$https://v/700.m3u8" in line and "第800集$https://v/800.m3u8" in line


def test_finish_attaches_what_find_found_so_the_model_does_not_copy_it():
    class Finder(FakeDriver):
        def find(self, text, pattern=""):
            self._got = [f"第{n}集$https://v/{n}.m3u8" for n in range(700, 801)]
            return len(self._got)

        def found(self):
            return self._got

    driver = Finder(page=(("e1", "第5集"),))
    r, driver, _, asked = agent_runner(_built(D("find", pattern=r"第(7\d\d|800)集"),
                                              D("finish", result="找到 101 集，链接在下面", attach="found")), driver)
    r.start("要700到800集的链接")
    st = wait_end(r)
    assert any("attach" in x for x in asked[-1]["done"])  # 告诉模型可以让程序附上
    assert st["result"].startswith("找到 101 集，链接在下面\n\n第700集$https://v/700.m3u8")
    assert st["result"].endswith("第800集$https://v/800.m3u8")


def test_extract_hands_the_page_text_to_the_model_and_returns_the_pick():
    class Page(FakeDriver):
        def page_text(self):
            return "张三：质量差\n王五：挺好的"

    driver = Page(page=(("e1", "评论"),))
    r, driver, _, asked = agent_runner(_built(D("extract", query="说质量差的评论")), driver)
    r.extract = lambda text, query: ("张三：质量差" if "质量差" in text else "", True)
    r.start("看看哪些评论说质量差")
    wait_end(r)
    assert any("从这一页里挑「说质量差的评论」" in x and "张三：质量差" in x for x in asked[-1]["done"])


def test_extract_reports_progress_and_marks_a_pick_the_moment_it_is_found():
    class Page(FakeDriver):
        def page_text(self):
            return "张三：质量差，别买\n王五：挺好的"

        def text_bounds(self, quote, reveal=False):
            return ((1920.0 + 192, 108.0, 384.0, 54.0), "quote") if quote == "质量差，别买" else None

    driver = Page(page=(("e1", "评论"),))
    r, driver, *_ = agent_runner(_built(D("extract", query="说质量差的评论")), driver)
    shown = []
    def held(s):
        if s >= live_module.MARK_MIN:
            shown.append((s, r.state()["marks"], r.state()["progress"]["side"]))

    r._sleep = held

    def extract(text, query, on_part=None):
        on_part(1, 2, [{"quote": "质量差，别买", "note": "张三 · 说质量差"}, {"quote": "不在画面上", "note": "x"}])
        on_part(2, 2, [])
        return "张三：质量差", True

    r.extract = extract
    r.start("看看哪些评论说质量差")
    st = wait_end(r)
    (hold, marks, side), = shown  # 挑中的那一刻就标；画面上找不到的那条不标、照样计数
    assert marks == [{"id": 1, "box": (0.1, 0.1, 0.2, 0.05), "kind": "quote", "lines": [], "n": 1, "text": "张三 · 说质量差"}]
    assert side == "找到 1 条" and hold == live_module.reading_time("质量差，别买", "张三 · 说质量差")
    assert st["progress"]["main"] == "已读 2 / 2 行" and st["progress"]["side"] == "找到 2 条" and st["marks"] == []


def test_reading_time_grows_with_the_text():
    assert live_module.reading_time("短") == live_module.MARK_MIN
    assert live_module.reading_time("x" * 170) == pytest.approx(11.0)  # 170 个字母 ÷ 17 + 1
    assert live_module.reading_time("字" * 500) == live_module.MARK_MAX


def test_marks_clear_when_the_next_step_begins():
    class Page(FakeDriver):
        def page_text(self):
            return "张三：质量差"

        def text_bounds(self, quote, reveal=False):
            return ((1920.0, 0.0, 100.0, 20.0), "box")

    driver = Page(page=(("e1", "评论"), ("e2", "下一页")))
    r, driver, *_ = agent_runner(_built(D("extract", query="差评"), D("click", target="e2")), driver)
    r.extract = lambda text, query, on_part=None: (on_part(1, 1, [{"quote": "质量差", "note": "张三"}]), ("张三", True))[1]
    r.start("挑差评")
    st = wait_end(r)
    assert st["marks"] == []  # 点了下一页：标注不追着跑


def test_read_progress_guesses_the_total_and_time_from_the_scrollbar():
    assert live_module.read_progress(12, None, since=0.0, now=10.0) == {"main": "已读 12 条", "pct": None, "eta": "", "side": ""}
    got = live_module.read_progress(100, 0.25, since=0.0, now=30.0)
    assert got == {"main": "已读 100 / 约 400 条", "pct": 25, "eta": "还要 2 分钟", "side": ""}
    assert live_module.read_progress(400, 1.0, since=0.0, now=30.0)["main"] == "已读 400 条"


def test_after_extract_the_picks_are_scrolled_into_view_and_marked_one_by_one():
    revealed = []

    class Page(FakeDriver):
        def page_text(self):
            return "张三：质量差\n李四：用两天就坏了"

        def text_bounds(self, quote, reveal=False):
            revealed.append((quote, reveal))
            return ((1920.0, 0.0, 192.0, 54.0), "quote", [(1920.0, 0.0, 192.0, 27.0), (1920.0, 27.0, 96.0, 27.0)])

    driver = Page(page=(("e1", "评论"),))
    r, driver, *_ = agent_runner(_built(D("extract", query="差评")), driver)
    marked = []
    r._sleep = lambda s: marked.append(r.state()["marks"][0]) if s >= live_module.MARK_MIN else None
    r.extract = lambda text, query, on_part=None: (on_part(1, 2, [{"quote": "质量差", "note": "张三"}]),
                                                   on_part(2, 2, [{"quote": "用两天就坏了", "note": "李四"}]), ("两条", True))[2]
    r.start("挑差评")
    wait_end(r)
    assert revealed == [("质量差", True), ("用两天就坏了", True)]  # 每一段挑中的当场滚过去标
    assert [m["n"] for m in marked] == [1, 2]
    assert marked[0]["lines"] == [(0.0, 0.0, 0.1, 0.025), (0.0, 0.025, 0.05, 0.025)]  # 每一行一条荧光


def test_the_page_scrolls_along_while_the_model_reads_it():
    went = []

    class Page(FakeDriver):
        def page_text(self):
            return "一\n二\n三\n四"

        def scroll_to(self, direction, where, ref=None):
            went.append(where)
            return True

    r, *_ = agent_runner(_built(D("extract", query="差评")), Page(page=(("e1", "评论"),)))
    r.extract = lambda text, query, on_part=None: (on_part(2, 4, []), on_part(4, 4, []), ("", True))[2]
    r.start("挑差评")
    wait_end(r)
    assert went == [0.0, 0.5, 1.0]  # 先回到顶上，读到一半滚到一半


def test_picks_on_the_same_screen_are_marked_together_and_counted_one_by_one():
    class Page(FakeDriver):
        def page_text(self):
            return "甲\n乙\n丙"

        def text_bounds(self, quote, reveal=False):
            return ((1920.0, 0.0, 100.0, 20.0), "quote") if quote in ("甲差", "乙差") else None

    r, *_ = agent_runner(_built(D("extract", query="差评")), Page(page=(("e1", "评论"),)))
    shown = []

    def held(s):
        if s >= live_module.MARK_MIN:
            st = r.state()
            shown.append(([m["n"] for m in st["marks"]], st["progress"]["side"]))
            marked_ids.extend(st["marks"])

    marked_ids = []
    r._sleep = held
    r.extract = lambda text, query, on_part=None: (on_part(3, 3, [{"quote": q, "note": q} for q in ("甲差", "乙差", "丙差")]),
                                                   ("三条", True))[1]
    r.start("挑差评")
    st = wait_end(r)
    assert shown == [([1, 2], "找到 2 条")]  # 同一屏的两条一起标；数字和标出来的一致
    assert [m["id"] for m in marked_ids] == [1, 2]  # 第二条接在后面：第一条编号不变，页面上不会闪
    assert st["progress"]["side"] == "找到 3 条"


def test_marks_are_cleared_before_the_page_scrolls_to_the_next_pick():
    left_on = []

    class Page(FakeDriver):
        def page_text(self):
            return "甲\n乙"

        def text_bounds(self, quote, reveal=False):
            if reveal:
                left_on.append(list(r.state()["marks"]))  # 滚动开始时画面上还挂着什么
                return ((1920.0, 0.0, 100.0, 20.0), "quote")
            return None  # 不在同一屏：一条一批

    r, *_ = agent_runner(_built(D("extract", query="差评")), Page(page=(("e1", "评论"),)))
    two = [{"quote": "甲差", "note": "甲"}, {"quote": "乙差", "note": "乙"}]
    r.extract = lambda text, query, on_part=None: (on_part(2, 2, two), ("两条", True))[1]
    r.start("挑差评")
    wait_end(r)
    assert left_on == [[], []]  # 第二条滚过去之前，第一条的荧光、便签已经收掉


def test_found_goes_up_together_with_the_label():
    during = []

    class Page(FakeDriver):
        def page_text(self):
            return "甲"

        def text_bounds(self, quote, reveal=False):
            if reveal:
                during.append(r.state()["progress"]["side"])  # 还在滚：「找到」还不能先变
            return ((1920.0, 0.0, 100.0, 20.0), "quote")

    r, *_ = agent_runner(_built(D("extract", query="差评")), Page(page=(("e1", "评论"),)))
    r.extract = lambda text, query, on_part=None: (on_part(1, 1, [{"quote": "甲差", "note": "甲"}]), ("一条", True))[1]
    r.start("挑差评")
    st = wait_end(r)
    assert during == ["找到 0 条"] and st["progress"]["side"] == "找到 1 条"


def test_it_rereads_the_task_only_when_the_question_on_screen_changed():
    """题目那块没变就照旧做；同一个控件上的那句要求换了（验证码换了要求）才重新审题，原样再做拦一次，坚持就放行。"""
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import Reread
    pick = NS(tool="click_look", args={"look": "有汽车的图片", "all": True})
    before = [("e1", "请选择所有包含汽车的图片"), ("e2", "验证"), ("e3", "剩余 30 秒")]
    r = Reread()
    r.acted(pick, before)
    assert r.review([("e1", "请选择所有包含汽车的图片"), ("e2", "验证"), ("e3", "剩余 28 秒")]) is None  # 只有计时变了
    assert r.hold(pick) is None
    r.acted(pick, before)
    note = r.review([("e1", "请选择所有包含红绿灯的图片"), ("e2", "验证"), ("e4", "验证失败，请重试")])
    assert "包含汽车" in note and "包含红绿灯" in note
    assert r.hold(pick)  # 照旧题原样再来：拦下
    assert r.hold(pick) is None  # 还坚持：放行
    r.acted(pick, before)
    r.review([("e1", "请选择所有包含红绿灯的图片"), ("e2", "验证")])
    assert r.hold(NS(tool="zoom", args={"ask": "题目写的什么"})) is None and r.hold(pick) is None  # 先看过了：放行
    r.acted(NS(tool="click", args={"ref": "e3"}), [("e1", "图标（下边，从上数第 1 个）"), ("e3", "收藏 129")])
    assert r.review([("e1", "图标（下边）"), ("e3", "收藏 130")]) is None  # 图标按位置的叫法变了：不是换题，点错了能马上点回来
    page = [(f"e{i}", f"第 {i} 条新闻标题在这里") for i in range(10)]
    r.acted(NS(tool="click", args={"ref": "e9"}), page)
    assert r.review([(f"e{i}", f"另一页的第 {i} 条标题") for i in range(10)]) is None  # 整页换了：不算换题


def test_a_step_label_is_short_and_never_half_a_sentence():
    """字幕上的步骤名：模型给了短名字就用它；没给就取第一个小句，放不下截断加省略号，结尾不留逗号。"""
    from cyber_worker.engine import planner
    assert planner.step_name({"name": "「验证区域」。"}) == "验证区域" and planner.step_name({}) == ""
    assert planner.step_name({"name": "当前画面上所有图片格子"}) == "当前画面上所有图"
    assert live_module.label_of("请依次点击：猫、帽子，狗在后面") == "请依次点击：猫、帽子"
    assert live_module.label_of("当前画面上所有图片格子里的内容，看看有没有") == "当前画面上所有图片格子里…"
    assert live_module.label_of("好的，") == "好的"
    assert live_module.with_verb("找", "选甜甜圈图") == "选甜甜圈图"
    assert live_module.label_of("代表「地」的图标（可能是土地、山、石头之类的图案）") == "代表「地」的图标"
    assert live_module.label_of("红色的电吉他(左上角") == "红色的电吉他"
    assert live_module.with_verb("放大看", "验证区域") == "放大看验证区域"


def test_screens_are_joined_by_their_overlap_and_same_words_are_not_merged():
    acc: list[str] = []
    assert live_module.merge_screen(acc, ["妈妈 好的", "爸爸 收到", "妈妈 好的"])
    assert live_module.merge_screen(acc, ["爸爸 收到", "妈妈 好的", "我 好的", "妈妈 好的"])
    assert acc == ["妈妈 好的", "爸爸 收到", "妈妈 好的", "我 好的", "妈妈 好的"]
    assert not live_module.merge_screen(acc, ["姐姐 晚饭吃饺子"])  # 和上一屏没有重合：中间可能漏了


def test_yesterday_as_a_marker_also_matches_how_feeds_write_it():
    """朋友圈不写「昨天」写「1天前」：边界写「昨天」也认得出过了今天。"""
    m = live_module.marker("昨天")
    assert all(m.search(t) for t in ("昨天 18:20", "1天前", "3 天前"))
    assert not m.search("16小时前")


def test_the_range_between_two_markers_and_which_way_time_runs():
    page = ["没有更早的消息了", "前天", "a", "昨天", "b", "b", "c", "今天", "d"]
    lines = live_module.content_lines(page)
    part, a, b = live_module.between(lines, live_module.marker("昨天"), live_module.marker("今天"))
    assert part == ["b", "b", "c"] and a and b
    assert live_module.between(lines[::-1], live_module.marker("昨天"), live_module.marker("今天"))[0] == ["c", "b", "b"]
    assert live_module.between(lines, None, live_module.marker("前天"))[0] == []
    assert live_module.time_order(["前天", "x 09:10", "昨天", "y 08:00", "今天"]) == 1
    assert live_module.time_order(["今天 12:00", "昨天 18:00", "前天 08:00"]) == -1
    assert live_module.time_order(["妈妈 08:01", "爸爸 09:30", "我 11:02"]) == 1 and live_module.time_order(["没有时间"]) == 0
    assert live_module.marker("第(1|2)集").search("第2集") and live_module.marker("a+(").search("a+(")


def test_read_all_reads_yesterday_by_going_up_to_its_start_and_down_to_today():
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import LiveRunner, Run
    r = LiveRunner(None, sleep=lambda s: None)
    viewed: dict = {}
    said = r._read_all(Run("r1", "读昨天"), NS(args={"from": "昨天", "to": "今天"}, think=""), _Chat(_chat_lines()), viewed)
    assert "读了 14 条" in said and "读全了" in said, said
    assert "「爸爸 09:00 收到」" in said and "「我 23:00 好的」" in said
    said = r._read_all(Run("r2", "读前天"), NS(args={"from": "前天", "to": "昨天"}, think=""), _Chat(_chat_lines()), viewed)
    assert "读了 10 条" in said and "读全了" in said, said
    said = r._read_all(Run("r3", "读到前天为止"), NS(args={"to": "昨天"}, think=""), _Chat(_chat_lines()), viewed)
    assert "读了 11 条" in said and "读全了" in said, said  # 从最开头（「前天」那行也算一条）读到「昨天」之前
    said = r._read_all(Run("r4", "读后天"), NS(args={"from": "后天"}, think=""), _Chat(_chat_lines()), viewed)
    assert "没有读" in said


def test_messages_belong_to_the_nearest_time_label_above_them():
    """QQ、微信：隔一阵才有一个时间标签，今天的只写钟点。昨天 = 第一个「昨天」标签之后、第一个只有钟点的标签之前；
    中间的「昨天 23:10」标签不算一条消息。结尾标记只在开头之后找。"""
    lines = ["08:02", "早上的旧消息", "昨天 21:30", "妈妈 吃了吗", "爸爸 吃了", "昨天 23:10", "我 晚安", "08:15", "姐姐 早"]
    part, a, b = live_module.between(lines, live_module.marker("^昨天"), live_module.marker(r"^\d{1,2}:\d{2}$"))
    assert part == ["妈妈 吃了吗", "爸爸 吃了", "我 晚安"] and a and b


def test_a_half_shown_item_at_the_edge_is_replaced_by_the_full_one():
    """两屏边上那条只露一半（读出来只有头像那一格）：按中间重合的那串接上，露一半的换成完整的，不算两条。"""
    acc = ["妈 | 妈妈07:40 | 奶奶说想你们了", "爸 | 爸爸08:02 | 收到", "小 | 小舅08:10 | 好的", "姐"]
    assert live_module.merge_screen(acc, ["妈妈07:40 | 奶奶说想你们了", "爸 | 爸爸08:02 | 收到", "小 | 小舅08:10 | 好的",
                                          "姐 | 姐姐08:30 | 好的", "我 | 我09:00 | 好的"])
    assert acc == ["妈 | 妈妈07:40 | 奶奶说想你们了", "爸 | 爸爸08:02 | 收到", "小 | 小舅08:10 | 好的", "姐 | 姐姐08:30 | 好的",
                   "我 | 我09:00 | 好的"]


def test_an_alarming_status_that_never_changes_while_the_screen_does_is_marked_as_possibly_stale():
    """「验证码已经过期」写在控件说明里好几步都没变，画面别处一直在变：标出来可能是旧的；画面没变过就不标。"""
    stale = live_module.StaleNotes()
    expired = ("e1", "验证码已经过期，请重新选中该复选框")
    assert "可能是旧的" not in stale.mark((expired, ("e2", "选出汽车")))[0][1]
    assert "可能是旧的" not in stale.mark((expired, ("e2", "选出公交车")))[0][1]
    assert "可能是旧的" in stale.mark((expired, ("e2", "选出摩托车")))[0][1]
    calm = live_module.StaleNotes()
    for _ in range(4):
        got = calm.mark((("e1", "密码错误"), ("e2", "登录")))
    assert "可能是旧的" not in got[0][1]  # 画面一直没变：那就是现在的状态


def _picture_driver(rows: int = 3000, per_point: float = 2.0):
    """从截图上认字的程序（微信这类）：控件读得到一堆字，但都是认出来的；按点滚，1 点 = per_point 像素。"""
    content = np.random.default_rng(5).integers(0, 255, (rows, 100, 3), dtype=np.uint8)
    driver = FakeDriver(page=(("e1", "认出来的字" * 10),))
    top, dists = {"y": 0.0}, []
    driver.from_picture = lambda: True
    driver.view_height = lambda ref=None: 150.0
    driver.capture = lambda: content[int(top["y"]):int(top["y"]) + 300]

    def scroll_by(direction, points, ref=None):
        dists.append(points)
        moved = points * per_point * (1 if direction == "down" else -1)
        top.update(y=max(0.0, min(top["y"] + moved, rows - 300)))

    driver.scroll_by = scroll_by
    return driver, top, dists


def test_text_read_off_the_screen_is_read_as_one_long_shot_scrolled_by_the_visible_height():
    driver, _top, dists = _picture_driver()
    heights = []
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="朋友圈", inputs={}), D("read_all"), D("finish",
                                                                                                          result="好")],
                                  driver)
    r._read_text = lambda image: heights.append(image.shape[0]) or "张三：周六爬山"
    r.start("看看朋友圈")
    assert wait_end(r)["status"] == "done"
    assert heights == [3000]  # 整页拼成一张，最后只认一次，不是每屏认一遍
    assert dists[0] == pytest.approx(90)  # 第一下滚六成
    assert dists[1] == pytest.approx(120)  # 量出 1 点 = 2 像素，往后每下滚看得见的八成（240 / 300 像素）
    assert any("截长图读全部" in x and "到头了" in x for x in asked[-1]["done"])


def test_a_range_read_stops_as_soon_as_the_end_marker_shows_up():
    driver, _top, dists = _picture_driver()
    strips = []

    def read(image):
        if image.shape[0] > 300:  # 最后整张认一次
            return "张三：今天的\n李四：也是今天的\n昨天\n王五：昨天的"
        strips.append(image.shape[0])
        return "昨天" if len(strips) == 3 else "今天的"

    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="朋友圈", inputs={}), D("read_all", to="昨天"),
                                   D("finish", result="好")], driver)
    r._read_text = read
    r.start("看看今天的朋友圈")
    assert wait_end(r)["status"] == "done"
    assert dists[0] == 150 and len(dists) == 3  # 先往上翻到顶（已经在顶上：一下就知道），往下第二下就看到「昨天」：不再翻
    done = next(x for x in asked[-1]["done"] if "按范围读" in x)
    assert "读了 2 条" in done and "读全了" in done


def test_reading_since_today_stops_at_the_first_older_item_however_the_app_writes_time():
    """朋友圈不写「昨天」，写「16小时前」「1天前」：since 今天 按时间认，比今天早的那条就是尽头。"""
    driver, _top, dists = _picture_driver()
    strips = []

    def read(image):
        if image.shape[0] > 300:
            return "张三：今天的\n2分钟前\n李四：也是今天的\n1天前\n王五：昨天的"
        strips.append(image.shape[0])
        return "1天前" if len(strips) == 3 else "2分钟前"

    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="朋友圈", inputs={}), D("read_all", since="今天"),
                                   D("finish", result="好")], driver)
    r._read_text = read
    r.start("看看今天的朋友圈")
    assert wait_end(r)["status"] == "done"
    assert len(dists) == 3  # 先到顶，往下第二下就看到比今天早的：不再翻
    done = next(x for x in asked[-1]["done"] if "按范围读" in x)
    assert "读了 3 条" in done and "读全了" in done, done


def test_after_reading_a_long_feed_it_jumps_straight_back_to_one_item():
    driver, top, dists = _picture_driver()
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="朋友圈", inputs={}), D("read_all"),
                                   D("scroll_to_item", item="黄润兰"), D("finish", result="好")], driver)
    r._read_text = lambda image: ""
    r.read_placed = lambda image: [("张三：早", 100.0, 40.0), ("黄润兰：吃饭了\n配图", 1600.0, 80.0),
                                   ("李四：晚安", 2800.0, 40.0)]
    r.start("看看朋友圈")
    assert wait_end(r)["status"] == "done"
    assert any("滚到了「黄润兰：吃饭了」" in x for x in asked[-1]["done"])
    assert top["y"] <= 1600 <= top["y"] + 300 - 40  # 那一条真在画面上
    assert dists[-1] > 500  # 一下滚回去，不是一屏屏翻


def test_a_long_feed_read_keeps_each_posts_pictures_for_the_answer(tmp_path):
    """截长图读动态：每条的配图从长图里切下来存进图片库，编号写在那一条后面，模型能图文一起给用户看。"""
    from cyber_worker.automation.media import captures

    driver, _top, _dists = _picture_driver()
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="朋友圈", inputs={}), D("read_all"),
                                   D("finish", result="好")], driver)
    r.capture_dir = tmp_path
    r._read_text = lambda image: ""
    r.read_placed = lambda image: [("张三：早", 100.0, 40.0, ()),
                                   ("黄润兰：吃饭了\n[图片]", 1600.0, 200.0, ((10.0, 1650.0, 60.0, 120.0),)),
                                   ("李四：晚安", 2800.0, 40.0)]
    r.start("看看朋友圈")
    assert wait_end(r)["status"] == "done"
    done = next(x for x in asked[-1]["done"] if "截长图" in x)
    assert "存好了 1 张" in done and "\"type\": \"read\"" in done and "读到的 3 条" in done
    seen = "\n".join(asked[-1]["viewed"]) if isinstance(asked[-1].get("viewed"), list) else str(asked[-1])
    rel = re.search(r"黄润兰：吃饭了（配图：截图编号 (\S+?)）", seen).group(1)
    meta = captures.meta(tmp_path, rel)
    assert (meta["w"], meta["h"]) == (60, 120) and meta.get("from")  # 切的是那张图，带着整条动态的样子


def test_jumping_to_something_never_read_says_to_read_first():
    from cyber_worker.automation.agent.scroll_index import Placed, ScrollIndex

    items = [Placed("黄润兰：吃饭了", 600, 40), Placed("黄润兰：又吃饭了", 900, 40), Placed("张三：早", 100, 40)]
    index = ScrollIndex("微信", items, view=0, height=300, per_point=2.0)
    assert index.find("黄润兰") == [0, 1] and index.find("张 三") == [2]
    assert index.find("黄润蓝：吃饭了") == [0]  # 认字错了一个字也认得出
    assert index.find("王五") == []
    assert index.distance(0) == (600 - 75) / 2  # 放在看得见的四分之一处，按量好的比例换成点


def test_controls_read_while_scrolling_keep_their_place_in_the_whole_content():
    from cyber_worker.automation.agent.tools.places import ScreenPlaces

    places = ScreenPlaces(top=100.0)
    places.add([("e1", "张三：早"), ("e2", "李四：好")], {"e1": (0, 120, 10, 20), "e2": (0, 400, 10, 20)}.get)
    places.add([("e2", "李四：好"), ("e3", "王五：晚安")], {"e2": (0, 150, 10, 20), "e3": (0, 450, 10, 20)}.get)  # 滚了 250
    index = places.index("微信", 400.0, None)
    assert [(p.text, p.top, p.ref) for p in index.items] == [("张三：早", 120, "e1"), ("李四：好", 400, "e2"),
                                                            ("王五：晚安", 700, "e3")]
    assert index.view == 350  # 画面顶上现在在内容的 350 处


def test_only_the_scrolling_pane_is_stitched_when_a_side_column_stays_put():
    from cyber_worker.automation.vision.longshot import Long

    feed = np.random.default_rng(7).integers(0, 255, (1200, 300, 3), dtype=np.uint8)
    nav = np.random.default_rng(8).integers(0, 255, (300, 100, 3), dtype=np.uint8)  # 左边的导航栏一直不动

    def screen(y):
        return np.hstack([nav, feed[y:y + 300]])

    long = Long()
    long.add(screen(0))
    for y in (200, 400, 600):
        long.add(screen(y))
    assert long.gaps == 0 and long.shift == 200  # 每一下都接上了
    assert long.span[0] >= 96 and long.image().shape == (900, long.span[1] - long.span[0], 3)  # 只拼了在滚的那一栏


def test_a_playing_video_in_the_overlap_does_not_break_the_long_shot():
    """朋友圈里的视频自己在播：两屏重叠里那一块换了画面，还是接得上。"""
    from cyber_worker.automation.vision.longshot import Long

    rng = np.random.default_rng(3)
    feed = rng.integers(0, 255, (1400, 400), dtype=np.uint8)
    video = (slice(380, 560), slice(60, 240))     # 内容里视频所在的那块

    def screen(y, frame):
        page = feed.copy()
        page[video] = np.random.default_rng(frame).integers(0, 255, (180, 180), dtype=np.uint8)
        return page[y:y + 400]

    long = Long()
    long.add(screen(0, 1))
    long.add(screen(200, 2))
    assert long.shift == 200 and long.gaps == 0


def _chat_page(lines, rows=6, at=0):
    """一屏放 rows 行的聊天网页，旧的在上：滚一下走 1 行。"""
    class Page(FakeDriver):
        pos = at

        def elements(self):
            return tuple((f"e{i}", t) for i, t in enumerate(lines))[self.pos:self.pos + rows]

        def scroll(self, direction, amount=5, ref=None):
            last = max(0, len(lines) - rows)
            self.pos = min(last, self.pos + 1) if direction == "down" else max(0, self.pos - 1)

        def rect(self, ref):
            return (2000.0, 100.0 + 60 * (int(ref[1:]) - self.pos), 300.0, 40.0)
    return Page()


def _read_since(driver, **args):
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="网页", inputs={}), D("read_all", **args),
                                   D("finish", result="好")], driver)
    r.start("看看从昨天到现在的消息")
    assert wait_end(r)["status"] == "done"
    return next(x for x in asked[-1]["done"] if "按范围读" in x)


CHAT = ["三年二班（46）", "前天 18:20", "王老师：口算第 20 页", "昨天 16:42", "李老师：抄写生字三遍", "小宇妈妈：收到啦谢谢",
        "昨天 17:05", "陈老师：回执下周六之前交给我", "周三", "今天 08:10", "周老师：明天带英语字典", "陈老师：改到周五放学前交"]


def test_reading_since_yesterday_in_a_chat_with_the_oldest_on_top_reads_down_to_the_newest():
    """聊天网页旧的在上：「昨天」是开头，往下读到底；不能一碰到「前天」就当读完了。"""
    for rows in (8, 4):  # 一屏看得到几个时间标签，和一屏只有一个标签、边读边看出来
        told = _read_since(_chat_page(CHAT, rows), since="昨天")
        assert "读全了：" in told and "最后一条「陈老师：改到周五放学前交」" in told, (rows, told)
        assert "第一条「李老师" in told or "第一条「昨天 16:42" in told, (rows, told)


def test_a_chat_inside_one_big_block_is_not_read_as_one_line():
    """整页聊天在网页结构里是同一块：一句一行地读，不能拼成一条（「昨天」「前天」挤在一起，按时间读就是 0 条）。"""
    for rows in (12, 8):
        driver = _chat_page(CHAT, rows)
        driver.groups = lambda: {f"e{i}": "body" for i in range(len(CHAT))}
        told = _read_since(driver, since="昨天")
        assert "读全了：" in told and "最后一条「陈老师：改到周五放学前交」" in told, (rows, told)


def test_one_post_with_a_few_times_in_it_is_still_one_line():
    from cyber_worker.automation.agent.tools.read import entries
    seen = {f"e{i}": t for i, t in enumerate(["甲", "好用", "昨天 10:00", "乙", "同感", "昨天 11:00", *"abcdefg"])}
    groups = {f"e{i}": "post" for i in range(6)}
    assert entries(seen, groups)[0][1] == "甲 | 好用 | 昨天 10:00 | 乙 | 同感 | 昨天 11:00"


def test_the_browser_bar_is_dropped_before_lines_are_joined():
    """标签页、地址栏在滚动区外面：先去掉，不和屏上最后一条连在一起，时间标签也不会被挤出主栏。"""
    from cyber_worker.automation.agent.tools.read_scroll import in_view
    rects = {"e1": (600.0, 200.0, 60.0, 20.0), "e2": (300.0, 300.0, 400.0, 20.0), "e3": (80.0, 40.0, 200.0, 20.0)}
    seen = {"e1": "昨天 09:12", "e2": "收到", "e3": "标签页：项目三组"}
    assert list(in_view(seen, rects.get, (80.0, 100.0, 1100.0, 800.0))) == ["e1", "e2"]
    assert in_view(seen, rects.get, None) == seen


def test_a_marker_is_named_by_the_word_that_was_asked_for():
    """内部的匹配规则不念给模型听：写的是「昨天」，说的也是「昨天」。"""
    from cyber_worker.automation.agent.state import marker, said
    from cyber_worker.automation.agent.timebound import AnyOf
    from cyber_worker.automation.agent.tools.read import range_report
    day, name = marker("昨天"), marker("张三")
    assert said(day) == "昨天" and said(name) == "张三" and said(None) == ""
    told = range_report(["a"], day, AnyOf(day, name), True, True, 0)
    assert told.startswith("按范围读（「昨天」、「昨天、或张三」）"), told


def test_from_a_day_in_a_chat_is_read_by_time_not_by_the_word():
    told = _read_since(_chat_page(CHAT, 8), **{"from": "昨天"})
    assert "读全了：" in told and "第一条「昨天 16:42" in told and "最后一条「陈老师：改到周五放学前交」" in told, told
    told = _read_since(_chat_page(CHAT, 8), **{"from": "昨天", "to": "今天"})  # 只要昨天一天的
    assert "读全了：" in told and "最后一条「周三」" in told, told


def test_reading_since_yesterday_still_stops_early_when_the_newest_is_on_top():
    feed = ["今天 09:00", "甲：今天发的这条", "昨天 20:00", "乙：昨天发的这条", "前天 10:00", "丙：前天发的这条",
            "12月1日", "丁：很早以前的"]
    driver = _chat_page(feed, rows=4)
    told = _read_since(driver, since="昨天")
    assert "读全了：" in told and "丙" not in told.split("最后一条")[1][:30], told


def test_a_range_read_in_full_can_be_handed_in():
    from cyber_worker.engine.planner import Situation
    from cyber_worker.engine.planner.tools.control import not_read_through
    done = ("按范围读（「比「昨天」早的」）：读了 8 条。两头的边界都看到了，读全了：直接照它回答",)
    s = Situation(task="看看从昨天到现在的消息", done=done, screen=(("e1", "今天 08:10"),))
    assert not_read_through({"result": "作业有三样"}, s) == ""
    assert not_read_through({"result": "作业有三样"}, Situation(task=s.task, done=("打开网页",), screen=s.screen))
    # 只看了用户发来的照片：画面是上一件事留下的，不算没读到底
    photo = Situation(task="看看我今天的妆，哪里要补", done=("看了图「a.jpg」：唇有点干",), screen=s.screen)
    assert not_read_through({"result": "补一下唇"}, photo) == ""


def test_a_bare_weekday_someone_typed_is_not_a_time_divider():
    """有人回了句「周三」：不管今天星期几，都不能当成比「昨天」早的标签。"""
    from datetime import datetime

    from cyber_worker.automation.agent.timebound import day_range
    for day in range(21, 28):
        older, _ = day_range("昨天", "", datetime(2026, 12, day, 9))
        older.labels = True
        assert not older.search("周三") and not older.search("周三\n今天 08:10")
        assert older.search("前天 18:20")
    older, _ = day_range("昨天", "", datetime(2026, 12, 25, 9))
    older.labels = True
    assert older.search("星期三") and older.search("周三 09:30")


def test_long_block_is_kept_whole():
    """整页就是一段的（日志、命令输出）整块留着，不会因为超过平时的名额就没了；真放不下的写明没显示完。"""
    common = sys.modules[off_screen.__module__]
    log = "行" * (common.VIEWED_MAX + 3000)
    assert off_screen(dict.fromkeys(["前面的", log, "后面的"]), ()) == ("前面的", log, "后面的")
    (kept,) = off_screen({"行" * (common.BLOCKS_MAX + 1): None}, ())
    assert kept.endswith(common.CLIPPED)


def test_conclusion_over_all_needs_a_whole_read():
    from cyber_worker.automation.agent.guards.finish import add_read_gap, over_claims
    short = ["滚动读全部（到头了）：……；有一段太长没读全：只读到「145 cvcp」，后面的没看到。回答时照实说"]
    assert "145 cvcp" in over_claims("200 行里最大的是 assetutil", short)
    assert "只算读到的部分" in add_read_gap("200 行里最大的是 assetutil", short)
    assert not over_claims("只读到第 145 行，这里面最大的是 assetutil", short)
    assert not over_claims("最近更新在 9 月", short)
    assert not over_claims("200 行里最大的是 dig", [*short, "滚动读全部（到头了）：看过的内容都在"])
