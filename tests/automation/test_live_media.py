"""Video and web jobs: download, analysis, search in videos, show cards, web lookup and crawling."""

from __future__ import annotations

import json
import os
import sys
import threading
import time

import numpy as np
import pytest
from live_fakes import (
    D,
    FakeDisplay,
    FakeDriver,
    FakeLibrary,
    FakeTarget,
    G,
    _built,
    _release,
    _until,
    _video_runner,
    agent_runner,
    wait_end,
)

from cyber_worker.automation import live as live_module
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.live import (
    LiveRunner,
    unseen_numbers,
)


def test_list_ordinals_are_not_read_numbers():
    answer = "1. glimshe：估值要崩\n14、torginus：门槛低\n第 17 条 ozgrakkurt\n3.14 和 12:30"
    assert unseen_numbers(answer, ["12:30"]) == ["3.14"]


def test_every_step_kind_from_recording_can_be_done_and_saved():
    """录制能录的步骤，助手都要会：滚动、双击、右键、长按、按住键点、悬停、拖动、组合键、等待、认字。"""
    lib, driver = FakeLibrary(), FakeDriver(page=(("e1", "文件"), ("e2", "回收站")))
    answers = [D("create_workflow", name="x", inputs={}), D("open", target="访达"),
               D("scroll", direction="down", amount=3, target="e1"), D("click", target="e1", count=2),
               D("click", target="e1", button="right"), D("click", target="e1", hold=2),
               D("click", target="e1", modifiers=["cmd"]), D("hover", target="e1"), D("drag", target="e1", to="e2"),
               D("press_key", key="cmd+a"), D("wait", seconds=1), D("read"), D("save_workflow"), D("finish", result="好")]
    display = FakeDisplay()
    left = list(answers)
    r = LiveRunner(lambda: (display, FakeTarget()), lib, sleep=lambda s: None, agent=lambda: (display, driver),
                   plan=lambda *a, **k: left.pop(0), read_text=lambda img: "画面上的字")
    original = driver.press_key
    driver.press_key = lambda key: (original(key), driver.page.append(("k", "按了")))
    r.start("做点事")
    st = wait_end(r)
    assert st["status"] == "done", st["error"]
    for call in (("scroll", "down", 3, "e1"), ("click_with", "e1", "left", 2, 0.0, ()), ("click_with", "e1", "right", 1, 0.0, ()),
                 ("click_with", "e1", "left", 1, 2.0, ()), ("click_with", "e1", "left", 1, 0.0, ("cmd",)),
                 ("hover", "e1"), ("drag", "e1", "e2"), ("key", "cmd+a")):
        assert call in driver.calls
    names = [s["name"] for s in st["steps"]]
    for name in ("滚动", "双击「文件」", "右键点「文件」", "长按「文件」", "cmd+点「文件」", "把鼠标停在「文件」",
                 "拖动「文件」到「回收站」", "等一下", "读画面上的字"):
        assert name in names
    assert len(lib.saved[3]) == 10


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 才有虚拟屏")
def test_a_window_the_screenshot_tool_cannot_grab_is_cut_from_the_live_frames():

    import cv2

    from cyber_worker.automation.io.mac_live import MacVirtualDisplay, capture_on

    display = MacVirtualDisplay()
    frame = np.zeros((1080, 1920, 3), np.uint8)
    frame[100:200, 300:500] = 200
    display._frames = type("F", (), {"latest": cv2.imencode(".png", frame)[1].tobytes(), "at": 1e12})()
    display._id = 1
    import cyber_worker.automation.io.mac_live as ml
    real = ml.Quartz.CGDisplayBounds
    ml.Quartz.CGDisplayBounds = lambda _id: type("B", (), {"origin": type("O", (), {"x": 2000.0, "y": 0.0})(),
                                                           "size": type("S", (), {"width": 1920.0, "height": 1080.0})()})()
    try:
        def fails(_geo):  # 系统截屏截不到虚拟屏上的窗口：不该先去试它
            raise AssertionError("先用了系统截屏")
        img = capture_on(display, fails)(WindowGeometry(2300, 100, 200, 100, scale=1.0))
    finally:
        ml.Quartz.CGDisplayBounds = real
    assert img.shape[:2] == (100, 200) and int(img.min()) >= 190  # 裁到的正是那个窗口


def test_a_variable_inside_a_web_address_is_filled_before_opening():
    r, driver, _, _ = agent_runner([D("create_workflow", name="搜索", inputs={"搜索词": "长江多长"}),
                                    D("open", target="https://example.com/s?wd={搜索词}"), D("finish", result="好")])
    r.start("上网搜一下长江多长")
    wait_end(r)
    assert ("open", "https://example.com/s?wd=长江多长") in driver.calls


def test_a_finished_media_child_is_not_failed_by_macos_eperm(tmp_path, monkeypatch):
    """子进程报完结果正在退出时，对它的进程组发信号在 macOS 上会回 EPERM：结果照样交出去，不算失败。"""
    import signal

    from cyber_worker.automation import live as live_mod
    child = tmp_path / "child.py"
    child.write_text("import json, time\nprint('@cw ' + json.dumps({'done': {'ok': 1}}), flush=True)\ntime.sleep(0.5)\n")
    real = os.killpg

    def refuse(pid, sig):
        if sig == signal.SIGTERM:
            raise PermissionError(1, "Operation not permitted")
        return real(pid, sig)

    monkeypatch.setattr(os, "killpg", refuse)
    r = LiveRunner(None)
    job = live_mod.Job("video1", "分析视频", live_mod.Step("分析视频", ""))
    assert r._media_child(job, "video_brief", [str(child)], lambda done: f"做好了 {done['ok']}") == "做好了 1"


def test_a_background_media_job_keeps_no_recording():
    """接手留着的屏时已经开始录了：转成下载 / 视频分析这类后台任务，那段录像丢掉，之后也不再录。"""
    from types import SimpleNamespace

    from cyber_worker.automation.live import LiveRunner, Run

    class Capture:
        discarded = closed = False

        def discard(self):
            self.discarded = True

        def close(self, **kw):
            self.closed = True

    r = LiveRunner(None)
    run, cap = Run("r1", "https://example.com/v"), Capture()
    run.capture = cap
    r._media_job(run, SimpleNamespace(think="", args={}), "video_download", "下载视频", "v",
                 ["-c", "pass"], lambda done: "", "")
    assert cap.discarded and cap.closed and run.capture is None
    r._record_task(run, object())
    assert run.capture is None
    r._stop_jobs()


