"""screenshot 的滚动长图、capture_desktop：截哪一段、滚回原处、截之前的规矩。"""
from __future__ import annotations

from types import SimpleNamespace as NS

import cv2
import numpy as np
import pytest
from test_scroll_capture import BODY, FOOT, HEAD, VIEW, W, page, view

from cyber_worker.automation.agent.tools import desktop_shot
from cyber_worker.automation.agent.tools.screenshot import png
from cyber_worker.automation.agent.tools.shot_fit import block_rows
from cyber_worker.automation.agent.tools.show_blocks import _capture_pic
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.live import LiveError, LiveRunner
from cyber_worker.automation.media import captures
from cyber_worker.engine.planner import Rejected, Situation, check

LINES = {500: "帮我给孩子起名字", 1500: "易读错"}  # 内容的第几行写着什么


class Chat:
    """一个能滚的窗口：1 点 = 1 像素。"""

    def __init__(self, at: int = 1700) -> None:
        self.content, self.at = page(), at

    def capture(self):
        return view(self.content, self.at, button=(130, 300))

    def scroll_by(self, way, dist, ref=None):
        self.at = int(min(len(self.content) - BODY, max(0, self.at + (dist if way == "down" else -dist))))

    def view_height(self, ref=None):
        return float(BODY)

    def geometry(self):
        return WindowGeometry(0, 0, W, VIEW, scale=1.0, handle=0)

    def app_name(self):
        return "手机"

    def rect(self, ref):
        return (20, HEAD + 600 - self.at, 200, 900)


def runner(tmp_path, chat):
    r = LiveRunner(None)
    r.capture_dir = tmp_path
    r._begin = lambda *a, **k: NS(failed=False, think="")
    r._sleep, r._check, r._touch = (lambda s: None), (lambda: None), (lambda: None)
    r._seen_label = lambda driver, ref: "长消息"
    r.read_placed = lambda img: [(t, HEAD + y - chat.at, 20) for y, t in LINES.items() if 0 <= y - chat.at < BODY - 20]
    return r


def shoot(r, driver, tmp_path, **args):
    said = r._screenshot(None, NS(args=args, think=""), driver)
    assert "截图编号" in said, said
    rel = said.split("截图编号 ")[1].split("（")[0]
    return cv2.imread(str(tmp_path / rel)), said


def test_a_range_is_found_above_and_kept_with_header_and_input_bar(tmp_path):
    chat = Chat()
    img, said = shoot(runner(tmp_path, chat), chat, tmp_path, long=True, start="帮我给孩子起名字", end="易读错")
    assert np.array_equal(img[HEAD:-FOOT], chat.content[500 - 16:1520 + 16])  # 悬浮按钮不在里面
    assert (img[:HEAD] == 200).all() and (img[-FOOT:] == 90).all()
    assert "没接上" not in said and abs(chat.at - 1700) <= 5  # 滚回原来的地方
    pic = _capture_pic(tmp_path, said.split("截图编号 ")[1].split("（")[0])
    assert pic["long"] is True and pic["about"].startswith("长截图 · ")  # 拼起来的，看图时角上写「长截图」


def test_the_same_question_asked_twice_is_told_apart_by_the_ending(tmp_path, monkeypatch):
    monkeypatch.setitem(LINES, 1650, "帮我给孩子起名字")  # 后来又问了一遍
    chat = Chat(at=1950)
    img, _ = shoot(runner(tmp_path, chat), chat, tmp_path, long=True, start="帮我给孩子起名字", end="易读错")
    assert np.array_equal(img[HEAD:-FOOT], chat.content[500 - 16:1520 + 16])


def test_an_ending_further_down_still_finds_the_nearest_start(tmp_path):
    chat = Chat(at=900)
    img, _ = shoot(runner(tmp_path, chat), chat, tmp_path, long=True, start="帮我给孩子起名字", end="易读错")
    assert np.array_equal(img[HEAD:-FOOT], chat.content[500 - 16:1520 + 16]) and abs(chat.at - 900) <= 5


