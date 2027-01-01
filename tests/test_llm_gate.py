"""模型请求的自适应并发：一次放几个由实测出字速度定。"""

from __future__ import annotations

import threading
import time
from itertools import pairwise

from cyber_worker.infra.llm.gate import GROW_AFTER, Gate, quick, small


def test_small_asks_never_wait_and_big_ones_wait_for_a_slot():
    g = Gate(cap=1)
    order = []
    with g.slot() as n:
        assert n == 1
        with g.slot(small=True) as m:      # 总管判断、闲聊快路：不排队
            assert m == 0
        t = threading.Thread(target=lambda: (g.slot().__enter__(), order.append("second")))
        t.start()
        time.sleep(0.1)
        assert order == []                 # 名额满了：等着
    t.join(1)
    assert order == ["second"]


def test_slows_down_together_means_fewer_and_steady_speed_means_more():
    g = Gate(cap=4)
    g.report(40.0, 1)                      # 单独算：每秒 40 个 token，这是基准
    g.report(12.0, 3)                      # 三个一起算，单个只剩 12：放多了
    assert g.limit == 2
    for _ in range(GROW_AFTER):            # 两个一起、速度还在基准的 3/4 以上：慢慢多放一个
        g.report(35.0, 2)
    assert g.limit == 3
    for _ in range(GROW_AFTER * 5):
        g.report(39.0, g.limit)
    assert g.limit == 4                    # 不超过服务报的上限


def test_a_server_that_handles_many_at_once_is_never_held_back():
    g = Gate(cap=16)
    g.report(50.0, 1)
    for n in range(2, 12):
        g.report(48.0, n)                  # 一起算也不怎么变慢（云端、vLLM 这类）
    assert g.limit == 16


def test_small_means_no_thinking_and_a_short_prompt():
    msgs = [{"role": "user", "content": "1 公里多少米"}]
    assert small({"messages": msgs, "chat_template_kwargs": {"enable_thinking": False}})
    assert not small({"messages": msgs})                                       # 要想
    assert not small({"messages": msgs, "chat_template_kwargs": {"reasoning_effort": "medium"}})
    long = [{"role": "user", "content": "字" * 20000}]
    assert not small({"messages": long, "chat_template_kwargs": {"enable_thinking": False}})   # 提示词很长


def test_the_server_reported_slots_cap_the_limit():
    g = Gate()
    g.set_cap(4)
    assert (g.cap, g.limit) == (4, 4)
    g.set_cap(0)                          # 问不到：不变
    assert g.cap == 4


def test_quick_means_no_thinking_no_tools_and_a_moderate_prompt():
    chat = {"messages": [{"role": "user", "content": "字" * 25000}], "chat_template_kwargs": {"enable_thinking": False}}
    assert quick(chat) and not small(chat)
    assert not quick({**chat, "tools": [{}]})                    # 规划
    assert not quick({"messages": chat["messages"]})             # 要想
    assert not quick({**chat, "messages": [{"role": "user", "content": "字" * 70000}]})


def test_a_quick_ask_skips_the_queue_when_it_fits():
    g = Gate(cap=1)
    g.ctx = 98304
    with g.slot(tokens=50000, owner="甲"), g.slot(tokens=17000, owner="乙", quick=True) as n:
        assert n == 2                                            # 名额满了也进
    assert g.active == 0 and g.used == 0


def test_big_asks_let_a_waiting_quick_one_go_first():
    g, log = Gate(cap=4), []
    g.ctx = 98304
    _together(lambda: _ask(g, log, "规划一", 80000, hold=0.3),
              lambda: _ask(g, log, "闲聊", 20000, quick=True),
              lambda: _ask(g, log, "规划二", 80000))
    assert [n for what, n in log if what == "in"] == ["规划一", "闲聊", "规划二"]


def _ask(g, log, name, tokens, owner="", hold=0.05, **kw):
    with g.slot(tokens=tokens, owner=owner, **kw):
        log.append(("in", name))
        time.sleep(hold)
        log.append(("out", name))


def _together(*asks):
    threads = [threading.Thread(target=f) for f in asks]
    for t in threads:
        t.start()
        time.sleep(0.02)
    for t in threads:
        t.join(8)
        assert not t.is_alive()