def test_a_background_media_step_shows_as_running_before_the_first_progress_number():
    """后台任务一开始就转圈（不先画成打勾的一步再变圆环）；有百分比之前小字写它在做什么。"""
    from types import SimpleNamespace

    from cyber_worker.automation.live import LiveRunner, Run

    r = LiveRunner(None)
    run = Run("r1", "https://example.com/v")
    child = ("import time; print('@cw {\"step\": \"正在找视频\"}', flush=True); time.sleep(0.3);"
             "print('@cw {\"progress\": {\"got\": 1048576, \"total\": 4194304, \"eta\": 3}}', flush=True);"
             "print('@cw {\"step\": \"下载视频 25%\"}', flush=True); time.sleep(5)")
    r._media_job(run, SimpleNamespace(think="", args={}), "video_download", "下载视频", "v", ["-c", child],
                 lambda done: "", "")
    step = run.steps[-1]
    assert step.progress["pct"] is None  # 刚开始：已经算在跑
    _until(lambda: step.progress.get("text") == "正在找视频")
    _until(lambda: step.progress.get("pct") == 25)
    time.sleep(0.1)
    assert step.progress["pct"] == 25 and "MB" in step.progress["text"]  # 有了真进度，步骤文字不再盖掉它
    r._stop_jobs()


def test_video_jobs_wait_in_line_and_run_one_after_another():
    r, gates, began = _video_runner()
    first, second = "下载这个视频 https://example.com/a", "分析一下 https://example.com/b"
    r.say(first)
    _until(lambda: began == [first])
    assert r.say(second) == ("", "queued") and r.queued_as == second and r.queued_place == 2
    assert r.say("下下来 https://example.com/c")[1] == "queued" and r.queued_place == 3
    assert r.busy()
    _release(gates, first)
    _until(lambda: began == [first, second])                     # 做完一个才开始下一个
    assert [w.kind for w in r._busy()] == ["video"]
    _release(gates, second)
    _until(lambda: len(began) == 3)
    _release(gates, began[2])
    _until(lambda: not r.busy())


def test_stopping_everything_drops_the_video_line():
    r, gates, began = _video_runner()
    first = "下载这个视频 https://example.com/a"
    r.say(first)
    _until(lambda: began == [first])
    r.say("下载 https://example.com/b")
    r.cancel()
    _release(gates, first)
    _until(lambda: not r.busy())
    assert began == [first]


def test_show_cards_carry_the_chosen_view_with_the_shots_pictures(tmp_path):
    from cyber_worker.automation.live import Run
    folder = tmp_path / "徒步记录"
    (folder / "shots").mkdir(parents=True)
    shots = []
    for n in range(1, 6):
        (folder / "shots" / f"shot{n:02d}.jpg").write_bytes(b"jpg")
        shots.append({"index": n, "start": n * 10.0, "end": n * 10.0 + 9, "image": str(folder / "shots" / f"shot{n:02d}.jpg")})
    (folder / "brief.json").write_text(json.dumps({"video": str(folder / "徒步记录.mp4"), "seconds": 60, "shots": shots}),
                                       encoding="utf-8")
    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), FakeLibrary(), sleep=lambda s: None)
    r.video_dir = tmp_path
    run = Run("r1", "都找出来")
    run.auto_show = {"kind": "show", "view": "grid"}
    said = r._show_card(run, {"kind": "grid", "groups": [{"title": "0:10–0:30", "shots": [1, 2, 99]}]})
    card = run.cards[-1]
    assert "已经给用户看了" in said and run.auto_show is None                       # 模型自己给了：不再自动补
    assert card["view"] == "grid" and [h["n"] for h in card["groups"][0]["items"]] == [1, 2]   # 不存在的镜头号不画
    assert card["groups"][0]["items"][0]["image"] == "徒步记录/shots/shot01.jpg"
    r._show_card(run, {"kind": "table", "columns": ["时间", "在做什么"], "cells": [["0:10", "上山"]]})
    assert run.cards[-1]["cells"] == [["0:10", "上山"]]
    assert "失败" in r._show_card(run, {"kind": "image", "shots": [42]})
    r._show_card(run, {"kind": "list", "title": "所有视频", "rows": [{"text": "徒步记录", "small": "爬山"}]})
    assert "title" not in run.cards[-1] and run.cards[-1]["rows"][0]["text"] == "徒步记录"   # 纯文字列表不挂某个视频的名字
    (folder / "徒步记录.mp4").write_bytes(b"mp4")
    (folder / "info.json").write_text("{}", encoding="utf-8")
    rows = [{"text": "徒步记录", "video": "徒步记录"}, {"text": "没这个", "video": "海边"}]
    r._show_card(run, {"kind": "list", "title": "所有视频", "rows": rows})
    rows = run.cards[-1]["rows"]
    assert rows[0]["cover"] == "徒步记录/徒步记录.mp4" and "cover" not in rows[1]   # 每行带上那个视频的封面
    (folder / "summary.json").write_text(json.dumps({"overall": "爬到山顶看日出。下山吃饭。"}), encoding="utf-8")
    r._show_card(run, {"kind": "list", "title": "下载的视频", "videos": ["all"]})   # 名字、简介程序填；没要封面就不带
    want = {"time": "", "text": "徒步记录", "small": "爬到山顶看日出。"}
    assert run.cards[-1]["rows"] == [want]
    r._show_card(run, {"kind": "list", "videos": ["徒步"], "covers": True})
    assert run.cards[-1]["heading"] == "下载的视频 · 1 个"   # 没起标题也有个头
    assert "layout" not in run.cards[-1]                         # 没说样子：页面按条数定
    r._show_card(run, {"kind": "list", "videos": ["all"], "covers": True, "layout": "rows"})
    assert run.cards[-1]["layout"] == "rows"                     # 模型挑的排法照着画
    assert run.cards[-1]["rows"] == [want | {"cover": "徒步记录/徒步记录.mp4"}]
    assert "失败" in r._show_card(run, {"kind": "list", "videos": ["海边"]})
    (folder / "info.json").write_text(json.dumps({"seconds": 75}), encoding="utf-8")
    r._show_card(run, {"kind": "list", "videos": ["all"], "fields": ["name", "length"]})
    assert run.cards[-1]["rows"] == [{"time": "", "text": "徒步记录", "small": "", "length": "1:15"}]   # 只要名字和时长
    r._show_card(run, {"kind": "list", "videos": ["last"], "covers": True})
    assert [x["cover"] for x in run.cards[-1]["rows"]] == ["徒步记录/徒步记录.mp4"]   # 刚才那张上的那几个
    from cyber_worker.automation.live import shown_cards
    assert "列表「所有视频」，带图，2 项：徒步记录、没这个" in shown_cards(run.cards)   # 记进对话历史，接着问才知道是哪张


