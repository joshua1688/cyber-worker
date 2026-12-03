"""Assistant tools that act on what they see: zoom, click / drag by look, grid questions, stroke."""

from __future__ import annotations

import time

import numpy as np
import pytest
from live_fakes import (
    ON_PIECE,
    REAL_GAP,
    D,
    FakeDisplay,
    FakeDriver,
    FakeLibrary,
    FakeTarget,
    _Canvas,
    _release,
    _slider_world,
    _until,
    _video_runner,
    agent_runner,
    names,
    wait_end,
)

from cyber_worker.flow import live as live_module
from cyber_worker.flow.live import (
    LiveRunner,
)


def test_with_effects_on_the_cursor_glides_and_the_press_waits_for_it():
    """开着「显示操作效果」：页面拿到光标游过去的路线，按下去之前等的正好是游过去的时间。"""
    slept = []
    display, driver = FakeDisplay(), FakeDriver()
    driver.rect = {"e1": (2000.0, 100.0, 20.0, 20.0), "e2": (2600.0, 700.0, 20.0, 20.0)}.get
    queue = [D("open", target="计算器"), D("click", target="e1"), D("click", target="e2")]
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=slept.append, agent=lambda: (display, driver),
                   plan=lambda *a, **k: queue.pop(0) if queue else D("finish", result="完"), motion=lambda: True)
    r.start("做点事")
    st = wait_end(r)
    clicks = [s for s in st["steps"] if s["glide"]]
    assert len(clicks) == 2
    for s in clicks:
        x, y, t = s["glide"][-1]
        assert (x, y) == pytest.approx(s["at"], abs=1e-6) and t > 0.3
        assert any(abs(w - t) < 0.01 for w in slept)  # 等到光标游到了才按
    assert clicks[1]["glide"][0][:2] == pytest.approx(clicks[0]["at"], abs=1e-6)  # 接着上一次的位置游


def test_a_scroll_that_moves_nothing_says_the_end_is_reached():
    driver = FakeDriver()
    driver.scroll = lambda *a, **k: driver.calls.append(("scroll",))  # 滚不动
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="记事本", inputs={}), D("scroll", direction="down"),
                                   D("finish", result="好")], driver)
    r.start("看完")
    wait_end(r)
    assert any("到头了" in x for x in asked[-1]["done"])


def test_questions_sent_while_it_is_still_thinking_are_answered_together_next():
    import threading as th
    gate = th.Event()
    answers = iter(["我会算数", "我叫小张"])
    asked = []

    def chat(text, history, persona):
        asked.append(text)
        if len(asked) == 1:
            gate.wait(2)  # 还在想第一句怎么回的时候，第二句到了
        return next(answers)

    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=lambda *a, **k: D("finish", result="不该走到这里"), chat=chat)
    r.say("你会什么")
    time.sleep(0.05)
    assert r.say("你叫什么")[1] == "queued"  # 还不知道要动手：排队，不当插话
    assert r.say("你几岁")[1] == "queued"
    gate.set()
    end = time.time() + 3
    while (len(asked) < 2 or r.state()["status"] in ("running", "waiting")) and time.time() < end:
        time.sleep(0.01)
    assert asked == ["你会什么", "你叫什么\n你几岁"] and r.state()["status"] == "done"
    assert r.state()["prev"]["text"] == "你会什么" and r.state()["prev"]["status"] == "done"  # 页面靠它给上一句收尾


def test_words_sent_while_it_thinks_answer_the_question_it_then_asks():
    """它还在想的时候你又说了一句，接着它问了个问题：排着队的那句就是回答，不让你对着问题等到超时。"""
    import threading as th
    gate = th.Event()
    asked = []

    def chat(text, history, persona):  # 闲聊短路想了一会儿，交回给完整的规划
        gate.wait(2)

    def plan(task, building, variables, done, *a, **k):
        asked.append(tuple(done))
        if len(asked) == 1:
            return D("ask_user", question="用哪个搜索引擎？")
        return D("finish", result="用谷歌搜了")

    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=plan, chat=chat)
    r.say("帮我找个资料")
    time.sleep(0.05)
    assert r.say("谷歌")[1] == "queued"
    gate.set()
    st = wait_end(r)
    assert st["status"] == "done" and st["text"] == "帮我找个资料" and len(asked) == 2  # 同一件事里接着做，没有另开一句
    assert any("用户回答：谷歌" in x for x in asked[1]) and st["talk"][0]["answer"]


def test_a_link_downloaded_before_is_not_downloaded_again(tmp_path):
    import json as _json
    from types import SimpleNamespace

    from cyber_worker.flow.live import LiveRunner, Run

    url = "https://www.bilibili.com/video/BV1x/?vd_source=1"
    (tmp_path / "周末徒步").mkdir()
    (tmp_path / "周末徒步" / "周末徒步.mp4").write_bytes(b"x" * 2048)
    (tmp_path / "周末徒步" / "info.json").write_text(_json.dumps({"url": url, "seconds": 75, "height": 1080}), encoding="utf-8")
    r = LiveRunner(None)
    r.video_dir = tmp_path
    got = r._start_fetch(Run("r1", url), SimpleNamespace(think="", args={"url": "https://bilibili.com/video/BV1x"}))
    assert got.startswith("这个链接之前下过了") and "周末徒步.mp4" in got and "1080p" in got and not r._running_jobs()


def test_a_bare_link_while_busy_just_waits_in_line():
    r, gates, began = _video_runner()
    first = "下载这个视频 https://example.com/a"
    r.say(first)
    _until(lambda: began == [first])
    assert r.say("https://example.com/b")[1] == "queued" and r.queued_as == "https://example.com/b"
    _release(gates, first)
    _until(lambda: began == [first, "https://example.com/b"])  # 轮到它时由模型定怎么做
    _release(gates, began[1])
    _until(lambda: not r.busy())


def test_show_lists_a_fetched_list_with_names_and_links_filled_by_the_program():
    from cyber_worker.engine.ports.web import ListItem, WebList
    from cyber_worker.flow.live import Run

    class Web:
        def list_page(self, url):
            items = tuple(ListItem(f"https://ex.com/v/{i}?spm_id_from=x", f"视频{i}", "") for i in range(1, 6))
            return WebList(url, "分类", (items,), page=1)

    r = LiveRunner(None)
    r.web = Web()
    run = Run("r1", "列出来")
    said = r._web_tool(run, "web_list", {"url": "https://ex.com/cat"}, "")
    assert "links 写 last" in said
    r._show_card(run, {"kind": "list", "links": "last"})
    card = run.cards[-1]
    assert card["heading"] == "分类 · 5 条"
    assert card["rows"][0]["title"] == "视频1" and card["rows"][0]["url"] == "https://ex.com/v/1"  # 去掉统计参数
    r._show_card(run, {"kind": "list", "links": "1", "items": [2, 4], "layout": "table"})
    assert [x["title"] for x in run.cards[-1]["rows"]] == ["视频2", "视频4"]
    assert "失败" in r._show_card(run, {"kind": "list", "links": "9"})
    r._show_card(run, {"kind": "list", "rows": [{"title": "a", "url": "javascript:alert(1)"}, {"title": "b", "url": "https://b.com"}]})
    assert "url" not in run.cards[-1]["rows"][0] and run.cards[-1]["rows"][1]["url"] == "https://b.com"  # 只认网址


