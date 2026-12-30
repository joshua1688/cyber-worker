"""What you type and say while a helper works: key sounds for the recording, and where it is marked."""

from __future__ import annotations

import itertools
import time

from live_fakes import _parallel_runner, _until


def test_your_keys_in_the_input_become_sounds_of_the_worker_you_watch():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("answer"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r.you_typed("w1", "", "加油")
    r.you_typed("w1", "加油", "加")
    r.you_typed("w1", "", "", sent=True)
    r.you_typed("w9", "", "没有这个帮手")
    ops = [(o["kind"], o.get("text") or o.get("label"), o.get("you")) for o in r.worker_state("w1")["ops"]]
    assert ops[-4:] == [("type", "加", True), ("type", "油", True), ("key", "Backspace", True), ("key", "Enter", True)]
    times = [o["t"] for o in r._workers["w1"].run.ops[-4:]]
    assert all(round(b - a, 3) >= 0.06 for a, b in itertools.pairwise(times))  # 和帮手打字一样匀速：一个隔 0.06 秒
    gate.set()


def test_what_you_say_is_marked_where_you_started_typing():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("answer"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    run = r._workers["w1"].run
    r.you_typed("w1", "", "到")
    started = run.typing_at
    assert started is not None
    time.sleep(0.15)
    r.you_typed("w1", "到", "")  # 全删掉重打：还从最早打的那个字算
    r.you_typed("w1", "", "加")
    r.you_typed("w1", "加", "加油")
    assert run.typing_at == started
    time.sleep(0.25)
    with r._lock:
        assert r.spoke_at(run) == round(started - run.began, 1)
    assert run.typing_at is None  # 用过就清掉，下一句重新算
    gate.set()


def test_editing_the_middle_only_sounds_the_keys_you_pressed():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("answer"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    before = len(r._workers["w1"].run.ops)
    r.you_typed("w1", "完成第五轮之后就呃", "完成第5轮之后就")  # 回头把「五」改成「5」、删掉「呃」
    ops = [(o["kind"], o.get("text") or o.get("label")) for o in r._workers["w1"].run.ops[before:]]
    assert ops == [("key", "Backspace"), ("type", "5"), ("key", "Backspace")]  # 只响 3 下，不把后面的字当成重打
    gate.set()