def test_show_puts_shots_of_several_videos_in_one_card_with_an_empty_slot(tmp_path):
    from cyber_worker.automation.live import Run
    for name in ("第1集", "第2集"):
        folder = tmp_path / name
        (folder / "shots").mkdir(parents=True)
        (folder / "shots" / "shot01.jpg").write_bytes(b"jpg")
        shots = [{"index": 1, "start": 3.0, "end": 9.0, "image": str(folder / "shots" / "shot01.jpg")}]
        (folder / "brief.json").write_text(json.dumps({"video": str(folder / f"{name}.mp4"), "seconds": 60, "shots": shots}),
                                           encoding="utf-8")
    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), FakeLibrary(), sleep=lambda s: None)
    r.video_dir = tmp_path
    run = Run("r1", "几集放一起")
    groups = [{"title": "第1集", "video": "第1集", "shots": [1]}, {"title": "第3集", "shots": []},
              {"title": "第2集", "video": "第2集", "shots": [1]}]
    assert "已经给用户看了" in r._show_card(run, {"kind": "grid", "groups": groups})
    card = run.cards[-1]
    assert [g["title"] for g in card["groups"]] == ["第1集", "第3集", "第2集"]
    assert card["groups"][1]["items"] == []                                     # 没有的那段留着，页面放空图
    assert [g["items"][0]["image"] for g in (card["groups"][0], card["groups"][2])] == ["第1集/shots/shot01.jpg",
                                                                                        "第2集/shots/shot01.jpg"]
    assert [x["title"] for x in card["sets"]] == ["第1集", "第2集"] and card["groups"][2]["items"][0]["set"] == 1
    assert "第9集" in r._show_card(run, {"kind": "grid", "groups": [{"video": "第9集", "shots": [1]}]})   # 对不上的视频说出来
    r._show_card(run, {"kind": "list", "rows": [{"shot": 1, "video": "第1集", "title": "第1集"}, {"title": "第3集"}]})
    assert "image" in run.cards[-1]["rows"][0] and "image" not in run.cards[-1]["rows"][1] and "sets" not in run.cards[-1]


def test_full_search_results_are_saved_and_read_back_after_a_restart(tmp_path):
    from cyber_worker.automation.live import LiveRunner
    from cyber_worker.engine.video_find import Hit
    brief = {"shots": [{"index": 1, "image": str(tmp_path / "shots/shot01.jpg")}, {"index": 2, "image": "b.jpg"},
                       {"index": 1, "repeat": True}]}
    first = LiveRunner(None)
    found = first._found_in(tmp_path, brief)
    found["green hair"] = [Hit(2, 5.0, 8.0, "走过来", "你好", "b.jpg", 0.9)]
    first._keep_found(tmp_path, found)
    again = LiveRunner(None)._found_in(tmp_path, brief)  # 重启后：从视频文件夹读回来，图片按镜头号补上
    assert again == {"green hair": [Hit(2, 5.0, 8.0, "走过来", "你好", "b.jpg", 0.9)]}
    brief["shots"] = [{"index": 1, "image": "a.jpg"}]  # 重新分析过、镜头对不上：不用旧结果
    assert LiveRunner(None)._found_in(tmp_path, brief) == {}


def test_show_with_an_answer_ends_the_task_without_another_ask(tmp_path):
    folder = tmp_path / "徒步记录"
    (folder / "shots").mkdir(parents=True)
    (folder / "shots" / "shot01.jpg").write_bytes(b"jpg")
    shots = [{"index": 1, "start": 10.0, "end": 19.0, "image": str(folder / "shots" / "shot01.jpg")}]
    (folder / "brief.json").write_text(json.dumps({"video": str(folder / "徒步记录.mp4"), "seconds": 60, "shots": shots}),
                                       encoding="utf-8")
    r, _, _, asked = agent_runner([D("show", kind="image", shots=[1], answer="他第一次出现时在山脚下"),
                                   D("finish", result="不该再问到这一步")])
    r.video_dir = tmp_path
    r.start("看一下他第一次出现的镜头")
    wait_end(r)
    assert len(asked) == 1 and "他第一次出现时在山脚下" in r.state()["note"]
    assert r.state()["cards"][-1]["view"] == "image"