def test_a_recording_title_names_the_site_not_the_whole_link():
    from cyber_worker.flow.live import record_title
    got = record_title("打开 https://www.google.com/recaptcha/api2/demo 把这个表单提交一下")
    assert got == "打开 google.com 把这个表单提交一下"
    assert record_title("帮我查下明天的天气", "查明天的天气") == "查明天的天气"              # 总管起的短标题
    assert record_title("把" * 50) == "把" * 50                                         # 存全名，页面自己省略
    assert record_title("打开 http://127.0.0.1:8771/ 看页面") == "打开 127.0.0.1 看页面"            # 本机地址也换成网站名


def test_zoom_with_a_number_still_finds_the_place_on_the_screenshot():
    from types import SimpleNamespace as NS

    import cv2

    from cyber_worker.flow.live import Run
    img = np.zeros((200, 400, 3), np.uint8)
    driver = NS(geometry=lambda: NS(x=100.0, y=50.0, width=200.0, height=100.0, scale=2.0),
                capture=lambda: img, elements=lambda: [("e3", "小图标")])
    r = LiveRunner(None)
    hints, seen = [], []
    r.locate = lambda png, ask: hints.append(ask) or (0.1, 0.1, 0.3, 0.3)
    r.look = lambda png, ask: seen.append((cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR).shape, ask)) or "一个齿轮"
    d = type("D", (), {"args": {"target": "e3", "ask": "这是什么图标"}, "think": ""})()
    said = r._zoom(Run("r1", "看图标"), d, driver)
    assert "放大看「小图标」" in said and "一个齿轮" in said
    assert "这是什么图标" in hints[0] and "小图标" in hints[0]       # 编号只当提示，位置由截图上圈的定
    (_, w, _), ask = seen[0]
    assert ask == "这是什么图标" and w > 64 * 2                      # 截圈出的那块（至少 64 点）再放大


def test_zoom_without_a_number_finds_the_thing_on_the_screenshot_first():
    from types import SimpleNamespace as NS

    import cv2

    from cyber_worker.flow.live import Run
    img = np.zeros((400, 800, 3), np.uint8)
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=400.0, height=200.0, scale=2.0), capture=lambda: img)
    r = LiveRunner(None)
    asked, looked = [], []
    def shape(png):
        return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR).shape

    r.locate = lambda png, ask: asked.append(shape(png)) or (0.4, 0.4, 0.6, 0.6)
    r.look = lambda png, ask: looked.append(shape(png)) or "字母 W"
    d = type("D", (), {"args": {"ask": "中间那张图上印的字母"}, "think": ""})()
    said = r._zoom(Run("r1", "看图"), d, driver)
    assert asked == [(400, 800, 3)] and "字母 W" in said             # 先给整张截图找位置
    assert looked[0][1] > 80 * 2                                     # 再截那一块（加一圈）放大
    r.locate = lambda png, ask: None
    assert "没找到" in r._zoom(Run("r2", "看图"), d, driver)


def test_zoomed_text_goes_to_the_small_reader_first_and_only_unsure_reads_go_to_the_model():
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import own_box, sure_text
    sure = [NS(text="4948", score=0.97, x=10, y=10, w=80, h=30)]
    assert sure_text(lambda img: sure, None) == "4948"
    unsure = [NS(text="49A8", score=0.6, x=10, y=10, w=80, h=30)]               # 歪扭的验证码：没把握，交给模型
    assert sure_text(lambda img: unsure, None) == ""
    geo = NS(x=100.0, y=100.0, width=1000.0, height=800.0)
    small = NS(rect=lambda ref: (600.0, 500.0, 100.0, 40.0))
    assert own_box(small, "e3", geo) == (0.5, 0.5, 0.6, 0.55)                    # 程序知道在哪：不用模型圈
    big = NS(rect=lambda ref: (100.0, 100.0, 1000.0, 700.0))
    assert own_box(big, "e1", geo) is None                                      # 一大块区域：让模型在图上圈


def test_click_look_enlarges_the_area_then_clicks_every_match_at_its_screen_position():
    """按看到的点：先圈出那一块、放大，再一次圈出所有符合的，换回屏幕上的点一个个点下去。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    clicks = []
    driver = NS(geometry=lambda: NS(x=100.0, y=50.0, width=800.0, height=600.0, scale=2.0),
                capture=lambda: np.zeros((1200, 1600, 3), np.uint8), elements=lambda: [("e1", "确认")],
                click_at=lambda x, y: clicks.append((round(x), round(y))), rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.25, 0.25, 0.75, 0.75)                  # 那一块：窗口中间一半
    r.locate_all = lambda png, what, skip=(): [(0.0, 0.0, 0.1, 0.1), (0.9, 0.9, 1.0, 1.0)]
    d = NS(tool="click_look", args={"look": "有汽车的图片", "all": True}, think="")
    said = r._click_look(Run("r1", "选出汽车"), d, driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "点了 2 处" in said
    # 那一块 = 窗口里 (200-12, 150-12) 起、宽 400+24、高 300+24 的点；框中心 5% / 95% 处
    assert clicks == [(100 + 188 + round(0.05 * 424), 50 + 138 + round(0.05 * 324)),
                      (100 + 188 + round(0.95 * 424), 50 + 138 + round(0.95 * 324))]


def test_click_look_never_clicks_a_spot_twice_unless_asked_and_tells_the_model_where_it_clicked():
    """选图验证提示少选一张：再找时圈回已经选上的那张也不点（再点会取消），并把点过的位置告诉模型。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    clicks, told = [], []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0),
                capture=lambda: np.zeros((600, 800, 3), np.uint8), elements=lambda: [("e1", "确认")],
                click_at=lambda x, y: clicks.append((round(x), round(y))), rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.0, 0.0, 1.0, 1.0)
    found = iter([[(0.1, 0.1, 0.2, 0.2), (0.5, 0.5, 0.6, 0.6)], [(0.1, 0.1, 0.2, 0.2), (0.8, 0.8, 0.9, 0.9)],
                  [(0.1, 0.1, 0.2, 0.2)]])
    r.locate_all = lambda png, what, skip=(): (told.append(list(skip)), next(found))[1]
    job = Run("r1", "选出汽车")
    d = NS(tool="click_look", args={"look": "有汽车的图片", "all": True}, think="")
    r._click_look(job, d, driver, (0.0, 0.0, 1920.0, 1080.0))
    said = r._click_look(job, d, driver, (0.0, 0.0, 1920.0, 1080.0))
    assert len(clicks) == 3 and "点了 1 处" in said and "跳过 1 处" in said       # 圈回点过的那张：不点
    assert told[0] == [] and len(told[1]) == 2                                  # 第二次告诉模型点过的两处
    again = NS(tool="click_look", args={"look": "有汽车的图片", "again": True}, think="")
    r._click_look(job, again, driver, (0.0, 0.0, 1920.0, 1080.0))
    assert len(clicks) == 4                                                     # 明说 again：照点（取消选中）