def test_the_whole_page_from_the_top(tmp_path):
    chat = Chat()
    img, _ = shoot(runner(tmp_path, chat), chat, tmp_path, long=True, whole=True)
    assert np.array_equal(img[HEAD:-FOOT], chat.content)


def test_one_item_taller_than_the_window_is_captured_whole_without_bars(tmp_path):
    chat = Chat()
    img, _ = shoot(runner(tmp_path, chat), chat, tmp_path, target="e5")
    assert np.array_equal(img, chat.content[600 - 16:1500 + 16, 20:220])


def test_words_that_are_not_there_say_so(tmp_path):
    chat = Chat()
    said = runner(tmp_path, chat)._screenshot(None, NS(args={"long": True, "start": "没有这句"}, think=""), chat)
    assert "失败" in said and "没有这句" in said and abs(chat.at - 1700) <= 5


def test_desktop_window_region_copy_and_save(tmp_path, monkeypatch):
    r, sent = runner(tmp_path, Chat()), []
    img = np.full((300, 400, 3), 240, np.uint8)
    img[100:160, 200:300] = (10, 80, 160)
    data = cv2.imencode(".png", img)[1].tobytes()
    monkeypatch.setattr(desktop_shot, "backend", lambda: NS(
        window=lambda p, w: (data, "终端", ""), front=lambda: (data, "Safari", "")))
    r.locate = lambda png, look: (0.5, 1 / 3, 0.75, 160 / 300)
    r.clipboard_image, r._allow_glance, ops = sent.append, lambda p: None, []
    r._op = lambda run, kind, info, at=None: ops.append(kind)
    out = tmp_path / "out"
    out.mkdir()
    said = r._capture_desktop(None, NS(think="", args={
        "area": "window", "program": "终端", "look": "蓝色那块", "copy": True, "save": str(out)}))
    assert "116×76" in said and "已复制" in said and len(sent) == 1 and len(list(out.iterdir())) == 1
    assert ops == ["shutter"]  # 截用户的窗口：直播画面上没有它，只响一声
    r.locate = lambda png, look: None
    assert "没找到" in r._capture_desktop(None, NS(args={"area": "window", "look": "验证码"}, think=""))
    monkeypatch.setattr(desktop_shot, "backend", lambda: (_ for _ in ()).throw(LiveError("截不了")))
    assert "失败" in r._capture_desktop(None, NS(args={"area": "screen"}, think=""))


@pytest.mark.parametrize(("task", "args", "ok"), [
    ("帮我截个全屏", {"area": "screen"}, True),
    ("截一下这个网页", {"area": "screen"}, False),
    ("截一下这个网页里的验证码", {"area": "window", "look": "验证码"}, True),
    ("今天天气怎么样", {"area": "window"}, False),
    ("把终端截给我", {"area": "window", "program": "终端"}, True),
    ("截一下终端", {"area": "window", "program": "微信"}, False),
])
def test_the_desktop_is_only_captured_when_the_user_asked(task, args, ok):
    raw = {"tool": "capture_desktop", "args": args, "think": "截图"}
    if ok:
        assert check(raw, Situation(task=task)).tool == "capture_desktop"
    else:
        with pytest.raises(Rejected, match="ask_user"):
            check(raw, Situation(task=task))


class Stubborn(Chat):
    """按距离滚到一半就滚不动了（滚轮落在不能滚的地方），翻页还行；滚动条说得出到没到底。"""

    def __init__(self, pages: bool = True) -> None:
        super().__init__(at=0)
        self.pages = pages

    def scroll_by(self, way, dist, ref=None):
        if way == "up" or self.at < 700:
            super().scroll_by(way, dist, ref)

    def scroll(self, way, amount, ref=None):
        if self.pages:
            super().scroll_by(way, 200)

    def scroll_fraction(self, way, ref=None):
        return self.at / (len(self.content) - BODY)