def test_an_old_analysis_without_a_summary_only_gets_the_summary_written(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.automation.live import Run
    from cyber_worker.automation.media import library
    folder = tmp_path / "徒步记录"
    (folder / "shots").mkdir(parents=True)
    video = folder / "徒步记录.mp4"
    video.write_bytes(b"mp4")
    shots = [{"index": 1, "start": 0.0, "end": 9.0, "image": str(folder / "shots" / "shot01.jpg"), "said": "出发了"}]
    library.save_json(folder, library.BRIEF, {"video": str(video), "seconds": 9, "shots": shots, "grids": [], "speech": True})
    r = LiveRunner(None)
    r.video_dir = tmp_path
    asked = []
    r.summarize = lambda stem, rows, seconds, grids: asked.append(stem) or {"overall": "早上出发去爬山", "parts": []}
    run = Run("r1", "徒步记录讲了啥")
    said = r._start_video(run, SimpleNamespace(think="", args={"path": str(video)}))
    assert asked == ["徒步记录"] and "早上出发去爬山" in said and not r._running_jobs()  # 没开后台分析，直接写总结
    assert library.load_json(folder, library.SUMMARY)["overall"] == "早上出发去爬山"
    assert r._brief_without_summary(folder, video) is None
    # 分析过、总结也在：再要视频分析直接出现成的卡片，不开后台重切；明说重新分析（again）才重切
    run2 = Run("r2", "把徒步记录的分镜和文字稿给我看看")
    said = r._start_video(run2, SimpleNamespace(think="", args={"path": str(video)}))
    assert "之前分析过" in said and not r._running_jobs()
    assert run2.cards[-1]["kind"] == "video" and run2.cards[-1]["summary"]["overall"] == "早上出发去爬山"
    assert asked == ["徒步记录"]  # 没再请模型写总结


def test_a_question_without_a_video_name_means_the_video_we_were_just_on(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.automation.live import Run
    from cyber_worker.automation.media import library
    talk, newest = tmp_path / "土豆姐的演讲", tmp_path / "海边日落"
    for i, folder in enumerate((talk, newest)):
        folder.mkdir()
        library.save_json(folder, library.BRIEF, {"video": str(folder / "v.mp4"), "seconds": 9,
                                                  "shots": [{"index": 1, "start": 0.0, "end": 9.0, "image": ""}]})
        os.utime(folder / library.BRIEF, (1000 + i, 1000 + i))
    r = LiveRunner(None)
    r.video_dir = tmp_path
    assert r._brief_folder("") == newest  # 对话里还没聊过视频：最近分析的那个
    r.find_moment = lambda *a, **k: SimpleNamespace(hits=[], total=0, answer="", notes=[], spans=lambda: [])
    r._start_find(Run("r1", "她讲了几次 Grok"), SimpleNamespace(think="", args={"video": "土豆姐", "what": "Grok"}))
    r._stop_jobs()
    assert r._brief_folder("") == talk    # 刚在这个视频里找过：下一句没说哪个，就是它


def test_web_lookup_runs_in_the_background_and_hands_back_data():
    from cyber_worker.automation.live import Run
    from cyber_worker.engine.ports.web import SearchResult, WebPage, WebUnavailable

    class Web:
        def search(self, query, count=8, allowed=(), blocked=()):
            return [SearchResult("Lauren Tan: Bio", "https://ai.engineer/speakers/lauren-tan", "known as poteto")]

        def fetch(self, url, max_chars=6000):
            if "blocked" in url:
                raise WebUnavailable("这个网站要先过人机验证，读不了，换一个来源")
            return WebPage(url, "Lauren Tan: Bio", "Lauren Tan, known as poteto, ...")

    r = LiveRunner(None)
    run = Run("r1", "土豆姐为什么叫土豆姐")
    assert "这里还不能上网查" in r._web_tool(run, "web_search", {"query": "土豆姐"}, "")  # 没接上：照实说
    r.web = Web()
    said = r._web_tool(run, "web_search", {"query": "土豆姐 Lauren Tan"}, "上网查一下")
    assert said.startswith("搜索「土豆姐 Lauren Tan」") and "poteto" in said and "读到的内容" in said  # 包成资料
    page = r._web_tool(run, "web_fetch", {"url": "https://ai.engineer/speakers/lauren-tan"}, "")
    assert page.startswith("看网页 https://ai.engineer") and "poteto" in page
    assert "人机验证" in r._web_tool(run, "web_fetch", {"url": "https://blocked.example.com"}, "")
    assert [s.name for s in run.steps] == ["搜索：土豆姐", "搜索：土豆姐 Lauren Tan", "看网页：Lauren Tan: Bio",
                                           "看网页：blocked.example.com"]


def test_several_phrasings_are_searched_together_and_a_long_page_comes_back_as_relevant_parts():
    from cyber_worker.automation.live import Run
    from cyber_worker.engine.ports.web import SearchResult, WebPage

    class Web:
        def search(self, q, count=8, allowed=(), blocked=()):
            return [SearchResult(f"{q} 结果", f"https://ex.com/{len(q)}", ""), SearchResult("共同", "https://both.com", "")]

        def fetch(self, url, max_chars=6000):
            body = "\n".join(["菜单 首页 关于"] * 400 + ["香山公园冬季 6:30 开园，17:00 停止入园。"] + ["页脚 版权"] * 400)
            return WebPage(url, "香山", body[:max_chars])

    r = LiveRunner(None)
    r.web = Web()
    run = Run("r1", "香山几点开门")
    said = r._web_tool(run, "web_search", {"query": "香山 开放时间", "queries": ["香山 开放时间", "Xiangshan park hours"]}, "")
    assert said.startswith("搜索「香山 开放时间」「Xiangshan park hours」") and said.index("both.com") < said.index("ex.com")
    assert run.steps[-1].name == "搜索：香山 开放时间 / Xiangshan park hours"
    page = r._web_tool(run, "web_fetch", {"url": "https://both.com", "focus": "冬季开园时间"}, "")
    assert "和「冬季开园时间」相关的" in page and "6:30 开园" in page and page.count("菜单") < 50
    assert "菜单" in run.sources.get(1).text  # 核对出处用的是全文（both.com 搜索时编的是 1 号）


def test_a_shop_page_gives_the_most_relevant_items_their_own_links():
    from cyber_worker.automation.agent.tools.web import PRICED_SHOW, priced_rows
    from cyber_worker.engine.ports.web import ListItem
    items = [ListItem(f"https://s.cn/{i}.html", f"黑色皮鞋{i}", "¥ 99") for i in range(20)]
    items.append(ListItem("https://s.cn/coat.html?utm_source=a", "米色长款风衣", "¥ 429"))
    rows = priced_rows(items, "米色风衣的价格").strip().split("\n")
    assert rows[0] == "- 米色长款风衣 ¥ 429 https://s.cn/coat.html" and len(rows) == PRICED_SHOW
    assert priced_rows((), "风衣") == ""


def test_web_list_follows_next_pages_and_hands_back_the_main_group():
    from cyber_worker.automation.live import Run
    from cyber_worker.engine.ports.web import ListItem, WebList, WebUnavailable

    def page(n):
        items = tuple(ListItem(f"https://ex.com/v/{n}{i}?spm_id_from=x", f"视频{n}{i}", f"视频{n}{i} 3 天前") for i in range(3))
        menu = tuple(ListItem(f"https://ex.com/cat/{c}", c, c) for c in ("新番", "高清", "华语"))
        return WebList(f"https://ex.com/page/{n}", "分类", (items, menu), next=f"https://ex.com/page/{n + 1}", page=n, last=313)

    class Web:
        def list_page(self, url):
            n = int(url.rsplit("/", 1)[1])
            if n == 3:
                raise WebUnavailable("这个网站要先过人机验证，抓不了")
            return page(n)

    r = LiveRunner(None)
    run = Run("r1", "抓一下")
    r.web = Web()
    said = r._web_tool(run, "web_list", {"url": "https://ex.com/page/1", "pages": 5}, "")
    assert said.startswith("抓列表 https://ex.com/page/1「分类」第 1–2 页，一共 313 页")
    assert "第 1 组（6 条" in said and "视频21 — https://ex.com/v/21" in said and "spm_id_from" not in said  # 两页接着收
    assert "第 2 组（3 条" in said and "翻到第 3 页时停了：这个网站要先过人机验证" in said
    assert run.steps[-1].name == "抓列表：分类" and run.steps[-1].progress is None
    one = r._web_tool(run, "web_list", {"url": "https://ex.com/page/1"}, "")
    assert "下一页：https://ex.com/page/2" in one and "ask_user" in one
    two = r._web_tool(run, "web_list", {"url": "https://ex.com/page/2"}, "")  # 分两次抓的合成一份
    assert "和前面 3 条合成了一份，一共 6 条" in two
    assert [x["title"] for x in r._link_rows("last")[1]] == ["视频10", "视频11", "视频12", "视频20", "视频21", "视频22"]


def test_cards_shown_and_lists_are_on_hand_for_both_chat_and_work():
    from cyber_worker.automation.live import card_line

    assert card_line({"kind": "show", "heading": "分类 · 2 条", "rows": [{"title": "甲片"}, {"title": "乙片"}]}) \
        == "- 卡片「分类 · 2 条」：1. 甲片；2. 乙片"
    assert card_line({"kind": "nothing"}) == ""
    r = LiveRunner(None)
    r._keep({"kind": "run", "run": {"cards": [{"kind": "show", "heading": "清单", "rows": [{"title": "甲片"}]}]}})
    r._remember_list("分类", "https://ex.com/c", [type("I", (), {"title": "甲片", "url": "https://ex.com/1"})()])
    hand = r.on_hand(links=False)
    assert "  1. 甲片" in hand and not any("https://ex.com/1" in x for x in hand)  # 聊天只要名称
    assert "- 卡片「清单」：1. 甲片" in hand
    assert any("https://ex.com/1" in x for x in r.on_hand())


def test_sizes_switch_to_gb_only_from_one_gb():
    from cyber_worker.automation.live import job_progress
    from cyber_worker.automation.media.library import size_text

    assert (size_text(900 << 20), size_text(1584 << 20), size_text(300 << 10)) == ("900 MB", "1.5 GB", "300 KB")
    assert job_progress({"got": 123 << 20, "total": 1786 << 20})["text"] == "123 MB / 1.7 GB"  # 每个数各自换单位


def test_a_resent_address_is_fetched_again_before_showing_its_old_list():
    from cyber_worker.engine import planner
    from cyber_worker.engine.planner import Rejected, Situation
    lists = ("清单 1「分类」（https://ex.com/cat，36 条，20:42 抓的）：", "  1. 甲片 — https://ex.com/1")
    show = {"think": "列出来", "tool": "show", "args": {"kind": "list", "links": "last"}}
    again = Situation(task="把这个分类列出来 https://ex.com/cat", lists=lists)
    with pytest.raises(Rejected, match="重新抓"):
        planner.check(show, again)
    planner.check(show, Situation(task="下第 1 个", lists=lists))  # 接着刚才清单的追问：直接用
    done = Situation(task="把这个分类列出来 https://ex.com/cat", lists=lists, done=(f"{planner.LISTED}https://ex.com/cat ……",))
    planner.check(show, done)  # 这次已经重新抓过


def test_many_pages_crawl_in_the_background_into_a_table_and_the_list_is_kept(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from cyber_worker.automation import live as live_mod
    from cyber_worker.automation.live import Run
    from cyber_worker.engine.ports.web import ListItem, WebList

    class Web:
        def list_page(self, url):
            n = int(url.rsplit("/", 1)[1])
            items = tuple(ListItem(f"https://ex.com/v/{n}-{i}", f"视频{n}-{i}", "") for i in range(self.each))
            return WebList(url, "分类 – 某站", (items,), next=f"https://ex.com/page/{n + 1}" if n < 12 else "", page=n, last=12,
                           counts=("共 12 页",))

    r = LiveRunner(None)
    monkeypatch.setattr(sys.modules[live_mod.WebTools.__module__], "CRAWL_GAP", 0)
    Web.each = 6
    r.web, r.inbox = Web(), SimpleNamespace(downloads=tmp_path)
    run = Run("r1", "都抓下来")
    said = r._web_tool(run, "web_list", {"url": "https://ex.com/page/1", "pages": 2000}, "")
    assert said.startswith("已在后台开始：任务 list")
    job = next(iter(r._jobs.values()))
    job.thread.join(10)
    assert job.status == "done" and "抓了 12 页，一共 72 条" in job.result and "（没有下一页了）" in job.result
    assert "「共 12 页」" in job.result
    table = next(tmp_path.glob("*.csv"))
    rows = table.read_text(encoding="utf-8-sig").splitlines()
    assert rows[0].startswith("序号,标题,链接") and len(rows) == 73
    assert run.files["items"][0]["ext"] == "CSV" and r.list_file(run.files["items"][0]["id"])["path"] == str(table)
    lines = r.list_lines()
    assert "72 条" in lines[0] and "视频1-0 — https://ex.com/v/1-0" in lines[1]
    Web.each = 2  # 抓下来不多（24 条）：不存表格，直接交回
    small = LiveRunner(None)
    small.web, small.inbox = Web(), SimpleNamespace(downloads=tmp_path / "s")
    run2 = Run("r2", "都抓下来")
    small._web_tool(run2, "web_list", {"url": "https://ex.com/page/1", "pages": 2000}, "")
    job2 = next(iter(small._jobs.values()))
    job2.thread.join(10)
    assert "一共 24 条" in job2.result and "没存表格" in job2.result and not (tmp_path / "s").exists()


def test_an_answer_given_as_a_number_shows_the_picked_option():
    opts = [{"title": "我屁股太扁了", "detail": ""}, {"title": "如何用强化学习训练AI", "detail": ""}]
    r, _, _, _ = agent_runner([D("ask_user", question="你指的是哪个？", options=opts), D("finish", result="好")])
    r.start("海贼王那个视频里巴基第几分钟出场")
    assert wait_end(r)["status"] == "waiting"
    assert r.say("2")[1] is True and r.answered_as == "如何用强化学习训练AI"  # 聊天里写选的那一项，不是「2」
    talk = r.state()["talk"][0]
    assert (talk["you"], talk["shown"]) == ("2", "如何用强化学习训练AI")
    assert r.say("随便说一句")[1] is not None and r.answered_as == "随便说一句"  # 不是回答选项：照原话


def test_old_analyses_get_their_summaries_filled_in_while_idle(tmp_path):

    from cyber_worker.automation.media import library
    for name in ("海贼王第一集", "海边日落"):
        folder = tmp_path / name
        folder.mkdir()
        library.save_json(folder, library.BRIEF, {"video": str(folder / "v.mp4"), "seconds": 9,
                                                  "shots": [{"index": 1, "text": "出发"}]})
    library.save_json(tmp_path / "海边日落", library.SUMMARY, {"overall": "已经有了", "parts": []})
    r = LiveRunner(None)
    r.video_dir = tmp_path
    asked = []
    r.summarize = lambda stem, rows, seconds, grids: asked.append(stem) or {"overall": "草帽海贼团启航", "parts": []}
    assert r.backfill_summaries(threading.Event(), quiet=0, tick=0) == 1 and asked == ["v"]
    assert library.load_json(tmp_path / "海贼王第一集", library.SUMMARY)["overall"] == "草帽海贼团启航"
    assert r._brief_folder("草帽") == tmp_path / "海贼王第一集"  # 名字对不上：按内容找到唯一一个


def test_a_stretch_of_shots_carries_all_its_words():
    from cyber_worker.automation.live import span_said
    from cyber_worker.engine.video_find import Hit
    brief = {"shots": [{"index": i, "text": t} for i, t in enumerate(
        ["朋友提了三个要求，", "第一编译要快，第二要能断网跑大模型，", "第三还得能打游戏。", "所以我挑了这台。"], 1)]}
    hits = [Hit(i, 0.0, 1.0, "", brief["shots"][i - 1]["text"], "", 1.0) for i in (1, 2, 3)]
    got = span_said(hits, brief, 1)  # 要点在第二、三个镜头里：整段都给，再带上后面接着说的
    assert "第二要能断网跑大模型" in got and "第三还得能打游戏" in got and "后面接着说：所以我挑了这台" in got


def test_searching_the_current_video_for_something_it_never_mentions_says_so(tmp_path):
    from cyber_worker.automation.media import library
    music, talk = tmp_path / "音乐制作行业", tmp_path / "Lauren Tan 演讲"
    for folder, said in ((music, "AI 做的歌越来越多"), (talk, "大家叫我土豆姐")):
        folder.mkdir()
        library.save_json(folder, library.BRIEF, {"shots": [{"index": 1, "text": said}]})
    r = LiveRunner(None)
    r.video_dir = tmp_path
    note = r._guessed_video(music, "", "土豆姐")
    assert "没提到「土豆姐」" in note and "Lauren Tan 演讲" in note   # 点出提到它的那个视频
    assert r._guessed_video(music, "音乐", "土豆姐") == ""           # 写了视频：照它找，不多嘴
    assert r._guessed_video(music, "", "AI") == ""                   # 里面提到了：就是它


def test_taking_one_of_several_matching_videos_is_said_out_loud(tmp_path):
    from cyber_worker.automation.media import library
    names = ("雷神笔记本", "Mac mini 实测", "AI Agent 用什么电脑")
    for name in names:
        (tmp_path / name).mkdir()
        library.save_json(tmp_path / name, library.BRIEF, {"shots": [{"index": 1, "text": "讲电脑怎么选"}]})
    r = LiveRunner(None)
    r.video_dir = tmp_path
    run = live_module.Run(id="t1", text="讲电脑的那个视频里说了啥")
    run.candidates = ("讲电脑的", list(names))  # 这件事里按「讲电脑的」列出了三个
    note = r._other_videos(run, tmp_path / "Mac mini 实测", "Mac mini 实测")
    assert "这次找的是「Mac mini 实测」" in note and "雷神笔记本" in note and "AI Agent 用什么电脑" in note
    assert r._other_videos(run, tmp_path / "Mac mini 实测", "Mac mini 实测") == ""  # 只提醒一次
    later = live_module.Run(id="t2", text="Mac mini 实测里说了啥")  # 另一件事（或另一个帮手）：看不到上一件事的候选
    assert r._other_videos(later, tmp_path / "Mac mini 实测", "Mac mini 实测") == ""


def test_a_video_search_that_answered_the_question_ends_the_task_without_another_ask(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.automation.media import library
    from cyber_worker.engine.video_find import Hit
    folder = tmp_path / "AI抢工作"
    folder.mkdir()
    shot = {"index": 1, "start": 0.0, "end": 30.0, "image": "", "text": "失业率是5.7%"}
    library.save_json(folder, library.BRIEF, {"video": str(folder / "v.mp4"), "seconds": 60, "shots": [shot]})
    r, _, _, asked = agent_runner([D("video_find", video="AI抢工作", what="失业率", ask="是多少")])
    r.video_dir = tmp_path
    hit = Hit(1, 0.0, 30.0, "主播在讲数据", "失业率是5.7%", "", 0.9)
    r.find_moment = lambda *a, **k: SimpleNamespace(hits=[hit], total=None, answer="5.7%。", notes=[], described=0,
                                                    spans=lambda: [(0.0, 30.0, [hit])])
    r.start("那个视频里失业率是多少")
    st = wait_end(r)
    assert st["note"] == "5.7%。" and len(asked) == 1        # 搜索答出来了：直接交差，不再问模型组织一遍
    ask = D("video_find", video="AI抢工作", what="失业率", ask="是多少")
    r2, _, _, asked2 = agent_runner([ask, D("finish", result="看不出来")])
    r2.video_dir = tmp_path
    r2.find_moment = lambda *a, **k: SimpleNamespace(hits=[hit], total=None, answer="看不出来", notes=[], described=0,
                                                     spans=lambda: [(0.0, 30.0, [hit])])
    r2.start("那个视频里失业率是多少")
    wait_end(r2)
    assert len(asked2) == 2                                   # 没答出来：照常问模型


def test_a_video_search_without_an_ask_uses_your_words_as_the_question(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.automation.media import library
    from cyber_worker.engine.video_find import Hit
    folder = tmp_path / "AI抢工作"
    folder.mkdir()
    shot = {"index": 1, "start": 0.0, "end": 30.0, "image": "", "text": "失业率是5.7%"}
    library.save_json(folder, library.BRIEF, {"video": str(folder / "v.mp4"), "seconds": 60, "shots": [shot]})
    r, _, _, asked = agent_runner([D("video_find", video="AI抢工作", what="失业率")])   # 没写 ask
    r.video_dir = tmp_path
    seen = []
    hit = Hit(1, 0.0, 30.0, "主播在讲数据", "失业率是5.7%", "", 0.9)

    def find(q, *a, **k):
        seen.append(q.ask)
        return SimpleNamespace(hits=[hit], total=None, answer="5.7%。", notes=[], described=0, spans=lambda: [(0.0, 30.0, [hit])])
    r.find_moment = find
    r.start("那个视频里失业率是多少")
    st = wait_end(r)
    assert seen == ["那个视频里失业率是多少"] and st["note"] == "5.7%。" and len(asked) == 1


def test_a_number_from_an_analysed_video_summary_is_not_sent_back(tmp_path):
    from cyber_worker.automation.media import library
    folder = tmp_path / "短剧上瘾"
    folder.mkdir()
    library.save_json(folder, library.BRIEF, {"shots": []})
    library.save_json(folder, library.SUMMARY, {"overall": "博主王小七累计看了640小时短剧"})
    r, _, _, asked = agent_runner([D("finish", result="一共刷了 640 个小时。"), D("finish", result="确认不了")])
    r.video_dir = tmp_path
    r.start("讲短剧那个博主一共刷了多少个小时")
    st = wait_end(r)
    assert st["note"] == "一共刷了 640 个小时。" and len(asked) == 1   # 视频清单里的总结也算看过：不退回去重找


def test_a_hunch_is_shown_first_and_the_planner_checks_it():
    """拿不准的事：闲聊短路先说印象（页面放在你那句后面），再交给完整规划去查，规划知道刚才说了什么。"""
    from cyber_worker.engine.chat import Hunch
    asked = []

    def plan(task, building, variables, done, *a, **k):
        asked.append(tuple(done))
        return D("finish", result="查到了 是七点 刚才记错了")

    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None, agent=lambda: (display, FakeDriver()),
                   plan=plan, chat=lambda text, history, persona: Hunch("好像是六点？我查一下"))
    r.say("香山周末人多吗")
    st = wait_end(r)
    assert st["hunch"] == "好像是六点？我查一下" and st["status"] == "done"
    assert any("已经先回了用户：「好像是六点？我查一下」" in x for x in asked[0])


def test_the_first_step_is_shown_and_not_taken_as_something_to_correct():
    """等不了的事先说的那一步：查完的回答照样写全，不去对「刚才说的对不对」。"""
    from cyber_worker.engine.chat import Hunch
    asked = []

    def plan(task, building, variables, done, *a, **k):
        asked.append(tuple(done))
        return D("finish", result="没用，先冲凉水。")

    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None, agent=lambda: (display, FakeDriver()),
                   plan=plan, chat=lambda text, history, persona: Hunch("立刻用流动冷水冲。", careful=True))
    r.say("刚被热水烫了一下，抹牙膏有用吗")
    assert wait_end(r)["hunch"] == "立刻用流动冷水冲。"
    told = "\n".join(asked[0])
    assert "立刻用流动冷水冲。" in told and "不说他已经在做" in told and "记错" not in told


def test_an_emergency_is_answered_before_anything_is_looked_up():
    from cyber_worker.engine.chat import Hunch
    seen = []

    def plan(task, building, variables, done, *a, **k):
        seen.append((r.state()["hunch"], tuple(done)))
        return D("finish", result="现在就打 120，身份证和医保卡让家人拿。")

    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None, agent=lambda: (display, FakeDriver()),
                   plan=plan, chat=lambda text, history, persona: Hunch("我查一下"))
    r.say("胸口压着疼半小时了，出冷汗，查查去哪家医院")
    end = wait_end(r)
    assert end["status"] == "done", (end["error"], seen)
    assert "120" in seen[0][0] and "我查一下" not in seen[0][0]      # 第一次问模型之前，页面上已经有了
    assert any("尽快交差" in x for x in seen[0][1])


@pytest.mark.parametrize("why", ["too long", "stopped"])
def test_a_finished_answer_is_handed_over_when_the_rewrite_fails(why):
    """回答被退回去核对，重写时模型想不出来、或者用户叫停：交写好的那份，写明哪个数没核对到。"""
    from cyber_worker.automation.agent.base import LiveCancelled, LiveError
    asked = []

    def plan(task, *a, **k):
        asked.append(task)
        if len(asked) > 1:
            raise LiveError("这一步太难了") if why == "too long" else LiveCancelled()
        return D("finish", result="一共要花 4371 元。")

    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None, agent=lambda: (display, FakeDriver()),
                   plan=plan)
    r.say("查查现在要多少钱")
    st = wait_end(r)
    assert st["status"] == ("done" if why == "too long" else "stopped") and len(asked) == 2
    assert "一共要花 4371 元" in st["note"] and "4371 没核对到" in st["note"]


def test_skipping_a_model_download_says_where_to_get_it_later():
    from types import SimpleNamespace

    from cyber_worker.automation.live import Run
    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None)
    r.models = SimpleNamespace(missing=lambda keys: [SimpleNamespace(key=k, size=24_000_000, purpose="挑表情包") for k in keys])
    asked = []
    r._wait_answer = lambda run, question, options: asked.append(options) or "先不用"
    run = Run("x", "随便聊聊")
    assert r._need_models(run, ("bge",), "表情包", "这次不配表情包") is False
    assert "设置 › 功能组件" in asked[0][1]["detail"]
    assert run.steps[-1].name == "先不下载功能组件" and "设置 › 功能组件" in run.steps[-1].think