def test_click_look_judges_each_click_by_whether_that_spot_changed_on_screen():
    """以画面为准：点的那一块没变 = 没点上，不记成点过（下次还能点）；变了才记。不看选中长什么样。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    clicks = []
    took = iter([False, True])
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0),
                capture=lambda: np.zeros((600, 800, 3), np.uint8), elements=lambda: [("e1", "确认")],
                click_at=lambda x, y: clicks.append((round(x), round(y))), rect=lambda ref: None,
                next_change=lambda t: True, changed_at=lambda rect: next(took))
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.0, 0.0, 1.0, 1.0)
    r.locate_all = lambda png, what, skip=(): [(0.1, 0.1, 0.2, 0.2), (0.5, 0.5, 0.6, 0.6)]
    job = Run("r1", "选出汽车")
    said = r._click_look(job, NS(tool="click_look", args={"look": "汽车", "all": True}, think=""), driver,
                         (0.0, 0.0, 1920.0, 1080.0))
    assert "1 处点了那一块没有变化" in said and len(job.pressed) == 1      # 没变的那处没记
    assert abs(job.pressed[0][0] - 440) < 1                                # 记的是变了的那处


def test_drag_look_aligns_the_moving_piece_with_the_gap_by_its_outline_and_releases_there():
    """按看到的拖：拖滑块，拼图块跟着动；缺口位置按拼图块的轮廓比对找准（模型框的差几像素），拖过去再松手。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    img = np.full((400, 600, 3), 200, np.uint8)
    for x0 in (40, 400):                                       # 拼图块在 40，缺口（一样的轮廓）在 400
        cv2.rectangle(img, (x0, 100), (x0 + 50, 150), (30, 30, 30), 2)
        cv2.circle(img, (x0 + 50, 125), 8, (30, 30, 30), 2)
    events = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0), capture=lambda: img,
                elements=lambda: [("e1", "验证")], mouse_event=lambda kind, x, y: events.append((kind, round(x), round(y))),
                rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    # 模型框的：滑块、缺口（偏了 6 像素）、拼图块
    r.locate_many = lambda png, names: [(0.05, 0.8, 0.12, 0.88), ((406 - 12) / 600, 88 / 400, (470) / 600, 162 / 400),
                                        ((40 - 12) / 600, 88 / 400, (40 + 70) / 600, 162 / 400)]
    said = r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                              think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "按轮廓对准" in said
    down, up = events[0], events[-1]
    assert down[0] == "down" and up[0] == "up" and abs((up[1] - down[1]) - 360) <= 1   # 拼图块 40 → 缺口 400


def test_drag_look_lets_go_and_says_so_when_the_thing_did_not_follow():
    """按住拖了几下，要动的那块画面没变：没按在能拖的东西上，马上松开，告诉模型换个地方按。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    events = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                capture=lambda: np.zeros((400, 600, 3), np.uint8), elements=lambda: [("e1", "验证")],
                mouse_event=lambda kind, x, y: events.append(kind), rect=lambda ref: None,
                next_change=lambda t: False, changed_at=lambda rect: False)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate_many = lambda png, names: [(0.05, 0.8, 0.12, 0.88), (0.6, 0.2, 0.7, 0.4), (0.05, 0.2, 0.15, 0.4)]
    said = r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                              think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "没跟着动" in said and events[0] == "down" and events[-1] == "up" and events.count("drag") < 10


def test_a_thing_seen_moving_only_sideways_is_aimed_along_its_line_even_if_the_model_boxed_elsewhere():
    """拖时看到它只横着动：只在它那条线上找形状吻合的位置，模型框到别的高度、形状一样的地方也不去（到不了）。"""
    import cv2
    import numpy as np

    from cyber_worker.flow.live import fit_into
    img = np.full((400, 600, 3), 200, np.uint8)
    for x0, y0 in ((40, 100), (400, 100), (250, 260)):          # 拼图块、真缺口（同一行）、假坑（低一截）
        cv2.rectangle(img, (x0, y0), (x0 + 50, y0 + 50), (30, 30, 30), 2)
        cv2.circle(img, (x0 + 50, y0 + 25), 8, (30, 30, 30), 2)
    patch = img[88:162, 28:110].copy()
    x, y = fit_into(img, patch, (28, 88, 110, 162), (238, 248, 320, 322), free=(True, False))  # 模型框的是低一截的
    assert abs(x - 429) <= 2 and abs(y - 125) <= 2                          # 真缺口的中心（不是低一截的假坑）


def test_drag_look_finds_the_real_piece_by_what_moved_when_the_model_picked_a_lookalike():
    """形状一样的假坑被模型认成了拼图块：按住挪一小段，看谁整块跟着挪了同样的距离，那才是拼图块，按它对准真缺口。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    from cyber_worker.flow.live import PROBE, LiveRunner, Run

    def draw(piece_x):
        img = np.full((400, 600, 3), 200, np.uint8)
        cv2.rectangle(img, (250, 260), (300, 310), (30, 30, 30), 2)            # 假坑：形状一样、低一截
        cv2.circle(img, (300, 285), 8, (30, 30, 30), 2)
        cv2.rectangle(img, (400, 100), (450, 150), (30, 30, 30), 2)            # 真缺口：和拼图块同一行
        cv2.circle(img, (450, 125), 8, (30, 30, 30), 2)
        cv2.rectangle(img, (piece_x, 100), (piece_x + 50, 150), (240, 120, 40), -1)   # 拼图块（实心，会动）
        cv2.rectangle(img, (piece_x, 100), (piece_x + 50, 150), (30, 30, 30), 2)
        cv2.circle(img, (piece_x + 50, 125), 8, (30, 30, 30), 2)
        return img
    state = {"x": 40}
    events = []

    def mouse(kind, x, y):
        events.append((kind, round(x), round(y)))
        if kind == "drag":
            state["x"] = 40 + round(x - events[0][1])                        # 拼图块跟着把手横着走
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                capture=lambda: draw(state["x"]), elements=lambda: [("e1", "验证")], mouse_event=mouse,
                rect=lambda ref: None, next_change=lambda t: True, changed_at=lambda rect: True,
                changed_boxes=lambda: [(32.0, 88.0, 50 + 24 + 24.0, 74.0), (30.0, 340.0, 60.0, 40.0)])
    r = LiveRunner(None, sleep=lambda s: None)
    # 模型：把手对、缺口对，拼图块认成了低一截的假坑
    r.locate_many = lambda png, names: [(30 / 600, 340 / 400, 90 / 600, 380 / 400), (390 / 600, 90 / 400, 470 / 600, 160 / 400),
                                        (240 / 600, 250 / 400, 320 / 600, 320 / 400)]
    r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                       think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert events[-1][0] == "up" and abs((events[-1][1] - events[0][1]) - 360) <= 3 and PROBE > 0