def test_two_prompts_that_do_not_fit_the_shared_context_never_run_together():
    g, log = Gate(cap=4), []
    g.ctx = 98304
    _together(lambda: _ask(g, log, "a", 70000, hold=0.2), lambda: _ask(g, log, "b", 40000))
    assert log == [("in", "a"), ("out", "a"), ("in", "b"), ("out", "b")]
    log.clear()
    _together(lambda: _ask(g, log, "a", 40000, hold=0.2), lambda: _ask(g, log, "b", 40000))
    assert log[:2] == [("in", "a"), ("in", "b")]         # 装得下：照旧一起算


def test_one_prompt_bigger_than_the_context_is_still_sent():
    g, log = Gate(cap=4), []
    g.ctx = 1000
    _together(lambda: _ask(g, log, "a", 5000, "甲"))      # 让服务自己说装不下，不在这里永远等下去
    assert log == [("in", "a"), ("out", "a")] and g.used == 0


def test_tasks_that_do_not_fit_take_turns_of_several_asks(monkeypatch):
    from cyber_worker.infra.llm import gate as module
    monkeypatch.setattr(module, "TURN", 0.5)
    monkeypatch.setattr(module, "TICK", 0.02)
    g, log = Gate(cap=4), []
    g.ctx = 98304

    def work(name, rounds):
        for _ in range(rounds):
            _ask(g, log, name, 60000, name, hold=0.1)
            time.sleep(0.02)                              # 动手操作的那一会儿：不让出去
    _together(lambda: work("甲", 12), lambda: work("乙", 3))
    order = [n for what, n in log if what == "in"]
    switches = sum(a != b for a, b in pairwise(order))
    assert order[:3] == ["甲"] * 3 and "乙" in order[:8]   # 连着问几步，到时间就换，等的不会一直等
    assert switches <= 3 and order.count("甲") == 12 and order.count("乙") == 3


def test_a_task_that_stopped_asking_gives_up_its_turn(monkeypatch):
    from cyber_worker.infra.llm import gate as module
    monkeypatch.setattr(module, "TURN_GAP", 0.1)
    monkeypatch.setattr(module, "TICK", 0.02)
    g, log = Gate(cap=4), []
    g.ctx = 98304
    _together(lambda: _ask(g, log, "a", 60000, "甲"), lambda: _ask(g, log, "b", 60000, "乙"))
    assert [n for w, n in log if w == "in"] == ["a", "b"] and g.turn == "乙"


def test_a_finished_task_hands_its_turn_over_at_once(monkeypatch):
    from cyber_worker.infra.llm import gate as module
    monkeypatch.setattr(module, "TICK", 0.02)
    g, log = Gate(cap=4), []
    g.ctx = 98304
    _ask(g, log, "a", 60000, "甲")
    g.hand_over("乙")                                      # 不是轮到的那件：不动
    assert g.turn == "甲"
    g.hand_over("甲")
    began = time.monotonic()
    _ask(g, log, "b", 60000, "乙")
    assert g.turn == "乙" and time.monotonic() - began < 1


def test_waiting_for_a_turn_stops_when_cancelled(monkeypatch):
    import pytest

    from cyber_worker.engine.ports.llm import LLMCancelled, cancel_on
    from cyber_worker.infra.llm import gate as module
    monkeypatch.setattr(module, "TICK", 0.02)
    g, stop = Gate(cap=1), threading.Event()
    stop.set()
    with g.slot(), cancel_on(stop), pytest.raises(LLMCancelled), g.slot(tokens=1, owner="乙"):
        pass
    assert g.active == 0 and g._waiting == []