def test_picking_several_videos_on_a_page_waits_for_all_of_them_and_reports_each():
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import LiveRunner, Run
    first = NS(id="a", status="choose", hint="徒步", group="",
               referer="p", choices=[{"url": "u1"}, {"url": "u2"}], page_title="徒步",
               url="page", got=0, total=0, speed=0, stage="", error="", blocked=False, _done={})
    second = NS(id="b", status="queued", hint="徒步 (2)", group="a", referer="p", error="", _done={}, got=0, total=0)
    queue = NS(items=[first], follow=lambda url, by, **kw: first, stop=lambda i: None)
    ticks = iter(range(100))

    def sleep(_):
        t = next(ticks)
        if t == 1:   # 用户挑了两个：第一个接着这一项下，第二个排在后面
            first.status, first.group = "queued", "a"
            queue.items.append(second)
        elif t == 3:
            first.status, first._done = "done", {"path": "1.mp4"}
        elif t == 5:
            second.status, second._done = "done", {"path": "2.mp4"}
    r = LiveRunner(None, sleep=sleep)
    job = NS(stop=threading.Event(), note="", step=NS(think="", progress=None))
    run = Run("r1", "下这个")
    said = r._queued_fetch(run, queue, job, "video_download", "page", lambda d: f"下好了 {d['path']}")
    assert "挑了 2 个" in said and "下好了 1.mp4" in said and "下好了 2.mp4" in said   # 两个都给模型，后面两个都分析
    rows = run.files["items"]                                                         # 下载卡片上两个都在，都下好了
    assert [x["id"] for x in rows] == ["v-a", "v-b"] and {x["status"] for x in rows} == {"done"}