def test_drag_look_regrabs_the_handle_itself_when_pressing_moved_nothing():
    """按在了滑轨的字上，什么都没跟着动：程序松开，自己再找能按住的把手，按住接着拖，不交回给模型。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    events = []
    pressed = lambda: sum(e[0] == "down" for e in events)  # noqa: E731
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                capture=lambda: np.full((400, 600, 3), 200, np.uint8), elements=lambda: [("e1", "验证")],
                mouse_event=lambda kind, x, y: events.append((kind, round(x), round(y))), rect=lambda ref: None,
                next_change=lambda t: True, changed_at=lambda rect: True,
                changed_boxes=lambda: [] if pressed() < 2 else None)  # 第一次按住：往哪边挪都没东西动
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate_many = lambda png, names: [(0.4, 0.85, 0.6, 0.95), (0.6, 0.2, 0.7, 0.4), (0.05, 0.2, 0.15, 0.4)]
    asked = []
    r.locate = lambda png, ask: (asked.append(ask), (0.0, 0.85, 0.08, 0.95))[1]          # 把手在滑轨最左边
    said = r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑轨", "to_look": "缺口", "moving": "拼图块"},
                                              think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    downs = [e for e in events if e[0] == "down"]
    assert len(downs) == 2 and downs[1][1] == 24 and "把手" in asked[0] and "没跟着动" not in said


def test_a_piece_that_only_moves_sideways_ignores_a_look_alike_hole_at_another_height():
    """滑块只能横着拖：模型把另一高度、形状一样的假坑当成目标，也只在拼图块这一行里找真缺口。"""
    import cv2
    import numpy as np

    from cyber_worker.flow.live import crop_box, fit_into
    rng = np.random.default_rng(3)
    img = cv2.GaussianBlur(rng.integers(0, 255, (360, 640, 3), dtype=np.uint8), (0, 0), 3)
    shape = np.array([[0, 0], [24, 0], [30, -8], [36, 0], [60, 0], [60, 24], [68, 30], [60, 36], [60, 60], [0, 60]])

    def outline(x, y):
        cv2.polylines(img, [np.add(shape, (x, y))], True, (255, 255, 255), 2, cv2.LINE_AA)
    outline(10, 150)                      # 拼图块（左边）
    outline(420, 150)                     # 真缺口：同一行
    outline(250, 40)                      # 假坑：一样的形状，高度不同
    mover = (6, 138, 82, 214)
    patch = crop_box(img, mover)
    fake = (246, 28, 322, 104)
    aim = fit_into(img, patch, mover, fake, (True, False))
    assert aim is not None and abs(aim[0] - (420 + 34)) <= 6 and abs(aim[1] - 176) <= 6


def test_pressing_moves_only_toward_the_target_never_around():
    """按住以后只朝目标拖出头一小段（就是正式拖动的开头）：不往别的方向试、不上下晃；没东西跟着动就交回 False（松开重找）。"""
    from types import SimpleNamespace as NS

    import numpy as np

    import cyber_worker.flow.agent.tools.look as look_tools
    from cyber_worker.flow.live import PROBE, LiveRunner
    frame = np.zeros((400, 600, 3), np.uint8)
    r = LiveRunner(None, sleep=lambda s: None)
    drags = []
    old = look_tools.human_drag
    look_tools.human_drag = lambda d, sleep, x, y, ddx, ddy, **k: drags.append((round(ddx), round(ddy))) or (x + ddx, y + ddy)
    try:
        still = NS(changed_boxes=lambda: [], capture=lambda: frame, next_change=lambda t: True)
        assert r._probe_mover(still, frame, NS(x=0.0, y=0.0, scale=1.0), 30.0, 380.0, -100.0, -200.0, (0, 360, 60, 400)) is False
        assert len(drags) == 2 and drags[0][0] < 0 and drags[0][1] < 0          # 朝左上（目标那边）推不动，
        assert drags[1][0] > 0 and drags[1][1] > 0                                 # 反过来推一下，也不动才交回 False
        drags.clear()
        r._moved_block = lambda *a: ((PROBE, 0.0), (10, 100, 70, 160))
        moves = NS(changed_boxes=lambda: [(10.0, 100.0, 120.0, 60.0)], capture=lambda: frame, next_change=lambda t: True)
        got = r._probe_mover(moves, frame, NS(x=0.0, y=0.0, scale=1.0), 30.0, 380.0, 360.0, 0.0, (0, 360, 60, 400))
    finally:
        look_tools.human_drag = old
    assert drags == [(round(PROBE), 0)]                                            # 横着朝目标，没有上下晃
    _, _, trans, box, _, free = got
    assert trans == (PROBE, 0.0) and free == (True, False) and box == (10, 100, 70, 160)


def test_click_chars_by_the_small_reader_first_and_hand_over_when_unsure():
    """「依次点击：花 火 天」：认字小模型每个字正好认出一处、有把握就直接按顺序给位置；认不全、认出两处、没把握、
    要点的不是单个字（汽车、房子），都交给大模型看图做题（None）。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import chars_by_ocr
    img = np.zeros((200, 400, 3), np.uint8)
    box = lambda t, x, y, s=0.95: NS(text=t, x=x, y=y, w=20.0 * len(t), h=20.0, score=s)  # noqa: E731
    ocr = lambda im: [box("天", 300, 100), box("花", 40, 20), box("火日", 200, 50)]  # noqa: E731
    got = chars_by_ocr(ocr, img, "请依次点击：花 火 天")
    assert [w for w, _ in got] == ["花", "火", "天"]
    assert got[1][1] == (200 / 400, 50 / 200, 220 / 400, 70 / 200)  # 「火日」框里的第一个字
    assert chars_by_ocr(lambda im: [box("花", 40, 20), box("火", 200, 50)], img, "请依次点击：花 火 天") is None
    assert chars_by_ocr(lambda im: [box("花", 40, 20), box("花", 90, 20), box("火", 200, 50), box("天", 300, 100)],
                         img, "请依次点击：花 火 天") is None
    assert chars_by_ocr(lambda im: [box("花", 40, 20, 0.5), box("火", 200, 50), box("天", 300, 100)],
                         img, "请依次点击：花 火 天") is None
    assert chars_by_ocr(ocr, img, "请依次点击：汽车、房子、苹果") is None