def test_a_stall_before_the_end_is_pushed_on_with_page_keys(tmp_path):
    chat = Stubborn()
    img, said = shoot(runner(tmp_path, chat), chat, tmp_path, long=True, whole=True)
    body = img[HEAD:-FOOT]
    assert np.array_equal(body[:, 200:], chat.content[:, 200:]) and "没截全" not in said  # 右边那几列没有悬浮按钮


def test_a_long_shot_cut_short_says_so_and_the_answer_must_too(tmp_path):
    from cyber_worker.automation.agent.guards.finish import add_long_shot_gap, long_shot_short
    chat = Stubborn(pages=False)
    _, said = shoot(runner(tmp_path, chat), chat, tmp_path, long=True, whole=True, end="没有这句")
    assert "没截全" in said and "滚不动" in said
    assert "没有这句" in long_shot_short([said])
    assert "没截全" in add_long_shot_gap("长图截好了", [said])
    assert add_long_shot_gap("长图只截到第 6 部", [said]) == "长图只截到第 6 部"
    whole = "截好了「长图」：截图编号 x。"
    assert add_long_shot_gap("长图截好了", [said, whole]) == "长图截好了"  # 后来重截全了


def test_this_window_is_the_one_being_operated(tmp_path, monkeypatch):
    chat = Chat()
    r = runner(tmp_path, chat)
    front = cv2.imencode(".png", np.zeros((50, 60, 3), np.uint8))[1].tobytes()
    monkeypatch.setattr(desktop_shot, "backend", lambda: NS(front=lambda: (front, "终端", "")))
    ops = []
    r._op = lambda run, kind, *a, **k: ops.append(kind)
    d = NS(args={"area": "window"}, think="")
    run = NS(steps=[1], screen=(0, 0, W, VIEW))
    said = r._capture_desktop(run, d, chat)
    assert f"{W}×{VIEW}" in said and "手机" in said and ops == ["frame", "shutter"]
    assert "终端" in r._capture_desktop(NS(steps=[], screen=None), d, chat)  # 这件事里还没操作过：用户眼前的


def test_marks_only_where_the_user_can_see():
    from cyber_worker.automation.agent.tools.show import visible_part
    view = (100, 100, 200, 200)
    assert visible_part((120, 350, 50, 20), view) is None
    assert visible_part((250, 150, 80, 20), view) == (250, 150, 50, 20)
    assert visible_part((0, 0, 5, 5), None) == (0, 0, 5, 5)


def test_words_lost_when_a_page_is_grouped_as_a_chat_are_found_line_by_line(tmp_path):
    chat = Chat()
    r = runner(tmp_path, chat)
    lines = r.read_placed
    r.read_placed = lambda img: [("我：[图片]", 40, 60)]
    r.ocr_engine = NS(read=lambda img: [NS(text=t, y=y, h=h) for t, y, h in lines(img)])
    img, _ = shoot(r, chat, tmp_path, long=True, start="帮我给孩子起名字", end="易读错")
    assert np.array_equal(img[HEAD:-FOOT], chat.content[500 - 16:1520 + 16])


def test_a_start_further_down_is_found_too(tmp_path):
    chat = Chat(at=0)
    monkey = runner(tmp_path, chat)
    img, _ = shoot(monkey, chat, tmp_path, long=True, start="易读错")
    assert np.array_equal(img[HEAD:-FOOT][:300], chat.content[1500 - 16:][:300]) and chat.at <= 5


def test_a_line_split_into_columns_is_matched_as_one_line():
    from cyber_worker.automation.agent.tools.scroll_shot import find_words, whole_lines
    cells = [NS(text=t, x=x, y=y, h=10) for y, row in ((0, ("50", "-rwxr-xr=x", "166912", "basename")),
                                                       (20, ("150", "-rwxr-xr-x", "166913", "cwebp")))
             for x, t in enumerate(row)]
    rows = [(c.text, c.y, c.h) for c in cells] + whole_lines(cells)
    assert find_words(rows, "50 -rwxr-xr-x 166912 basename") == (0, 10)
    assert find_words(rows, "150 -rwxr-xr-x 166913 cwebp") == (20, 30)