def test_a_web_workflow_opens_its_start_url_with_the_variables_filled():
    """网页工作流的起始网址带变量（搜索结果页 ?wd={关键词}）：回放时填好这次的再打开。"""
    lib, driver = FakeLibrary(), FakeDriver()
    lib.ops = ("片名搜索",)
    lib.back = {"片名搜索": ("x/workflows/片名搜索.yaml", "https://video.example/search.html?wd={关键词}")}
    lib.replay = lambda workflow_id, variables, io, gate, task="": ("ok", "")
    r, _, _display, _asked = agent_runner([D("reuse_workflow", workflow="片名搜索", inputs={"关键词": "海贼王"}),
                                          D("finish", result="搜到了")], driver, lib)
    r.start("搜海贼王")
    wait_end(r)
    assert ("open", "https://video.example/search.html?wd=海贼王") in driver.calls


def test_parts_become_a_checklist_and_part_done_ticks_one():
    r, *_ = agent_runner(_built(G("click", goal="买菜和做饭", parts=["买菜", "做饭"], target="e1"),
                                G("click", part_done=1, target="e2"), D("fail", reason="没菜了")))
    r.start("先买菜再做饭")
    st = wait_end(r)
    assert st["parts"] == [{"text": "买菜", "done": True}, {"text": "做饭", "done": False}]  # 没做成：不替它补勾