def test_the_moved_piece_is_found_even_on_a_busy_static_background():
    """满屏杂色背景上拼图块挪了 24 像素：不动的背景不能把「整块挪了」压成「没动」。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner
    rng = np.random.default_rng(5)
    noise = rng.integers(0, 255, (225 // 5 + 1, 400 // 5 + 1, 3), dtype=np.uint8).repeat(5, 0).repeat(5, 1)[:225, :400]
    piece = rng.integers(0, 255, (50, 50, 3), dtype=np.uint8)
    was, now = noise.copy(), noise.copy()
    was[80:130, 20:70] = piece
    now[80:130, 44:94] = piece
    got = LiveRunner._moved_block(was, now, NS(x=0.0, y=0.0, scale=1.0), [(0.0, 60.0, 140.0, 90.0)], (0, 200, 40, 225))
    assert got is not None and abs(got[0][0] - 24) <= 1 and abs(got[0][1]) <= 1


@pytest.mark.parametrize(("piece_box", "goal"), [((28 / 600, 88 / 400, 110 / 600, 162 / 400), ON_PIECE), (None, REAL_GAP)])
def test_drag_look_ignores_a_target_on_the_moving_thing_and_a_moving_thing_it_could_not_find(piece_box, goal):
    """模型把要挪的那块自己框成了目标，或者没认出要挪的那块：按住朝目标拖的头一段看谁跟着动，按它找到该去的位置。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner, Run
    driver, events = _slider_world()
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate_many = lambda png, names: [(30 / 600, 340 / 400, 90 / 600, 380 / 400), goal, piece_box]
    said = r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                              think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "没找到" not in said
    assert events[-1][0] == "up" and abs((events[-1][1] - events[0][1]) - 360) <= 3


def test_a_drag_is_kept_going_when_something_moves_even_if_the_model_picked_the_wrong_moving_thing():
    """模型把不动的地方认成了要动的那块：那块没变，但按下那一点以外有东西跟着走了（把手自己），就是拖住了，不半路松手。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    img = np.full((400, 600, 3), 200, np.uint8)
    events = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0), capture=lambda: img,
                elements=lambda: [("e1", "验证")], mouse_event=lambda kind, x, y: events.append((kind, round(x), round(y))),
                rect=lambda ref: None, next_change=lambda t: True, changed_at=lambda rect: False,
                changed_boxes=lambda: [(30.0, 340.0, 140.0, 40.0)])          # 把手从 30 走到了 170：超出了按下那一点
    r = LiveRunner(None, sleep=lambda s: None)
    r._probe_mover = lambda *a: None                                         # 试挪看不出是哪块
    r.locate_many = lambda png, names: [(30 / 600, 340 / 400, 90 / 600, 380 / 400), (390 / 600, 90 / 400, 470 / 600, 160 / 400),
                                        (240 / 600, 250 / 400, 320 / 600, 320 / 400)]   # 「拼图块」框在了不动的地方
    said = r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                              think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "没跟着动" not in said and events[-1][0] == "up"


def test_pressing_measures_how_far_a_thing_moved_even_when_only_its_edge_was_reported_as_changed():
    """挪前挪后里面颜色差不多的东西，变化检测只报出它的一条边：按手挪的距离放宽了再量，量得出整块挪了多少、只横着动。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    import cyber_worker.flow.agent.tools.look as look_tools
    from cyber_worker.flow.live import PROBE, LiveRunner
    rng = np.random.default_rng(0)
    ground = cv2.GaussianBlur(rng.integers(0, 255, (400, 600, 3), dtype=np.uint8), (0, 0), 6)   # 像照片：有起伏、不是满屏噪点

    def draw(x):
        img = ground.copy()
        cv2.rectangle(img, (x, 100), (x + 60, 160), (60, 60, 200), -1)          # 里面一个颜色
        cv2.rectangle(img, (x, 100), (x + 60, 160), (255, 255, 255), 2)
        return img
    before, after = draw(40), draw(40 + round(PROBE))
    driver = NS(changed_boxes=lambda: [(96.0, 100.0, 16.0, 60.0)],          # 只报了右边缘一条
                capture=lambda: after, next_change=lambda t: True)
    old = look_tools.human_drag
    look_tools.human_drag = lambda d, sleep, x, y, ddx, ddy, **k: (x + ddx, y + ddy)
    try:
        got = LiveRunner(None, sleep=lambda s: None)._probe_mover(
            driver, before, NS(x=0.0, y=0.0, scale=1.0), 30.0, 380.0, 300.0, 0.0, (0, 360, 60, 400))
    finally:
        look_tools.human_drag = old
    _, _, (tx, ty), _box, _, free = got
    assert abs(tx - PROBE) <= 1 and abs(ty) <= 1 and free == (True, False)


