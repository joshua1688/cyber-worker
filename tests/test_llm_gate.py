"""模型请求的自适应并发：一次放几个由实测出字速度定。"""

from __future__ import annotations

import threading
import time

from cyber_worker.infra.llm.gate import GROW_AFTER, Gate, small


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


def test_requests_without_tools_keep_off_the_planner_slots():
    from cyber_worker.infra.llm.gate import pinned
    g = Gate()
    chat = {"messages": [{"role": "user", "content": "你好"}], "chat_template_kwargs": {"enable_thinking": False}}
    with pinned(chat, g) as sent:
        assert "id_slot" not in sent  # 不是 llama.cpp（没报槽位）：不加，别的服务不认这个字段
    g.set_cap(4)
    with pinned(chat, g) as sent:
        assert sent["id_slot"] == 3  # 小请求：最后一个
    with pinned({"messages": chat["messages"]}, g) as sent:
        assert sent["id_slot"] == 2  # 要想的：倒数第二个
    with pinned({**chat, "tools": [{}]}, g) as sent:
        assert "id_slot" not in sent  # 规划：服务自己按缓存挑