def test_sizes_are_learned_from_what_the_server_reports():
    g = Gate()
    body = {"messages": [{"role": "user", "content": "字" * 30000}], "max_tokens": 100}
    first = g.sizer.tokens(body)
    for _ in range(20):
        g.sizer.learn(body, 15000)
    assert first > 20000 and 14000 < g.sizer.tokens(body) < 16500
    pic = {"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "x" * 900000}}]}]}
    assert g.sizer.tokens(pic) < 10000                    # 图片的编码不当成字数


def test_warming_up_asks_for_the_context_size_first(monkeypatch):
    """预热和第一件事的第一问前缀一样、各要六万词元：先知道上下文多长，闸门才拦得住，不会一起读。"""
    from cyber_worker.infra.llm import gate as gates
    g = Gate()
    monkeypatch.setattr(gates, "limits", lambda url: (0, 0))
    gates.probe_now(g, "http://x/v1")
    assert not g.probed  # 机器还没开：下次再问
    monkeypatch.setattr(gates, "limits", lambda url: (4, 98304))
    gates.probe_now(g, "http://x/v1")
    assert g.probed and g.ctx == 98304 and g.cap == 4 and not g._fits(45000, 62000)


def test_upkeep_starts_only_when_idle_and_drops_out_when_another_ask_comes(monkeypatch):
    from cyber_worker.engine.ports.llm import LLMCancelled, cancel_event
    from cyber_worker.infra.llm import gate as module
    monkeypatch.setattr(module, "TICK", 0.02)
    g, log = Gate(cap=4), []

    def tidy():
        try:
            with module.yielding(), g.slot(tokens=8000):
                log.append("整理开始")
                if cancel_event().wait(5):   # 和真的一样：叫停信号一来连接就断
                    raise LLMCancelled("叫停了")
        except LLMCancelled:
            log.append("整理让路")

    t = threading.Thread(target=tidy)
    with g.slot(tokens=60000):
        t.start()
        time.sleep(0.1)
        assert log == [] and g._waiting == []  # 别人正在问：不开始
    # 上面那一问进来时它还没排队：空下来就开始
    for _ in range(100):
        if log:
            break
        time.sleep(0.01)
    assert log == ["整理开始"]
    began = time.monotonic()
    with g.slot(tokens=60000, owner="甲"):
        assert time.monotonic() - began < 0.5  # 新的一问不等它
    t.join(2)
    assert log == ["整理开始", "整理让路"] and g.active == 0 and g.used == 0 and not g._aside


def test_rereading_a_long_prompt_does_not_eat_into_the_turn(monkeypatch):
    from cyber_worker.infra.llm import gate as module
    monkeypatch.setattr(module, "TURN", 100.0)
    g = Gate(cap=4)
    g.ctx, g.turn, g._since, g._left = 98304, "甲", 0.0, 1000.0
    g._sizes, g._waiting = {"甲": 60000, "乙": 60000}, ["乙"]
    assert not g._my_turn("甲", 60000, 101.0) and g._my_turn("乙", 60000, 101.0)
    g.reread("乙", 80.0)                          # 不是轮到的那件：不算
    g.reread("甲", 2.0)                           # 有缓存、很快就出字：不是重读
    assert not g._my_turn("甲", 60000, 101.0)
    g.reread("甲", 80.0)                          # 重读了 80 秒：之后连着做 240 秒
    assert g._my_turn("甲", 60000, 80.0 + 239) and not g._my_turn("乙", 60000, 80.0 + 239)
    assert g._my_turn("乙", 60000, 80.0 + 241)


def test_recording_topics_dropped_for_a_task_are_asked_again(tmp_path, monkeypatch):
    from cyber_worker.engine.ports.llm import LLMCancelled
    from cyber_worker.studio import recording_topics as topics
    stop, tries = threading.Event(), []

    def once(root, categorize, skip):
        tries.append(set(skip))
        if len(tries) == 1:
            raise LLMCancelled("给别的请求让路")
        stop.set()
    monkeypatch.setattr(topics, "label_once", once)
    topics.run(tmp_path, None, lambda: True, stop, tick=0)
    assert tries == [set(), set()]          # 让路不算归不出来：下一轮照样归


def test_a_quick_ask_waits_for_a_warm_up_that_is_already_reading():
    from cyber_worker.infra.llm.gate import step_aside
    g, log, reading = Gate(cap=4), [], threading.Event()
    g.ctx = 98304

    def warm():
        with step_aside(threading.Event()), g.slot(tokens=50000):
            log.append("预热开始")
            reading.set()
            time.sleep(0.2)
            log.append("预热读完")

    t = threading.Thread(target=warm)
    t.start()
    assert reading.wait(2)
    with g.slot(tokens=300, small=True):                         # 总管那种很短的照进
        log.append("小请求")
    with g.slot(tokens=20000, quick=True):
        log.append("快请求")
    t.join()
    assert log == ["预热开始", "小请求", "预热读完", "快请求"]


def test_side_asks_keep_off_the_slot_that_holds_the_task():
    from cyber_worker.infra.llm.gate import QUICK_CHARS
    g = Gate()
    ask = {"messages": [{"role": "user", "content": "起个名"}]}
    with g.lane(ask) as sent:
        assert "id_slot" not in sent  # 不是 llama.cpp：不带这个字段
    g.set_cap(4)
    with g.lane(ask) as a, g.lane(ask) as b:
        assert (a["id_slot"], b["id_slot"]) == (3, 2)  # 同时两个：各用各的
        assert a["cache_prompt"] is False  # 不接着用旧缓存
    with g.lane(ask) as again:
        assert again["id_slot"] == 3
    for big in ({**ask, "tools": [{}]}, {"messages": [{"role": "user", "content": "长" * QUICK_CHARS}]}):
        with g.lane(big) as sent:
            assert "id_slot" not in sent and "cache_prompt" not in sent
    one = Gate()
    one.set_cap(1)
    with one.lane(ask) as sent:
        assert "id_slot" not in sent  # 只有一个槽位：没得留


def test_a_conversation_keeps_its_prompt_in_its_own_lane():
    from cyber_worker.engine.ports.llm import keep_prompt
    g, ask = Gate(), {"messages": [{"role": "user", "content": "你好"}]}
    g.set_cap(4)
    for _ in range(2):
        with keep_prompt(), g.lane(ask) as said:
            assert (said["id_slot"], said["cache_prompt"]) == (2, True)
        with g.lane(ask) as other:  # 夹在中间的别的小请求不占它的槽位
            assert (other["id_slot"], other["cache_prompt"]) == (3, False)


def test_warming_right_after_a_task_does_not_wait_for_small_asks():
    from cyber_worker.infra.llm.gate import step_aside
    g, started = Gate(), []

    def warm(eager):
        with step_aside(threading.Event(), eager), g.slot(tokens=50000):
            started.append(eager)
    with g.slot(small=True, tokens=100):
        t = threading.Thread(target=warm, args=(True,))
        t.start()
        t.join(1)
        assert started == [True]  # 小请求还在问，它照样开始
    with g.slot(tokens=1000):
        t = threading.Thread(target=warm, args=(True,))
        t.start()
        t.join(0.2)
        assert started == [True]  # 大请求在算：等
    t.join(3)
    assert started == [True, True]


def test_the_chat_ask_lets_the_server_bring_back_its_long_prompt():
    """固定了槽位就接不上存走的开头：开头长的让服务自己挑。"""
    g = Gate()
    g.set_cap(4)
    messages = [{"role": "system", "content": "字" * 20000}]
    with g.lane({"messages": messages, "chat_template_kwargs": {"enable_thinking": False}}) as chat:
        assert "id_slot" not in chat and chat["cache_prompt"] is True
    with g.lane({"messages": messages}) as worked_out:  # 要先想再答的也是同一份开头
        assert "id_slot" not in worked_out and worked_out["cache_prompt"] is True
    long_read = [{"role": "system", "content": "整理一下"}, {"role": "user", "content": "字" * 20000}]
    with g.lane({"messages": long_read}) as summary:  # 长的是材料、不是开头：照旧待在留给它们的槽位里
        assert summary["id_slot"] in (2, 3) and summary["cache_prompt"] is False
    big = {"messages": messages, "tools": [{}]}
    with g.lane(big) as body:
        assert body is big


def test_the_long_prompt_is_read_again_before_small_asks_push_it_out():
    """llama.cpp 每问一个小请求就多存一份，满了先删最早的：攒到 CROWDED 个，事后整理之前补读一次。"""
    from cyber_worker.infra.llm.gate import CROWDED, yielding
    g, read = Gate(), []
    g.set_cap(4)
    g.refresh = lambda: read.append(1)
    small, big = {"messages": [{"role": "user", "content": "起个名"}]}, {"messages": [], "tools": [{}]}

    def ask(body):
        with g.lane(body):
            pass

    def tidy():
        with yielding(), g.slot(tokens=100):
            pass
    for _ in range(CROWDED - 1):
        ask(small)
    tidy()
    assert not read
    ask(small)
    with g.slot(small=True, tokens=100):  # 用户在等的那一问：不停下来补读
        pass
    assert not read
    tidy()
    tidy()
    assert read == [1]  # 只补一次
    for _ in range(CROWDED - 1):
        ask(small)
    ask(big)  # 真用了一次大请求：重新数
    tidy()
    assert read == [1]