def test_a_finished_task_ticks_the_parts_the_model_forgot_to_report():
    r, *_ = agent_runner(_built(G("click", goal="买菜和做饭", parts=["买菜", "做饭"], target="e1"),
                                G("click", part_done=1, target="e2"), D("finish", result="都做好了")))
    r.start("先买菜再做饭")
    st = wait_end(r)
    assert st["status"] == "done"
    assert [p["done"] for p in st["parts"]] == [True, True]


def test_a_model_server_that_restarts_is_waited_for_and_the_task_goes_on(monkeypatch):
    from cyber_worker.automation.agent import jobs as jobs_mod
    from cyber_worker.automation.live import LiveModelDown
    monkeypatch.setattr(jobs_mod, "MODEL_RETRY", 0.0)
    down = LiveModelDown("模型服务正忙或者在重启", "等一两分钟再试一次。")
    r, *_ = agent_runner([down, down, D("finish", result="都好了")])
    r.start("看看天气")
    st = wait_end(r)
    assert st["status"] == "done"
    waits = [s for s in st["steps"] if s["name"] == "等模型服务恢复"]
    assert len(waits) == 1 and not waits[0]["doing"]  # 一步就够，好了以后不再显示「等待中」


def test_a_model_server_that_never_comes_back_ends_the_task(monkeypatch):
    from cyber_worker.automation.agent import jobs as jobs_mod
    from cyber_worker.automation.live import LiveModelDown
    monkeypatch.setattr(jobs_mod, "MODEL_RETRY", 0.0)
    monkeypatch.setattr(jobs_mod, "MODEL_WAIT", -1.0)
    down = LiveModelDown("模型服务正忙或者在重启", "等一两分钟再试一次。")
    r, *_ = agent_runner([down, down, down])
    r.start("看看天气")
    st = wait_end(r)
    assert st["status"] == "failed" and "没恢复" in st["error"]


