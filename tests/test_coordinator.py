"""总管：新说的一句交给哪个帮手、停哪个、还是另派一个。"""

from __future__ import annotations

from cyber_worker.adapters.worker_store import WorkerStore
from cyber_worker.engine.coordinator import Route, route

ROSTER = [{"id": "w1", "title": "贪吃蛇连续玩3局", "progress": "正在打第 2 局"}]


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.seen = reply, []

    def chat(self, messages, **kw):
        self.seen.append(messages)
        return self.reply


def test_dispatch_gets_a_short_name():
    llm = FakeLLM('{"do": "dispatch", "kind": "desktop", "short": "查明天天气啊", "title": "查明天的天气"}')
    got = route(llm, "帮我查下明天的天气", ROSTER, WorkerStore().roster())
    assert got == Route("dispatch", kind="desktop", short="查明天天", title="查明天的天气")
    assert "正在打第 2 局" in llm.seen[0][1].content and "desktop" in llm.seen[0][1].content


def test_steer_and_stop_name_a_running_worker():
    assert route(FakeLLM('{"do": "steer", "worker": "w1"}'), "几分了", ROSTER, "") == Route("steer", "w1")
    assert route(FakeLLM('{"do": "stop", "worker": "w1"}'), "别玩了", ROSTER, "") == Route("stop", "w1")


def test_a_worker_that_does_not_exist_or_nonsense_is_no_decision():
    assert route(FakeLLM('{"do": "steer", "worker": "w7"}'), "几分了", ROSTER, "") is None
    assert route(FakeLLM("交给 w1"), "几分了", ROSTER, "") is None


def test_the_registry_has_desktop_and_game():
    store = WorkerStore()
    assert {"desktop", "game"} <= set(store.kinds)
    assert store.get("没有这种").key == "desktop" and store.get("game").icon


def test_answer_and_ask():
    assert route(FakeLLM('{"do": "answer"}'), "你叫什么", ROSTER, "") == Route("answer")
    got = route(FakeLLM('{"do": "ask", "text": "另开一个，还是让它顺便？"}'), "算一下", ROSTER, "")
    assert got == Route("ask", text="另开一个，还是让它顺便？")
    assert route(FakeLLM('{"do": "ask"}'), "算一下", ROSTER, "") is None  # 没写问什么：不算


def test_a_waiting_helper_shows_its_question():
    llm = FakeLLM('{"do": "answer"}')
    roster = [{"id": "w1", "title": "处理链接", "progress": "", "asking": "这个链接要怎么处理？"}]
    assert route(llm, "现在几点了", roster, "") == Route("answer")
    assert "在等用户回答：这个链接要怎么处理？" in llm.seen[0][1].content


def test_stop_all_is_marked():
    assert route(FakeLLM('{"do": "stop", "worker": "all"}'), "全都别做了", ROSTER, "") == \
        Route("stop", "w1", all=True)


def test_helpers_without_a_name_get_one_from_the_coordinator():
    roster = [{"id": "w1", "title": "查一下北京、上海地铁各有几条线", "progress": "", "unnamed": True}]
    llm = FakeLLM('{"do": "dispatch", "kind": "video", "short": "下视频", "title": "下载视频", '
                  '"names": {"w1": "查地铁线路", "w9": "不存在"}}')
    got = route(llm, "https://example.com/v", roster, "")
    assert got.do == "dispatch" and got.names == {"w1": "查地铁线"}  # 最多 4 个字；没有的帮手不算
    assert "【没简称】" in llm.seen[0][1].content


def test_a_command_is_done_at_once_only_when_it_is_on_the_menu():
    menu = (("live.take", "我来操作"), ("live.view", "直播窗怎么摆"))
    llm = FakeLLM('{"do": "command", "action": "live.view", "args": {"size": "full"}}')
    got = route(llm, "全屏看", ROSTER, "", commands=menu)
    assert got == Route("command", action="live.view", args={"size": "full"})
    assert "live.take：我来操作" in llm.seen[0][1].content
    assert route(FakeLLM('{"do": "command", "action": "stream.start"}'), "开播", ROSTER, "", commands=menu) is None


def test_what_is_being_posted_is_named_and_finished_things_are_cut_short():
    llm = FakeLLM('{"do": "steer", "worker": "w1"}')
    roster = [{"id": "w1", "title": "分享到朋友圈", "progress": "", "post": "微信朋友圈，正文「试一下」"}]
    route(llm, "设成私密", roster, "", (("打开页面。" * 200, "发出去了"),))
    user = llm.seen[0][1].content
    assert "还没发出去：微信朋友圈，正文「试一下」" in user and "已经做完的" in user and len(user) < 600


def test_go_ahead_is_a_reply_not_a_new_job():
    from cyber_worker.engine.coordinator import just_a_reply
    for said in ("直接做就行", "你看着办吧", "随便", "都行，你来", "不知道", "好的", "算了，不用了", "OK"):
        assert just_a_reply(said), said
    for said in ("查明天天气", "讲个笑话", "别玩了", "你叫什么", "打开微信", "好看吗", ""):
        assert not just_a_reply(said), said
