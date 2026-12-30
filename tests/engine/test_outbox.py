"""发往聊天软件的队列：断网时留着、恢复了按先后补发；不重复发；一个平台慢不拖住别的。"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace as NS

import pytest

from cyber_worker.engine import outbox
from cyber_worker.engine.ports.notify import NotifyError, RateLimited, Unreached


def wait_until(ok, seconds=3.0):
    end = time.monotonic() + seconds
    while not ok():
        assert time.monotonic() < end, "等不到"
        time.sleep(0.005)


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(outbox, "WAITS", (0.01,))
    monkeypatch.setattr(outbox, "LIMITED_MORE", 0.0)


def box(send, alive=lambda _b: True):
    errors: list = []
    return outbox.Outbox(send, alive, lambda b, e: errors.append(e)), errors


def test_messages_wait_for_the_network_and_arrive_in_order():
    sent, down = [], [3]

    def send(bot, what, target, run_id):
        if down[0]:
            down[0] -= 1
            raise Unreached("连不上")
        sent.append(what)
    out, errors = box(send)
    for what in "一二三":
        out.put(NS(id="t"), what)
    wait_until(lambda: len(sent) == 3)
    assert sent == ["一", "二", "三"] and errors == ["连不上"]  # 只报一次


def test_what_may_have_arrived_is_not_sent_twice():
    tried = []

    def send(bot, what, target, run_id):
        tried.append(what)
        if what == "说不准":
            raise NotifyError("没等到回话")
        if what == "发了一半":
            e = Unreached("断了")
            e.partial = True
            raise e
    out, errors = box(send)
    for what in ("说不准", "发了一半", "好的"):
        out.put(NS(id="t"), what)
    wait_until(lambda: "好的" in tried)
    assert tried == ["说不准", "发了一半", "好的"] and len(errors) == 2


def test_a_limited_message_is_sent_later_but_a_status_dot_is_dropped():
    tried = []

    def dot():
        pass
    dot.dot = True

    def send(bot, what, target, run_id):
        tried.append(what)
        if tried.count(what) == 1:
            raise RateLimited("太勤", 0.01)
    out, _ = box(send)
    out.put(NS(id="t"), dot)
    out.put(NS(id="t"), "结果")
    wait_until(lambda: tried.count("结果") == 2)
    assert tried == [dot, "结果", "结果"]


def test_one_slow_bot_does_not_hold_up_another():
    gate, sent = threading.Event(), []

    def send(bot, what, target, run_id):
        if bot.id == "slow":
            gate.wait(5)
        sent.append(bot.id)
    out, _ = box(send)
    out.put(NS(id="slow"), "大视频")
    out.put(NS(id="fast"), "一句话")
    wait_until(lambda: sent == ["fast"])
    assert out.sending()
    gate.set()
    wait_until(lambda: not out.sending())


def test_waiting_for_the_network_does_not_hold_a_restart(monkeypatch):
    monkeypatch.setattr(outbox, "WAITS", (0.5,))
    alive = [True]

    def send(bot, what, target, run_id):
        raise Unreached("连不上")
    out, errors = box(send, lambda _b: alive[0])
    out.put(NS(id="t"), "结果")
    wait_until(lambda: errors)
    wait_until(lambda: not out.sending())
    alive[0] = False