def test_a_box_never_cuts_through_a_line_of_words():
    from cyber_worker.automation.agent.tools.screenshot import keep_words
    word, far = NS(x=40, y=20, w=30, h=10), NS(x=10, y=80, w=20, h=10)
    grown = keep_words((100, 200), (0.1, 0.1, 0.3, 0.5), [word, far])
    assert grown[2] * 200 >= 70 and grown[:2] == (0.1, 0.1) and grown[3] == 0.5


def test_the_frame_shown_is_exactly_what_is_captured(tmp_path):
    chat, ops = Chat(), []
    r = runner(tmp_path, chat)
    r.locate = lambda data, look: (0.1, 0.4, 0.3, 0.6)
    r.ocr_engine = NS(read=lambda img: [NS(text="很长的一行字", x=0.25 * W, y=0.5 * VIEW, w=0.1 * W, h=12)])
    r._op = lambda run, kind, info, at=None: ops.append((kind, info["box"]))
    said = r._screenshot(NS(screen=(0, 0, W, VIEW)), NS(args={"look": "那一块"}, think=""), chat)
    assert "截图编号" in said and [k for k, _ in ops] == ["frame", "shutter"]
    assert ops[0][1] == ops[1][1] and ops[0][1][2] > 0.34


class Web(Chat):
    """网页：顶上一条地址栏，正文不滚，中间一个能滚的小框。"""
    BOX = (60, 100, 240, 340)  # 左、上、右、下
    wheel_at = None
    gif = False

    def __init__(self) -> None:
        super().__init__(0)
        self.turn = 0

    def page_frame(self):
        return (0.0, float(HEAD), float(W), float(VIEW - HEAD))

    def capture(self):
        x0, y0, x1, y1 = self.BOX
        img = np.full((VIEW, W, 3), 245, np.uint8)
        img[:HEAD] = 60
        self.turn += 1
        if self.gif:
            img[y0:y1, x0:x1] = np.random.default_rng(self.turn).integers(0, 255, (y1 - y0, x1 - x0, 3))
        else:
            img[y0:y1, x0:x1] = self.content[self.at:self.at + y1 - y0, x0:x1]
        return img

    def scroll_by(self, way, dist, ref=None):
        _x0, y0, _x1, y1 = self.BOX
        self.at = int(min(1200 - (y1 - y0), max(0, self.at + (dist if way == "down" else -dist))))


def test_a_box_that_scrolls_inside_a_page_is_captured_to_its_end(tmp_path):
    web = Web()
    r = runner(tmp_path, web)
    r.read_placed = lambda img: [("第01条", 110, 16)] if web.at == 0 else []
    img, said = shoot(r, web, tmp_path, long=True, start="第01条")
    assert "没接上" not in said and 1150 <= len(img) <= 1240 and img.shape[1] < W  # 只有小框，从头到尾
    assert web.at <= 5 and web.wheel_at is None  # 小框滚回去了，滚轮位置也还了


def test_a_moving_picture_is_not_taken_for_a_scrolling_box():
    web = Web()
    web.gif = True
    a, b = web.capture(), web.capture()
    assert not LiveRunner._is_inner(web, Web.BOX, a, b)
    web.gif = False
    a = web.capture()
    web.scroll_by("down", 90)
    assert LiveRunner._is_inner(web, Web.BOX, a, web.capture())


def test_a_bare_row_number_never_matches_an_amount():
    from cyber_worker.automation.agent.tools.scroll_shot import find_words
    rows = [("¥20.50", 10, 12), ("120", 30, 12), ("20 商品U", 50, 12), ("第05条：在吗，货到了没有呀", 70, 12)]
    assert find_words(rows, "20")[0] == 50
    assert find_words(rows, "第40条：在吗，货到了没有呀") is None


