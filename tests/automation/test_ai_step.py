"""「AI 操作」：看到该出现的字就往下；付款、发送、删除由程序拦住；做不下去照实说；急停不等模型。"""
from __future__ import annotations

import json
import random
import threading
import time

import numpy as np
import pytest
from fakes import FakeIO, MemoryAudit

from cyber_worker.automation.runner import NO_MODEL, Cancelled, Gate, Runner, RunStatus
from cyber_worker.automation.schema import Workflow
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.engine import screen_step
from cyber_worker.engine.ports.llm import LLMUnavailable, cancel_event


class Model:
    model = "m"

    def __init__(self, *moves):
        self.moves, self.asked = list(moves), []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        move = self.moves.pop(0) if len(self.moves) > 1 else self.moves[0]
        if isinstance(move, Exception):
            raise move
        return move if isinstance(move, str) else json.dumps(move, ensure_ascii=False)


class Page:
    """假窗口：每动一下换一屏字，画面也跟着变（frozen：怎么点都不变）。"""

    def __init__(self, *screens, frozen=False):
        self.screens, self.frozen, self.at = screens, frozen, 0

    def shown(self):
        return self.screens[min(self.at, len(self.screens) - 1)]

    def load(self):
        pass

    def read(self, img):
        return [w if isinstance(w, TextBox) else TextBox(w, 10.0, 90.0 + 30.0 * i, 60.0, 14.0, 0.99)
                for i, w in enumerate(self.shown())]

    def image(self):
        img = np.full((600, 800, 3), 255, np.uint8)
        if not self.frozen:
            img[100:300, 100:140 + 60 * (self.at % 8)] = 0
        return img


def run(tmp_path, page, model, *, goal="选中 {地点}", done_text="", app="Chrome", max_steps=8, gate=None):
    io, audit = FakeIO(page.image), MemoryAudit()
    for name in ("click", "press_combo", "type_char", "scroll"):
        real = getattr(io, name)

        def moved(*a, _real=real, _name=name, **kw):
            _real(*a, **kw)
            if _name != "type_char":
                page.at += 1
        setattr(io, name, moved)
    workflow = Workflow.model_validate({
        "name": "x", "window": {"app": app, "width": 800, "height": 600}, "variables": ["地点"],
        "steps": [{"id": "s1", "action": "ai", "goal": goal, "done_text": done_text, "max_steps": max_steps},
                  {"id": "s2", "action": "key", "combo": "esc"}]})
    r = Runner(io, ScreenshotStorage(tmp_path / "s"), audit, ocr=page, rng=random.Random(0), sleep=lambda s: None,
               typo_prob=0, llm=lambda: model)
    return r.run(workflow, variables={"地点": "西湖"}, gate=gate), io, audit


CLICK = {"do": "click", "at": [500, 500], "what": "西湖"}


def clicks(io):
    return [c for c in io.calls if c[0] == "click"]


def test_goes_on_once_the_words_show_up(tmp_path):
    model = Model(CLICK)
    result, io, audit = run(tmp_path, Page(["西湖"], ["路线"]), model, done_text="路线")
    assert result.status is RunStatus.OK and len(clicks(io)) == 1 and ("combo", "esc") in io.calls
    x, y = clicks(io)[0][1]
    assert abs(x - 500) < 20 and abs(y - 350) < 20  # 千分比 → 窗口 800×600，窗口在 (100, 50)
    assert "选中 西湖" in model.asked[0][-1].content and model.asked[0][-1].images
    assert [e.detail for e in audit.entries if e.step_id == "s1"] == ["点「西湖」", "看到「路线」了"]


def test_already_there_asks_nothing(tmp_path):
    model = Model(CLICK)
    result, io, _ = run(tmp_path, Page(["路线"]), model, done_text="路线")
    assert result.status is RunStatus.OK and not model.asked and not clicks(io)


def test_saying_done_is_not_enough_when_the_words_are_missing(tmp_path):
    result, _, _ = run(tmp_path, Page(["西湖"]), Model({"do": "done"}), done_text="路线")
    assert result.status is RunStatus.ABORTED
    assert run(tmp_path, Page(["西湖"]), Model({"do": "done"}))[0].status is RunStatus.OK  # 没写看什么：听它的


@pytest.mark.parametrize("label", ["立即支付 ¥58", "提交订单", "发送", "删除", "Send", "退出登录"])
def test_never_pays_sends_or_deletes_even_if_the_model_calls_it_something_else(tmp_path, label):
    page = Page([TextBox(label, 380.0, 290.0, 60.0, 20.0, 0.99)])
    result, io, _ = run(tmp_path, page, Model({**CLICK, "what": "下一步"}))
    assert result.status is RunStatus.ABORTED and not clicks(io) and "不让 AI 做" in result.reason


def test_an_unlabelled_send_icon_is_known_by_what_the_model_calls_it(tmp_path):
    result, io, _ = run(tmp_path, Page(["你好"]), Model({**CLICK, "what": "发送图标"}))
    assert result.status is RunStatus.ABORTED and not clicks(io)


def test_a_long_line_that_mentions_paying_can_be_opened(tmp_path):
    page = Page([TextBox("手把手教你怎么申请退掉已经付款的机票", 380.0, 290.0, 300.0, 20.0, 0.99)], ["路线"])
    result, io, _ = run(tmp_path, page, Model({**CLICK, "what": "第一条结果"}), done_text="路线")
    assert result.status is RunStatus.OK and clicks(io)


