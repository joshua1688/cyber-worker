"""猜用户的下一句：程序挡什么、一条和几条怎么分、什么时候作废、没人用就少猜。"""

import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from live_fakes import D, agent_runner, wait_end

from cyber_worker.automation.agent.next_prompt import EVERY, IGNORED_MAX
from cyber_worker.engine import routine
from cyber_worker.engine.memory import InMemoryStore
from cyber_worker.engine.next_prompt import NextPrompt, predict, usable
from cyber_worker.studio.wiring.next_prompt import NextPromptWiring, app_now


class Says:
    def __init__(self, *tips, quote="第 113 集", auto=""):
        self.tips, self.quote, self.auto, self.asked = tips, quote, auto, []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        found = [{"from": self.quote, "say": t} for t in self.tips]
        return json.dumps({"kind": "x", "auto": self.auto, "next": found}, ensure_ascii=False)


ASKED = (("牧神记更新到第几集了", "最新是第 113 集，本地有 112 集"),)


def test_one_guess_goes_into_the_input_and_several_become_options():
    assert predict(Says("下载第 113 集"), ASKED) == NextPrompt(suggest="下载第 113 集")
    assert predict(Says("剪成短片", "改个名字"), ASKED).options == ("剪成短片", "改个名字")
    assert len(predict(Says("看一", "听二", "写三", "画四"), ASKED).options) == 3
    assert not predict(Says(), ASKED)


def test_a_guess_must_quote_what_was_just_said_or_done():
    empty = (("牧神记更新到第几集了", "最新是第 113 集"), ("我有哪些定时任务", "列表是空的"))
    assert not predict(Says("每天 9 点提醒我喝水", quote="喝水"), empty)
    assert not predict(Says("下载第 113 集"), empty)  # 更早那轮的不算
    assert not predict(Says("下载它", quote=""), ASKED)
    assert predict(Says("讲讲它", quote="「HLS(m3u8)」"), (("看看", "是 **HLS**（m3u8）分片"),))  # 标点写法不同没关系
    assert predict(Says("展开说说", quote="提权漏洞"), (("看看", "看完了"),), ("Linux 提权漏洞",))


@pytest.mark.parametrize("tip", [
    "帮我回复张三，周六早上8点集合", "回他一句好的", "告诉小林我晚点到", "给妈妈说一声",
    "把这个视频删了", "发给张三看看", "帮我买一台", "给他发个消息", "确实 再深挖一轮", "x" * 80, None, 3])
def test_risky_or_unlike_the_user_is_dropped(tip):
    assert usable(tip, ()) == ""


@pytest.mark.parametrize("tip", ["第二条的回复都说了什么", "更新到108集了告诉我", "把张三那几条消息总结一下"])
def test_reading_replies_or_telling_me_is_fine(tip):
    assert usable(tip, ()) == tip


def test_a_routine_is_the_same_request_on_several_days():
    now = datetime(2026, 12, 17, 8, 10)
    ago = lambda d, h=8: now.replace(hour=h) - timedelta(days=d)  # noqa: E731
    ask = "今天有什么科技新闻"
    assert "3 个不同的日子" in (got := routine.describe(ask, [(ago(1), ask), (ago(2), "今天有什么科技新闻？")], now))
    assert "8 点左右" in got
    assert "点左右" not in routine.describe(ask, [(ago(1, 14), ask), (ago(2, 22), ask)], now)
    assert not routine.describe(ask, [(ago(1), ask), (ago(1, 9), ask), (ago(0, 7), ask)], now)  # 同一天几次不算
    assert not routine.describe(ask, [(ago(20), ask), (ago(30), ask)], now)  # 早就不做的
    assert not routine.describe(ask, [(ago(1), "今天有什么体育新闻"), (ago(2), "算一下 3 加 4")], now)
    assert not routine.describe("继续", [(ago(1), "继续"), (ago(2), "继续")], now)