def test_drag_watches_the_thing_while_dragging_and_corrects_until_it_lines_up():
    """边拖边看：它只跟手动一半、只能横着走，模型框的目标还在别的高度：按住看清它怎么跟手，拖过去，截图补到对准再松手。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    rng = np.random.default_rng(1)
    ground = cv2.GaussianBlur(rng.integers(0, 255, (400, 600, 3), dtype=np.uint8), (0, 0), 6)

    def draw(piece_x):
        img = ground.copy()
        cv2.rectangle(img, (400, 100), (450, 150), (30, 30, 30), 2)               # 缺口
        cv2.circle(img, (450, 125), 8, (30, 30, 30), 2)
        cv2.rectangle(img, (round(piece_x), 100), (round(piece_x) + 50, 150), (240, 120, 40), -1)
        cv2.rectangle(img, (round(piece_x), 100), (round(piece_x) + 50, 150), (30, 30, 30), 2)
        cv2.circle(img, (round(piece_x) + 50, 125), 8, (30, 30, 30), 2)
        return img
    state, events = {"x": 40.0}, []

    def mouse(kind, x, y):
        events.append((kind, x, y))
        if kind == "drag":
            state["x"] = 40 + 0.5 * (x - events[0][1])                             # 手挪 2 点它挪 1 点，只横着
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                capture=lambda: draw(state["x"]), elements=lambda: [("e1", "验证")], mouse_event=mouse,
                rect=lambda ref: None, next_change=lambda t: True, changed_at=lambda rect: True,
                changed_boxes=lambda: [(40.0, 100.0, 70.0, 50.0)])
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate_many = lambda png, names: [(30 / 600, 340 / 400, 90 / 600, 380 / 400), (390 / 600, 60 / 400, 470 / 600, 130 / 400),
                                        (28 / 600, 88 / 400, 110 / 600, 162 / 400)]    # 缺口框得偏上了一截
    r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                       think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert events[-1][0] == "up" and abs(state["x"] - 400) <= 2                     # 拼图块到了缺口


def test_pressing_pushes_back_once_when_the_way_to_the_target_is_blocked():
    """朝目标那边推不动（顶到头了）：先别松手，反过来推一下，动了就照它实际怎么动的来。"""
    from types import SimpleNamespace as NS

    import numpy as np

    import cyber_worker.flow.agent.tools.look as look_tools
    from cyber_worker.flow.live import PROBE, LiveRunner
    frame = np.zeros((400, 600, 3), np.uint8)
    pushes, ups = [], []
    driver = NS(changed_boxes=lambda: [(10.0, 100.0, 120.0, 60.0)] if len(pushes) > 1 else [],   # 第二下（反推）才动
                capture=lambda: frame, next_change=lambda t: True, mouse_event=lambda kind, x, y: ups.append(kind))
    r = LiveRunner(None, sleep=lambda s: None)
    r._moved_block = lambda *a: ((PROBE, 0.0), (10, 100, 70, 160))
    old = look_tools.human_drag
    look_tools.human_drag = lambda d, sleep, x, y, ddx, ddy, **k: pushes.append((round(ddx), round(ddy))) or (x + ddx, y + ddy)
    try:
        got = r._probe_mover(driver, frame, NS(x=0.0, y=0.0, scale=1.0), 30.0, 380.0, -300.0, 0.0, (0, 360, 60, 400))
    finally:
        look_tools.human_drag = old
    assert pushes == [(-round(PROBE), 0), (2 * round(PROBE), 0)] and "up" not in ups   # 往左推不动，往回推，没松手
    (wx, wy), _, (tx, _ty), _box, _, free = got
    assert (round(wx), round(wy)) == (round(PROBE), 0) and tx == PROBE and free == (True, False)


def test_when_only_the_handle_itself_moves_its_own_motion_tells_which_way_it_can_go():
    """被把手带着动的东西没认出来：看把手自己怎么动。手斜着推、它只横着走，就知道只能水平拖。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    import cyber_worker.flow.agent.tools.look as look_tools
    from cyber_worker.flow.live import LiveRunner
    rng = np.random.default_rng(2)
    ground = cv2.GaussianBlur(rng.integers(0, 255, (400, 600, 3), dtype=np.uint8), (0, 0), 6)

    def draw(x):
        img = ground.copy()
        cv2.rectangle(img, (round(x), 340), (round(x) + 60, 380), (220, 110, 30), -1)    # 把手
        cv2.rectangle(img, (round(x) + 20, 355), (round(x) + 40, 365), (255, 255, 255), -1)
        return img
    pos = {"x": 30.0}
    before = draw(30)

    def push(d, sleep, x, y, ddx, ddy, **k):
        pos["x"] += ddx                                                          # 只跟着横着走
        return x + ddx, y + ddy
    driver = NS(changed_boxes=lambda: [(30.0, 340.0, 90.0, 40.0)], capture=lambda: draw(pos["x"]),
                next_change=lambda t: True)
    old = look_tools.human_drag
    look_tools.human_drag = push
    try:
        got = LiveRunner(None, sleep=lambda s: None)._probe_mover(
            driver, before, NS(x=0.0, y=0.0, scale=1.0), 60.0, 360.0, 300.0, -200.0, (30, 340, 90, 380))
    finally:
        look_tools.human_drag = old
    (wx, wy), _, (tx, ty), _box, _, free = got
    assert wy < -5 and abs(ty) <= 1 and abs(tx - wx) <= 1 and free == (True, False)   # 手往上推了，它没往上走


def test_a_piece_back_where_it_started_after_the_drag_bounced():
    """松手停稳后，要挪的那块原来的地方又和拖之前一样：弹回原处了；它留在了新位置、页面换了题都不算。"""
    before = np.zeros((100, 200, 3), np.uint8)
    before[40:60, 10:30] = 255  # 拼图块在左边
    moved = before.copy()
    moved[40:60, 10:30] = 0
    moved[40:60, 150:170] = 255  # 留在了缺口里
    box = (10, 40, 30, 60)
    assert live_module.bounced(before, before.copy(), box)
    assert not live_module.bounced(before, moved, box)
    assert not live_module.bounced(before, None, box)
    goal = (150, 40, 170, 60)
    assert live_module.bounced(before, before.copy(), box, goal)  # 缺口还是老样子：弹回了
    copied = before.copy()
    copied[40:60, 150:170] = 255  # 拖的是拷贝：原处还在，目标那里多了一份
    assert not live_module.bounced(before, copied, box, goal)
    assert live_module.NO_EFFECT.search("拖了 200, 0 点；松手后它又弹回了原处，没成")