def test_rows_already_in_view_are_framed_and_captured_alone(tmp_path):
    class Table(Web):
        """整页在滚的网页。"""
        BOX = (0, HEAD, W, VIEW)

        def capture(self):
            img = np.full((VIEW, W, 3), 60, np.uint8)
            img[HEAD:] = self.content[self.at:self.at + VIEW - HEAD]
            return img

    web, ops = Table(), []
    r = runner(tmp_path, web)
    rows = {20: 200, 30: 330}
    r.read_placed = lambda img: [(str(n), HEAD + y - web.at, 14) for n, y in rows.items()]
    r._op = lambda run, kind, info, at=None: ops.append((kind, info["box"]))
    said = r._screenshot(NS(screen=(0, 0, W, VIEW)), NS(args={"long": True, "start": "20", "end": "30"}, think=""), web)
    img = cv2.imread(str(tmp_path / said.split("截图编号 ")[1].split("（")[0]))
    assert 140 <= len(img) <= 180 and web.at == 0
    pic = _capture_pic(tmp_path, said.split("截图编号 ")[1].split("（")[0])
    assert "long" not in pic and pic["about"].startswith("截图 · ")  # 一屏就放得下，没有拼：还是「截图」
    assert [k for k, _ in ops] == ["frame", "shutter"] and ops[0][1] == ops[1][1]
    top, bottom = ops[0][1][1] * VIEW, ops[0][1][3] * VIEW
    assert HEAD + 180 <= top <= HEAD + 200 and HEAD + 344 <= bottom <= HEAD + 365  # 框的就是那几行


def test_the_last_screen_of_a_box_is_kept_when_the_page_starts_to_move(tmp_path):
    class Chained(Web):
        """小框滚到底以后，剩下的滚动传给整页。"""
        page = 0

        def capture(self):
            shot = np.vstack([super().capture(), np.full((VIEW, W, 3), 245, np.uint8)])
            return shot[self.page:self.page + VIEW]

        def scroll_by(self, way, dist, ref=None):
            want = self.at + (dist if way == "down" else -dist)
            super().scroll_by(way, dist)
            self.page = int(min(200, max(0, self.page + want - self.at))) if way == "down" else self.page

        def scroll_fraction(self, way="down", ref=None):
            return self.page / 200

        def scroll_to(self, way, where, ref=None):
            self.page = round(where * 200)
            return True

    web = Chained()
    r = runner(tmp_path, web)
    r.read_placed = lambda img: [("第01条", 110, 16)] if web.at == 0 else []
    img, said = shoot(r, web, tmp_path, long=True, start="第01条")
    assert "没接上" not in said and 1150 <= len(img) <= 1240 and web.page == 0


def test_a_row_range_in_the_words_is_found_by_rows():
    from cyber_worker.automation.agent.tools.screenshot import row_range
    assert row_range("全部订单表格里从序号 20（商品U-1740）到序号 30（商品E-2110）那几行") == ("20", "30")
    assert row_range("聊天里第05条到第12条") == ("第05", "第12")
    assert row_range("右边那张 3 到 5 元的优惠券") is None and row_range("第二条动态里的海边照片") is None


def test_a_start_low_on_the_screen_is_lifted_so_the_rows_fit(tmp_path):
    class Table(Web):
        """整页在滚的网页。"""
        def capture(self):
            img = np.full((VIEW, W, 3), 60, np.uint8)
            img[HEAD:] = self.content[self.at:self.at + VIEW - HEAD]
            return img

        def scroll_by(self, way, dist, ref=None):
            self.at = int(min(len(self.content) - VIEW + HEAD, max(0, self.at + (dist if way == "down" else -dist))))

    web, ops = Table(), []
    r = runner(tmp_path, web)
    rows = {20: 380, 30: 560}
    r.read_placed = lambda img: [(str(n), HEAD + y - web.at, 14) for n, y in rows.items() if 0 <= y - web.at < VIEW - HEAD - 14]
    r._op = lambda run, kind, info, at=None: ops.append((kind, info["box"]))
    said = r._screenshot(NS(screen=(0, 0, W, VIEW)), NS(args={"long": True, "start": "20", "end": "30"}, think=""), web)
    assert "没看到" not in said and [k for k, _ in ops] == ["frame", "shutter"]
    img = cv2.imread(str(tmp_path / said.split("截图编号 ")[1].split("（")[0]))
    assert 190 <= len(img) <= 230 and (ops[0][1][3] - ops[0][1][1]) * VIEW < 240 and web.at <= 5