def test_types_only_words_from_the_goal_and_enter_only_after_typing(tmp_path):
    model = Model({"do": "key", "key": "enter"}, {"do": "type", "text": "我自己编的话"}, {"do": "type", "text": "西湖"},
                  {"do": "key", "key": "enter"})
    result, io, _ = run(tmp_path, Page(["搜索"], ["路线"]), model, goal="搜「{地点}」", done_text="路线")
    assert result.status is RunStatus.OK and io.typed() == "西湖"
    assert io.calls.count(("combo", "enter")) == 1


@pytest.mark.parametrize(("app", "words"), [("WeChat", ["周末徒步群"]), ("Chrome", ["周末徒步群", "发送"])])
def test_enter_is_refused_where_it_would_send(tmp_path, app, words):
    model = Model({"do": "type", "text": "西湖"}, {"do": "key", "key": "enter"})
    result, io, _ = run(tmp_path, Page(words), model, goal="输入 {地点}", app=app)
    assert result.status is RunStatus.ABORTED and ("combo", "enter") not in io.calls


def test_stops_and_says_why_when_nothing_changes_or_it_takes_too_long(tmp_path):
    moves = [{**CLICK, "at": [x, 500]} for x in (100, 500, 900)]
    result, io, _ = run(tmp_path, Page(["西湖"], frozen=True), Model(*moves), done_text="路线")
    assert "画面都没变" in result.reason and len(clicks(io)) == 3
    result, io, _ = run(tmp_path, Page(["西湖"]), Model(CLICK), done_text="路线", max_steps=5)
    assert "做了 5 步还没看到「路线」" in result.reason and len(clicks(io)) == 5
    assert ("combo", "esc") not in io.calls


def test_cannot_confused_unreachable_or_no_model(tmp_path):
    page = Page(["西湖"])
    assert "要先登录" in run(tmp_path, page, Model({"do": "cannot", "why": "要先登录"}))[0].reason
    assert "想不出" in run(tmp_path, page, Model("不是 JSON"))[0].reason
    assert "连不上" in run(tmp_path, page, Model(LLMUnavailable("没开")))[0].reason
    assert run(tmp_path, page, None)[0].reason == NO_MODEL


def test_a_site_check_stops_it_before_asking(tmp_path):
    model = Model(CLICK)
    result, _, _ = run(tmp_path, Page(["请完成安全验证"]), model)
    assert result.status is RunStatus.ABORTED and not model.asked


def test_panic_does_not_wait_for_the_model(tmp_path):
    thinking, dropped = threading.Event(), threading.Event()

    class Slow(Model):
        def chat(self, messages, **kw):
            thinking.set()
            if cancel_event().wait(10):
                dropped.set()
            return "{}"

    class Stop(Gate):
        def check(self):
            if thinking.is_set():
                raise Cancelled
    began = time.monotonic()
    with pytest.raises(Cancelled):
        run(tmp_path, Page(["西湖"]), Slow(CLICK), gate=Stop())
    assert time.monotonic() - began < 3 and dropped.wait(2)


def test_move_reads_what_the_model_wrote():
    assert screen_step.move_of({"do": "click", "at": [250, 1000]}).at == (0.25, 1.0)
    assert screen_step.move_of({"do": "click", "at": [2500, 10]}).at is None and screen_step.move_of(None) is None


def test_the_same_action_is_not_repeated_after_it_did_nothing(tmp_path):
    down, up = ({"do": "scroll", "to": to, "at": [150, 500]} for to in ("down", "up"))
    page = Page(["键盘", "鼠标"], frozen=True)
    model = Model(down, {**down, "at": [170, 600]}, up)  # 已经在底了还往下滚：不做，告诉它换方向
    result, io, _ = run(tmp_path, page, model, done_text="旁白", max_steps=2)
    ways = [c[1] > 0 for c in io.calls if c[0] == "scroll"]
    assert result.status is RunStatus.ABORTED and True in ways and False in ways
    assert "往下滚不动了" in model.asked[2][-1].content
    offered = [m[0].content for m in model.asked]
    assert "down 或 up" in offered[0] and "只能是 up" in offered[1]  # 滚不动的方向不再给它选
    assert "scroll：" not in screen_step.rules([screen_step.Move("scroll", to=w) for w in ("down", "up")])
    result, io, _ = run(tmp_path, page, Model(CLICK), done_text="路线")
    assert len(clicks(io)) == 1 and "想不出" in result.reason


def test_a_scroll_in_another_part_or_after_a_change_is_not_a_repeat():
    down = screen_step.Move("scroll", (0.1, 0.5))
    assert screen_step.repeats(down, [down]) and not screen_step.repeats(down, [])
    assert not screen_step.repeats(screen_step.Move("scroll", (0.7, 0.5)), [down])
    assert not screen_step.repeats(screen_step.Move("wait"), [screen_step.Move("wait")])


def test_an_end_that_was_reached_is_not_visited_again_until_the_page_changes(tmp_path):
    down, up = ({"do": "scroll", "to": to, "at": [150, 500]} for to in ("down", "up"))

    class Bottom(Page):
        def image(self):  # 第一次往下滚（6 格）没反应，之后每一下都有变化
            img = np.full((600, 800, 3), 255, np.uint8)
            img[100:300, 100:140 + 60 * (max(0, self.at - 6) % 8)] = 0
            return img
    model = Model(down, up, CLICK, down)
    run(tmp_path, Bottom(["西湖"]), model, done_text="路线", max_steps=4)
    offered = [("down" in m[0].content.partition("scroll：")[2][:30]) for m in model.asked]
    assert offered == [True, False, False, True]  # 滚回去以后仍不给「往下」；点过、换了画面才重新给
