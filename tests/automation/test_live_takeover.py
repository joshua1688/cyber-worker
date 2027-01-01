"""我来操作（take over）：窗口挪到你的屏幕上、后台在画面上的活暂停、交还后接着做。"""

from __future__ import annotations

import sys
import time

import pytest

from cyber_worker.automation.live import (
    LiveError,
    LiveRunner,
)


def test_take_over_lends_the_window_and_hand_back_tells_the_assistant():
    from cyber_worker.automation.live import HANDED_BACK, Run
    from cyber_worker.automation.workers import Worker
    r = LiveRunner(None)
    r.handback_url = "http://127.0.0.1:9999/api/assistant/handback"
    calls = []
    driver = type("D", (), {"lend": lambda self, back: calls.append(("lend", back)) or "浏览器",
                            "take_back": lambda self: calls.append(("back",))})()
    w = Worker("w1", run=Run("r1", "登录示例网站"), driver=driver)
    r._workers, r._focus = {"w1": w}, "w1"
    assert r.take_over() == "浏览器" and w.run.taken and w.run.snapshot()["taken"]
    assert calls == [("lend", "http://127.0.0.1:9999/api/assistant/handback?worker=w1")]
    assert r.hand_back() and not w.run.taken
    assert calls[-1] == ("back",) and w.inbox.get_nowait() == HANDED_BACK   # 在等你回答的：这就是回答
    assert w.run.talk[-1]["shown"] == "✋ 交还给助手" and w.run.talk[-1]["answer"]   # 聊天里是你一句短话
    assert not r.hand_back()                                                # 没在接管：什么都不做
    w.run.status = "done"
    with pytest.raises(LiveError):
        r.take_over()


def test_clicking_hand_back_twice_is_one_hand_back():
    """窗口挪回去要一两秒，又点了一下；或者它还没动手就再接管、再交还：聊天里一条，助手也只听到一遍。"""
    from cyber_worker.automation.live import Run
    from cyber_worker.automation.workers import Worker
    r = LiveRunner(None)
    driver = type("D", (), {"lend": lambda self, back: "QQ", "take_back": lambda self: r.hand_back()})()  # 挪的时候又点了一下
    w = Worker("w1", run=Run("r1", "设置群资料"), driver=driver)
    r._workers, r._focus = {"w1": w}, "w1"
    for _ in range(2):
        r.take_over()
        assert r.hand_back() and not w.run.taken
    assert len(w.run.talk) == 1 and w.inbox.qsize() == 1
    w.run.talk[0]["heard"] = True  # 它听到了、接着做了：再来一次是新的一次
    r.take_over()
    r.hand_back()
    assert len(w.run.talk) == 2


def test_taking_over_pauses_a_job_that_plays_on_screen_and_hand_back_lets_it_go_on():
    """你接手（比如想自己玩那个游戏）：在画面上按键的后台活整组暂停，不跟你抢；交还后接着跑。不碰画面的照常跑。"""
    import subprocess

    from cyber_worker.automation.agent.state import Job, Step
    from cyber_worker.automation.live import Run
    from cyber_worker.automation.workers import Worker

    def state(pid: int) -> str:
        return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()

    procs = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True) for _ in range(2)]
    try:
        r = LiveRunner(None)
        driver = type("D", (), {"lend": lambda self, back: "游戏", "take_back": lambda self: None})()
        w = Worker("w1", run=Run("r1", "玩贪吃蛇"), driver=driver)
        game, fetch = Job("game1", "玩「贪吃蛇」", Step("玩", "")), Job("video1", "下载视频", Step("下载", ""))
        game.pid, game.on_screen = procs[0].pid, True
        fetch.pid = procs[1].pid
        w.jobs = {"game1": game, "video1": fetch}
        r._workers, r._focus = {"w1": w}, "w1"
        r.take_over()
        time.sleep(0.2)
        assert game.paused and state(procs[0].pid).startswith("T")      # 停住了
        assert not fetch.paused and not state(procs[1].pid).startswith("T")
        r.hand_back()
        time.sleep(0.2)
        assert not game.paused and not state(procs[0].pid).startswith("T")
    finally:
        for p in procs:
            p.kill()
            p.wait()


def test_a_hand_back_that_arrives_after_the_task_ended_is_not_a_new_task():
    from cyber_worker.automation.live import HANDED_BACK
    r = LiveRunner(None)
    spawned = []
    r._spawn = lambda text, persona: spawned.append(text)
    r._inbox.put(HANDED_BACK)
    r._inbox.put(HANDED_BACK)
    r._next(False)
    assert spawned == []