def test_a_row_number_not_on_the_screen_is_not_found_inside_other_words():
    from cyber_worker.automation.agent.tools.scroll_shot import find_words
    rows = [("商品C-2036", 10, 12), ("28 商品C-2036 9", 10, 12), ("第50条：好的", 40, 12)]
    assert find_words(rows, "20") is None and find_words(rows, "第5") is None
    assert find_words(rows, "28") == (10, 22) and find_words(rows, "第50") == (40, 52)


def test_the_wheel_never_scrolls_past_the_end_of_a_box(tmp_path):
    class Known(Web):
        """页面说得出每条在哪的小框：滚过头就传给整页。"""
        spill, shown = 0.0, ()

        def scroll_by(self, way, dist, ref=None):
            before = self.at
            super().scroll_by(way, dist)
            if way == "down":
                self.spill += max(0, dist - (self.at - before) - 1)

        def show_text(self, words):  # 藏在小框里：由页面自己露出来
            self.shown += (words,)
            self.at = 0
            return True

        def page_items(self):
            return ["最后一条"]

        def bottom_of_moved(self, items):
            return lambda: self.BOX[1] + 1200 - self.at

    web = Known()
    web.at = 700  # 开头那句已经滚过去了
    r = runner(tmp_path, web)
    r.read_placed = lambda img: [("第01条", 110, 16)] if web.at == 0 else []
    img, said = shoot(r, web, tmp_path, long=True, start="第01条")
    assert web.shown == ("第01条",) and web.spill == 0
    assert "没接上" not in said and 1150 <= len(img) <= 1240


def test_the_same_picture_saved_before_becomes_a_long_shot(tmp_path):
    data = png(np.zeros((40, 20, 3), np.uint8))
    rel = captures.save(tmp_path, data, ".png", "capture", where="浏览器")
    assert captures.save(tmp_path, data, ".png", "capture", long=True) == rel
    assert captures.meta(tmp_path, rel)["long"] is True and captures.meta(tmp_path, rel)["where"] == "浏览器"


def _bubbles(gap: int) -> np.ndarray:
    """一条条气泡：高 40，字在正中 16 高；gap 是两条之间空多少。"""
    img = np.full((gap + 5 * (40 + gap), 300, 3), 255, np.uint8)
    for i in range(5):
        y = gap + i * (40 + gap)
        img[y:y + 40, 12:200] = (220, 255, 220)
        img[y + 12:y + 28, 30:120] = 20
    return img


def test_a_bubble_is_kept_whole_with_a_margin_above_and_below():
    # 字在气泡里：先到气泡的边（12），再留 8；旁边的气泡离得更近就停在它前面
    assert block_rows(_bubbles(20), 20 + 60 + 12, 20 + 120 + 28, 1) == (20 + 60 - 8, 20 + 120 + 40 + 8)
    assert block_rows(_bubbles(5), 5 + 45 + 12, 5 + 90 + 28, 1) == (5 + 45 - 5, 5 + 90 + 40 + 5)
    assert block_rows(_bubbles(20), None, None, 1) == (None, None)


def test_a_box_rolls_back_only_after_the_shutter(tmp_path):
    web, order = Web(), []
    r = runner(tmp_path, web)
    r.read_placed = lambda img: [("第01条", 110, 16)] if web.at == 0 else []
    r._op = lambda run, kind, info, at=None: order.append(kind)
    roll = web.scroll_by
    web.scroll_by = lambda way, dist, ref=None: (order.append(way), roll(way, dist))[1]
    said = r._screenshot(NS(screen=(0, 0, W, VIEW)), NS(args={"long": True, "start": "第01条"}, think=""), web)
    assert "截图编号" in said and web.at == 0
    after = order[order.index("frame"):]  # 框住以前会上下探一下，不算
    assert "up" in after and after.index("shutter") < after.index("up")
