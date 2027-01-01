"""做完一件以后：后台要问模型的都问完了，才预热下一件。"""
import threading
import time
from contextlib import contextmanager

from live_fakes import D, agent_runner, wait_end

from cyber_worker.automation.agent.upkeep import Upkeep
from cyber_worker.automation.live import BACKGROUND_TRIES
from cyber_worker.engine.next_prompt import NextPrompt
from cyber_worker.engine.ports.llm import cancel_on


class Keeper(Upkeep):
    def __init__(self):
        self._lock, self.busy, self.warmed = threading.Lock(), [], 0
        self.rewarm = self.warm
        self.over = []
        self.turn_over = self.over.append
        self._upkeep_init()

    def _busy(self):
        return self.busy

    def warm(self):
        self.warmed += 1


def test_warms_only_after_the_last_background_ask():
    k = Keeper()
    first, second = k._upkeep(lambda: None), k._upkeep(lambda: None)
    k._rewarm()
    first()
    assert k.warmed == 0
    second()
    assert k.warmed == 1


def test_a_newcomer_gets_the_first_answer_before_the_long_prompt_is_read():
    k = Keeper()
    k._after_run(False)  # 平时闲聊一句：不用重读
    assert k.warmed == 0
    k.unread = True
    k._after_run(False)
    assert k.warmed == 1
    k._after_run(False)
    assert k.warmed == 1  # 只补这一次
    k._after_run(True)
    assert k.warmed == 2


def test_the_finished_task_gives_its_context_back_at_once():
    k, freed = Keeper(), []
    k.free_context = lambda: freed.append(1)
    k.busy = ["w1", "w2"]  # 还有别的帮手在干：不动它的缓存
    k._free_context("甲")
    assert freed == [] and k.over == ["甲"]  # 排队的位置照样让出来
    k.busy = ["w1"]
    k._free_context()
    assert freed == [1]


def test_does_not_warm_while_someone_is_working():
    k = Keeper()
    k.busy = ["w1"]
    k._upkeep(lambda: None)()
    assert k.warmed == 0


def test_a_failed_background_ask_still_lets_it_warm():
    k = Keeper()

    def fail():
        raise RuntimeError("连不上")
    try:
        k._upkeep(fail)()
    except RuntimeError:
        pass
    assert k.warmed == 1


def test_after_a_task_the_guess_is_asked_before_warming():
    r, *_ = agent_runner([D("open", target="计算器"), D("finish", result="好")])
    order, gate = [], threading.Event()

    def guess(history, trace):
        gate.wait(3)
        order.append("guess")
        return NextPrompt("", ())
    r.predict_next = guess
    r.rewarm = lambda: order.append("warm")
    r.start("打开计算器")
    wait_end(r)
    time.sleep(0.1)
    assert order == []
    gate.set()
    end = time.time() + 3
    while "warm" not in order and time.time() < end:
        time.sleep(0.01)
    assert order == ["guess", "warm"]


@contextmanager
def cut_off(times: list[bool]):
    """套在请求外面的让路开关：times 里依次写着每一次会不会被你的下一句打断。"""
    event = threading.Event()
    if times and times.pop(0):
        event.set()
    with cancel_on(event):
        yield


def until(ok):
    end = time.time() + 5
    while not ok() and time.time() < end:
        time.sleep(0.01)
    return ok()


def earning_runner(cuts, verdict="done"):
    r, *_ = agent_runner([D("open", target="计算器"), D("finish", result="好")])
    r._quiet, asked, got = 0, [], []
    r.idle_ask = lambda: cut_off(cuts)
    r._judge = r.quick_judge = lambda goal, answer: asked.append(1) or verdict
    r.growth = lambda work, text, run: got.append(run) or {"points": 10}
    r.start("打开计算器")
    wait_end(r)
    return asked, got


def test_xp_judging_gives_way_and_is_asked_again():
    asked, got = earning_runner([True, False])
    assert until(lambda: got) and len(asked) == 2 and len(got) == 1


def test_a_verdict_cut_short_is_not_taken_as_a_verdict():
    """被打断时判定常当成「不知道」返回：不能算判过，不然没办成的也给修为。"""
    asked, got = earning_runner([True, False], "not_possible")
    assert until(lambda: len(asked) == 2)
    time.sleep(0.1)
    assert got == []


def test_xp_is_still_given_when_there_was_never_a_quiet_moment():
    asked, got = earning_runner([True] * BACKGROUND_TRIES)
    assert until(lambda: got) and len(asked) == BACKGROUND_TRIES and len(got) == 1


def test_a_guess_cut_short_is_dropped_without_a_retry():
    r, *_ = agent_runner([D("open", target="计算器"), D("finish", result="好")])
    asked, shown = [], []
    r.idle_ask = lambda: cut_off([True])
    r.predict_next = lambda history, trace: asked.append(1) or NextPrompt("再算一个", ())
    r.on_next = shown.append
    r.start("打开计算器")
    wait_end(r)
    assert until(lambda: asked)
    time.sleep(0.1)
    assert len(asked) == 1 and shown == [] and r.next_offer() is None