def test_a_helper_that_did_a_background_job_shows_its_screen_again_once_it_works_on_screen():
    """先下载（后台任务，没有画面）、后来上屏动手（第 3 级打开浏览器）：画面又送给它，直播窗不会一直「正在准备」。"""

    from cyber_worker.automation import live as live_mod

    class Display:
        def start(self):
            return (0, 0, 100, 100)

        def frame(self):
            return b"jpeg"

    r = LiveRunner(None)
    run = live_mod.Run("r1", "https://www.example.com/v")
    r._w.shows = False  # 下载时标成没有画面
    stop = threading.Event()
    try:
        r._show(run, {}, stop, Display(), object())
        assert r._w.shows and run.live
    finally:
        stop.set()


def test_a_cut_recording_takes_the_recording_name(tmp_path):
    from cyber_worker.automation.media import library
    video = tmp_path / "打开ht-194807.mp4"
    video.write_bytes(b"")
    assert library.title_of(video) == "打开ht-194807"                                      # 没有录像信息：文件名
    video.with_suffix(".json").write_text('{"title": "把滑块拖到最右边"}', encoding="utf-8")
    assert library.title_of(video) == "把滑块拖到最右边"


def test_the_run_trace_is_saved_beside_the_recording_once_it_is_written(tmp_path, monkeypatch):
    from cyber_worker.automation import live as live_mod
    monkeypatch.setattr(sys.modules[live_mod.CaptureMixin.__module__], "TAIL_MAX", 0.0)
    video = tmp_path / "查宿舍-231030.mp4"

    class Capture:
        def __init__(self):
            self.saved = []

        def close(self, **kw):
            self.saved.append(video)

    r = LiveRunner(None)
    r._tail(Capture(), None, "查不到", None, "", ({"text": "多查一下", "steps": []}, [[{"reply": "x"}]]))
    assert json.loads(video.with_suffix(".trace.json").read_text())["text"] == "多查一下"
    assert video.with_suffix(".prompts.json.gz").exists()


def test_the_recording_ends_a_while_after_the_last_line_is_read(monkeypatch):
    from cyber_worker.automation import live as live_mod
    mixin = sys.modules[live_mod.CaptureMixin.__module__]
    monkeypatch.setattr(mixin, "TAIL_LAG", 0.0)
    monkeypatch.setattr(mixin, "TAIL_HOLD", 0.2)

    class Capture:
        saved, closed = (), 0.0

        def close(self, **kw):
            self.closed = time.monotonic()

    def ends_after(said, closing=True):
        r, cap, began = LiveRunner(None), Capture(), time.monotonic()
        if closing:
            r.closing["r1"] = cap
            assert r.capture_of("r1") is cap  # 做完了也还录得进去
        r.said_by = lambda run: None if said is None else began + said
        r._tail(cap, None, "", None, run_id="r1")
        assert r.capture_of("r1") is None
        return cap.closed - began

    assert 0.75 < ends_after(0.6) < 1.1    # 念到 0.6 秒，再留 0.2
    assert ends_after(None) < 0.5          # 没有播报：照旧
    assert ends_after(5, closing=False) < 0.5  # 叫停的：不等


def test_asking_to_analyse_again_really_does_it_even_without_a_summary(tmp_path):
    """分析过、缺总结的视频：说「重新分析」就重切，不是只补一份总结。"""
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import LiveRunner, Run
    folder = tmp_path / "徒步记录"
    folder.mkdir()
    video = folder / "徒步记录.mp4"
    video.write_bytes(b"mp4")
    shots = [{"index": 1, "start": 0.0, "end": 9.0, "image": "a.jpg"}]
    (folder / "brief.json").write_text(json.dumps({"video": str(video), "seconds": 60, "shots": shots}), encoding="utf-8")
    r = LiveRunner(None)
    r.video_dir, r.summarize = tmp_path, lambda *a: None
    r._which_video = lambda *a, **kw: (NS(path=video), "")
    started: list[str] = []
    r._media_job = lambda run, d, tool, title, *a, **kw: started.append(title) or "开始了"
    r._start_video(Run("r1", "重新分析"), NS(tool="video_brief", args={"path": "徒步记录", "again": True}, think=""))
    assert started == ["分析视频「徒步记录」"]
    r._start_video(Run("r2", "看看分镜"), NS(tool="video_brief", args={"path": "徒步记录"}, think=""))
    assert len(started) == 1


def test_a_card_does_not_close_the_job_while_listed_items_are_not_reported_done():
    """挑评论、总结套路是两件事：贴出第一张卡片时顺手带的回答，不算第二件也做了。"""
    rows = [{"title": "甲", "text": "妙"}, {"title": "乙", "text": "绝"}]
    r, *_ = agent_runner([G("show", goal="挑评论再总结", parts=["挑评论", "总结套路"], kind="list", rows=rows,
                            answer="往下看"),
                          D("finish", result="套路有两个：反问、夸张")])
    r.start("挑几条评论，再总结成套路")
    assert wait_end(r)["result"] == "套路有两个：反问、夸张"
    r2, *_ = agent_runner([D("show", kind="list", rows=rows, answer="就这两条")])
    r2.start("挑几条评论")
    assert wait_end(r2)["result"] == "就这两条"