def test_drag_look_says_so_when_the_piece_snaps_back_after_letting_go():
    """拖过去松手后：拼图块留在缺口里照常报；又回到原处（页面判没对准）就写弹回原处、这一步算没做成。"""
    from types import SimpleNamespace as NS

    import cv2

    from cyber_worker.flow.live import LiveRunner, Run

    def board(piece_at: int):
        img = np.full((400, 600, 3), 200, np.uint8)
        for x0 in (piece_at, 400):
            cv2.rectangle(img, (x0, 100), (x0 + 50, 150), (30, 30, 30), 2)
            cv2.circle(img, (x0 + 50, 125), 8, (30, 30, 30), 2)
        return img

    def drag(stays: bool, says: str = ""):
        state = {"img": board(40), "say": ""}

        def mouse(kind, x, y):
            if kind == "up" and stays:
                state["img"] = board(400)
            if kind == "up":
                state["say"] = says  # 页面在松手那一下就写出结果

        driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0), capture=lambda: state["img"],
                    elements=lambda: [("e1", "验证"), ("e2", state["say"])], mouse_event=mouse, rect=lambda ref: None)
        r = LiveRunner(None, sleep=lambda s: None)
        r.locate_many = lambda png, names: [(0.05, 0.8, 0.12, 0.88), (394 / 600, 88 / 400, 470 / 600, 162 / 400),
                                            (28 / 600, 88 / 400, 110 / 600, 162 / 400)]
        run = Run("r1", "滑块")
        said = r._drag_look(run, NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                    think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
        return said, run.steps[-1].failed

    said, failed = drag(stays=True)
    assert "弹回" not in said and not failed
    said, failed = drag(stays=False)
    assert "弹回了原处" in said and failed
    said, _ = drag(stays=True, says="验证失败，请重试")  # 松手那一下冒出来的提示算新出现的，第几次尝试照它数
    assert "验证失败，请重试" in said and live_module.NO_EFFECT.search(said)


def test_a_thing_that_only_moves_away_from_the_goal_is_at_its_end():
    """朝目标推不动、反过来才动：它只能往反方向走；目标在走不到的那一边就是认错了。"""
    side = live_module.blocked_side(-100, 0, 24, 0, (True, False))
    assert side == live_module.SIDES["right"]
    assert live_module.blocked_side(100, 0, 24, 0, (True, False)) is None
    assert live_module.behind((28, 88, 110, 162), (0, 88, 20, 162), side)
    assert not live_module.behind((28, 88, 110, 162), (394, 88, 470, 162), side)


def test_a_clicked_tile_counts_as_swapped_by_its_content_when_the_model_is_there():
    """点过的那一块：有以图搜图的模型就比内容（余弦低于 SWAP_SIM 才算换了新图），没有就比像素。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner
    geo = NS(x=0.0, y=0.0, scale=1.0)
    before = np.full((100, 100, 3), 200, np.uint8)
    ticked = before.copy()
    ticked[40:60, 40:60] = 30  # 打了个勾：像素差不小
    r = LiveRunner(None, sleep=lambda s: None)
    r.see = NS(arrays=lambda ims: np.array([[1.0, 0.0], [0.95, (1 - 0.95 ** 2) ** 0.5]]))  # 内容几乎一样
    assert not r._swapped(before, ticked, geo, (50, 50, 30))
    r.see = NS(arrays=lambda ims: np.array([[1.0, 0.0], [0.2, (1 - 0.04) ** 0.5]]))  # 内容换了
    assert r._swapped(before, ticked, geo, (50, 50, 30))
    r.see = NS(arrays=lambda ims: (_ for _ in ()).throw(RuntimeError("坏了")))  # 模型坏了：退回比像素
    assert r._swapped(before, np.zeros_like(before), geo, (50, 50, 30)) is True
    assert r._swapped(before, before.copy(), geo, (50, 50, 30)) is False


def test_a_grid_question_is_judged_cell_by_cell_and_swapped_cells_are_checked_again():
    """一格一格的选图题：按格子判断（模型看标了编号的图，回含有它哪怕一部分的格子），点下去；点过换了新图的
    那格程序自己再看，新图里还有就接着点，没有了就明说这一题选完了、直接提交。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner, Run
    rng = np.random.default_rng(5)
    screen = np.full((600, 800, 3), 255, np.uint8)
    boxes = [(100 + c * 130, 100 + r * 130) for r in range(3) for c in range(3)]
    for x, y in boxes:
        screen[y:y + 124, x:x + 124] = rng.integers(30, 220, (124, 124, 3), dtype=np.uint8)
    state = {"img": screen.copy()}

    def click(x, y):
        clicks.append((round(x), round(y)))
        if len(clicks) == 1:  # 第一下点的那格（第 2 格）换成了新图
            bx, by = boxes[1]
            state["img"] = state["img"].copy()
            state["img"][by:by + 124, bx:bx + 124] = rng.integers(30, 220, (124, 124, 3), dtype=np.uint8)

    clicks, asked = [], []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0),
                capture=lambda: state["img"], elements=lambda: [("e1", "验证")], click_at=click, rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (100 / 800, 100 / 600, 490 / 800, 490 / 600)
    r.locate_all = lambda *a: [(0.0, 0.0, 1.0, 1.0)]  # 按格子判断时不该用到它
    answers = iter([[2, 5], [2]])  # 先选第 2、5 格；第 2 格换的新图里还有
    r.pick_cells = lambda png, what, n, only=(), skip=(): (asked.append((n, list(only))), next(answers))[1]
    r.see = NS(arrays=lambda ims: np.eye(2) if not np.array_equal(ims[0], ims[1]) else np.ones((2, 2)) / 2 ** 0.5)
    said = r._click_look(Run("r1", "选出汽车"), NS(tool="click_look", args={"look": "有汽车的格子", "all": True}, think=""),
                         driver, (0.0, 0.0, 1920.0, 1080.0))
    assert asked == [(9, []), (9, [2])]  # 先看全部 9 格；再只看真换了新图的第 2 格（第 5 格画面没变，不回头看）
    assert clicks[0] == (100 + 130 + 62, 100 + 62) and len(clicks) == 3  # 第 2 格、第 5 格、换了新图的第 2 格
    assert "按格子判断" in said and "这一题选完了" in said and "直接提交" in said, said