def test_the_routine_offer_comes_only_once_shown(tmp_path):
    ask, today = "今天有什么科技新闻", datetime.now()
    for d in (1, 2):
        at = today - timedelta(days=d)
        row = json.dumps({"at": at.isoformat(), "text": ask, "status": "done"})
        (tmp_path / f"{at:%Y-%m-%d}.jsonl").write_text(f"{row}\n坏行\n")
    says = Says(auto="以后每天早上 8 点自动发我")
    says.model = "m"
    live = SimpleNamespace(actions=SimpleNamespace(query=lambda what: f"{what} 的样子"))
    g = NextPromptWiring(lambda: says, live, lambda: (), tmp_path, InMemoryStore())
    assert g.predict(((ask, "三条……"),), ()).routine
    assert g.predict(((ask, "三条……"),), ())  # 猜了但没给看（用户又说话了）：下次还能提
    g.shown()
    assert not g.predict(((ask, "三条……"),), ())
    assert "persona 的样子" in says.asked[-1][1].content and "程序数出来的" not in says.asked[-1][1].content


def test_already_scheduled_or_watched_is_not_offered_again(tmp_path):
    states = {"schedule": "- #2「新闻」每天早上 8 点：今天有什么科技新闻", "monitors": "- 周末徒步群：开着"}
    live = SimpleNamespace(actions=SimpleNamespace(query=lambda what: states[what]))
    g = NextPromptWiring(lambda: None, live, lambda: (), tmp_path, None)
    assert g._automated("今天有什么科技新闻？") and g._automated("看看周末徒步群有没有新消息")
    assert not g._automated("看看家庭群有没有新消息")


def test_what_the_assistant_looks_like_now_has_no_internal_names():
    got = {"persona": "个性：话量 寡言（1/10）、脾气 正常（5/10）",
           "settings": "play_sounds（操作音效）= 开；a（录像（GB））= 10\n快捷键：x"}
    text = app_now(SimpleNamespace(query=lambda what: got[what]))
    assert "话量 寡言（最低一档，只能往高调）" in text and "操作音效：开；录像（GB）：10" in text
    assert "play_sounds" not in text and "快捷键" not in text


def test_sending_it_to_me_is_fine_and_only_the_same_request_counts_as_said():
    assert usable("下载第219集发给我", ("斗破苍穹最新一集是第几集",))
    assert usable("下载第113集", ("下载第112集",))  # 数字不同是另一件事
    assert not usable("下载第 112 集！", ("下载第112集",))


def runner(*offers):
    r, _, _, _ = agent_runner([D("finish", result="好了")] * 30)
    got, shown = iter(offers), []
    r.predict_next = lambda history, trace: next(got, None)
    r.on_next = shown.append
    return r, shown


def until(cond):
    end = time.monotonic() + 3
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    return cond()


def do(r, text):
    r.say(text)
    wait_end(r)
    until(lambda: not r._busy())


def test_the_offer_stays_until_you_speak_and_a_number_picks_an_option():
    r, shown = runner(NextPrompt(options=("剪成短片", "改个名字")))
    do(r, "分析一下")
    assert until(lambda: r.next_offer())
    assert shown[0]["options"] == ["剪成短片", "改个名字"]
    assert r.transcript()[-1]["run"]["next"]["options"] == ["剪成短片", "改个名字"]
    do(r, "2")
    assert r._run.text == "改个名字" and r.next_offer() is None and r._next_ignored == 0


def test_a_guess_that_comes_after_you_spoke_again_is_dropped():
    r, shown = runner()
    turn = r._next_turn
    r.predict_next = lambda history, trace: NextPrompt(suggest="下载它")
    r._heed_next("别的事")
    r._guess_next("run", turn, (), ())
    assert not shown and r.next_offer() is None


def test_ignored_again_and_again_it_guesses_less_and_one_use_brings_it_back():
    r, _ = runner()
    for _ in range(IGNORED_MAX):
        r._next_offer = {"id": "a", "suggest": "下载它", "options": []}
        r._heed_next("今天天气怎么样")
    asked = []
    r.predict_next = lambda history, trace: asked.append(1)
    for _ in range(EVERY):
        r._offer_next("a", "x", [])
    assert until(lambda: asked) and len(asked) == 1
    r._next_offer = {"id": "a", "suggest": "下载它", "options": []}
    r._heed_next("下载它")
    assert r._next_ignored == 0


def test_no_next_step_is_recorded_but_a_failed_ask_is_not():
    r, shown = runner(NextPrompt())
    do(r, "算一下")
    assert until(lambda: "next" in r.transcript()[-1]["run"])
    assert r.transcript()[-1]["run"]["next"] == {"suggest": "", "options": []} and not shown
    do(r, "再算一下")  # 没答上来（None）
    assert "next" not in r.transcript()[-1]["run"]