def test_a_cell_that_only_animated_when_selected_is_not_taken_for_a_new_picture():
    """点了以后格子在缩小、打勾的动画里，刚点完截的那张看着像换了：停稳以后和点之前一样（同一张图）就不算换新图，
    不再回头看、不再点（再点会取消选中）。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner, Run
    rng = np.random.default_rng(6)
    screen = np.full((600, 800, 3), 255, np.uint8)
    for r in range(3):
        for c in range(3):
            screen[100 + r * 130:224 + r * 130, 100 + c * 130:224 + c * 130] = rng.integers(30, 220, (124, 124, 3), np.uint8)
    moving = screen.copy()
    moving[100:224, 230:354] = 255  # 动画中：那一格一片白
    shots = {"n": 0}

    def capture():
        shots["n"] += 1
        return moving if shots["n"] == 2 else screen  # 点完紧接着那一张在动画里，后面都停稳了

    clicks, asked = [], []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0), capture=capture,
                elements=lambda: [("e1", "验证")], click_at=lambda x, y: clicks.append((x, y)), rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (100 / 800, 100 / 600, 490 / 800, 490 / 600)
    r.locate_all = lambda *a: []  # 按格子判断时不该用到它
    r.pick_cells = lambda png, what, n, only=(), skip=(): (asked.append(list(only)), [2])[1]
    r.see = NS(arrays=lambda ims: np.eye(2) if not np.array_equal(ims[0], ims[1]) else np.ones((2, 2)) / 2 ** 0.5)
    said = r._click_look(Run("r1", "选自行车"), NS(tool="click_look", args={"look": "自行车", "all": True}, think=""),
                         driver, (0.0, 0.0, 1920.0, 1080.0))
    assert len(clicks) == 1 and asked == [[]], (clicks, asked)
    assert "这一题选完了" in said and "又看了" not in said, said


def test_a_selected_cell_is_the_same_picture_shrunk_not_a_new_one():
    """选中的格子：同一张图缩小一圈、加了白边和蓝色的勾，算同一张图；真换了新图才不是。"""
    import cv2
    rng = np.random.default_rng(7)
    before = cv2.GaussianBlur(rng.integers(0, 255, (120, 120, 3), np.uint8), (5, 5), 0)
    selected = np.full_like(before, 255)
    small = cv2.resize(before, (96, 96), interpolation=cv2.INTER_AREA)
    selected[12:108, 12:108] = small
    cv2.circle(selected, (16, 16), 12, (232, 115, 26), -1)
    other = cv2.GaussianBlur(rng.integers(0, 255, (120, 120, 3), np.uint8), (5, 5), 0)
    from cyber_worker.flow.verify import SAME_PICTURE, shrunk_match
    assert shrunk_match(before, selected) >= SAME_PICTURE
    assert shrunk_match(before, before.copy()) >= SAME_PICTURE
    assert shrunk_match(before, other) < SAME_PICTURE


def test_stroke_draws_one_continuous_line_and_says_whether_ink_came_out():
    driver = _Canvas()
    r, _, _, asked = agent_runner([D("create_flow", name="画", inputs={}), D("open", target="y"),
                                   D("stroke", shape="ellipse", box=[200, 200, 800, 800]), D("save_flow"),
                                   D("finish", result="画好了")], driver)
    r.start("画个圆")
    st = wait_end(r)
    assert driver.events[0] == "down" and driver.events[-1] == "up" and driver.events.count("down") == 1
    assert driver.events.count("drag") > 50  # 一笔连贯走完，不是几段直线
    said = next(x for x in asked[3]["done"] if x.startswith("画圆"))
    assert "画上了" in said
    assert "这次有回放不了的动作（当场看画面、描线），不存流程" in names(st)
    step = next(s for s in st["steps"] if s["name"] == "画圆")
    assert step["glide"] and step["drag"]  # 直播窗的光标沿同一条路走


def test_stroke_that_leaves_no_ink_says_so():
    driver = _Canvas(ink=False)
    r, _, _, asked = agent_runner([D("create_flow", name="画", inputs={}), D("open", target="y"),
                                   D("stroke", shape="line", points=[[100, 500], [900, 500]]),
                                   D("fail", reason="画不上")], driver)
    r.start("画条线")
    wait_end(r)
    assert any("没画上" in x for x in asked[3]["done"])


def test_stroke_follow_traces_the_line_on_screen_from_two_points():
    """沿线描：只给起点终点，一路照画面上的线拐过去（V 字的底），不是直线连过去。"""
    import cv2
    driver = _Canvas()
    cv2.polylines(driver.img, [np.array([(10, 10), (50, 90), (90, 10)], np.int32)], False, (120, 120, 120), 3)
    seen = []
    mouse = driver.mouse_event
    driver.mouse_event = lambda kind, x, y, button="left": (seen.append((x - 2000, y - 100)), mouse(kind, x, y, button))
    r, _, _, asked = agent_runner([D("create_flow", name="描", inputs={}), D("open", target="y"),
                                   D("stroke", shape="follow", points=[[100, 100], [900, 100]]),
                                   D("finish", result="描好了")], driver)
    r.start("沿着线描")
    wait_end(r)
    assert max(y for _, y in seen) > 80  # 拐到了 V 字的底
    said = next(x for x in asked[3]["done"] if x.startswith("沿着线描"))
    assert "贴着线" in said and "画上了" in said, said


def test_stroke_follow_finds_start_and_end_by_how_they_look():
    """沿线描写 looks：起点、终点按看到的找（不靠模型报坐标），再沿线拐过去。"""
    import cv2
    driver = _Canvas()
    cv2.polylines(driver.img, [np.array([(10, 10), (50, 90), (90, 10)], np.int32)], False, (120, 120, 120), 3)
    seen = []
    mouse = driver.mouse_event
    driver.mouse_event = lambda kind, x, y, button="left": (seen.append((x - 2000, y - 100)), mouse(kind, x, y, button))
    r, _, _, asked = agent_runner([D("create_flow", name="描", inputs={}), D("open", target="y"),
                                   D("stroke", shape="follow", looks=["绿点", "红点"]),
                                   D("finish", result="描好了")], driver)
    names = []
    r.locate_many = lambda png, ns: (names.extend(ns), [(0.05, 0.05, 0.15, 0.15), (0.85, 0.05, 0.95, 0.15)])[1]
    r.start("沿着线描")
    wait_end(r)
    assert names == ["绿点", "红点"]
    assert abs(seen[0][0] - 10) < 6 and abs(seen[0][1] - 10) < 6  # 从找到的绿点出发
    assert max(y for _, y in seen) > 80
    assert any(x.startswith("沿着线描") and "贴着线" in x for x in asked[3]["done"])


def test_stroke_follow_says_which_end_it_could_not_find():
    driver = _Canvas()
    r, _, _, asked = agent_runner([D("create_flow", name="描", inputs={}), D("open", target="y"),
                                   D("stroke", shape="follow", looks=["绿点", "红点"]),
                                   D("fail", reason="找不到")], driver)
    r.locate_many = lambda png, ns: [(0.05, 0.05, 0.15, 0.15), None]
    r.start("沿着线描")
    wait_end(r)
    assert any("没找到「红点」" in x for x in asked[3]["done"])


def test_zoom_looks_at_the_whole_window_first_and_answers_in_one_ask_when_it_is_clear():
    """先看整张：看得清就一次答完，不再另外找位置、截一块放大。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import Run
    img = np.zeros((400, 800, 3), np.uint8)
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=400.0, height=200.0, scale=2.0), capture=lambda: img)
    r = LiveRunner(None)
    calls = []
    r.look_whole = lambda png, ask: calls.append("whole") or ("选 C：每行从大到小", None)
    r.locate = lambda png, ask: calls.append("locate") or (0.4, 0.4, 0.6, 0.6)
    r.look = lambda png, ask: calls.append("look") or "不该走到这里"
    run = Run("r1", "做题")
    said = r._zoom(run, type("D", (), {"args": {"ask": "这道题选哪个"}, "think": ""})(), driver)
    assert calls == ["whole"] and "选 C" in said and "整张看" in said
    assert run.looked  # 看过的这一块记下了：换题时认得出


def test_zoom_uses_the_box_the_whole_look_gave_when_it_was_too_small_to_read():
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import Run
    img = np.zeros((400, 800, 3), np.uint8)
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=400.0, height=200.0, scale=2.0), capture=lambda: img)
    r = LiveRunner(None)
    calls = []
    r.look_whole = lambda png, ask: calls.append("whole") or ("", (0.4, 0.4, 0.6, 0.6))
    r.locate = lambda png, ask: calls.append("locate") or None
    r.look = lambda png, ask: calls.append("look") or "小字：W"
    said = r._zoom(Run("r1", "看字"), type("D", (), {"args": {"ask": "角上的小字"}, "think": ""})(), driver)
    assert calls == ["whole", "look"] and "小字：W" in said  # 不再另外问一次在哪



def test_click_look_double_clicks_when_asked():
    """要双击的图标没有编号（画在画布上）：按看到的点也能双击，两下一起交给点的那一层。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    clicks = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0),
                capture=lambda: np.zeros((600, 800, 3), np.uint8), elements=lambda: [],
                click_at=lambda x, y, count=1: clicks.append(count), rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.25, 0.25, 0.75, 0.75)
    r.locate_all = lambda png, what, skip=(): [(0.4, 0.4, 0.6, 0.6)]
    run = Run("r1", "双击樱花")
    r._click_look(run, NS(tool="click_look", args={"look": "樱花图标", "count": 2}, think=""), driver,
                  (0.0, 0.0, 1920.0, 1080.0))
    assert clicks == [2]
    assert any(s.name.startswith("双击「樱花图标」") for s in run.steps)
