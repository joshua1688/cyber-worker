"""引用链：消息账记下收发的消息，引用回复顺着往上找到源头、对上原来那件事。"""
import time

from cyber_worker.engine import quote_chain
from cyber_worker.engine.notify import Bot, Notifier, _without_attached
from cyber_worker.engine.ports.notify import Inbound, Logged
from cyber_worker.infra.sqlite.chat_log import SqliteChatLog
from cyber_worker.infra.sqlite.db import connect


def _wait(cond):
    end = time.monotonic() + 2
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    return cond()


class _Chan:
    """回复时像平台一样给消息编号。"""
    two_way = True
    state = ("connected", "")

    def __init__(self):
        self.n, self.replies = 100, []

    def send(self, notice):
        return []

    def reply(self, target, notice):
        self.n += 1
        self.replies.append(notice)
        return [(str(self.n), notice.text)]

    def start(self, on_message):
        pass

    def stop(self):
        pass


def test_log_keeps_recent_and_fills_run_id_later():
    log = SqliteChatLog(connect(":memory:"))
    log.add(Logged("b", "c", "1", "user", "做事情"))
    log.add(Logged("b", "c", "1", "user", "做事情", run_id="r1"))
    log.add(Logged("b", "c", "1", "user", "做事情"))  # 再记一次不把 run_id 冲掉
    assert log.get("b", "c", "1").run_id == "r1"
    assert log.get("b", "other", "1") is None


def test_walk_stops_at_loops_and_depth():
    log = SqliteChatLog(connect(":memory:"))
    log.add(Logged("b", "c", "1", "user", "a", reply_to="2"))
    log.add(Logged("b", "c", "2", "bot", "b", reply_to="1"))  # 绕回来
    assert [x.msg_id for x in quote_chain.walk(log, "b", "c", "1")] == ["1", "2"]
    for i in range(10, 20):
        log.add(Logged("b", "c", str(i), "user", str(i), reply_to=str(i + 1)))
    assert len(quote_chain.walk(log, "b", "c", "10")) == quote_chain.DEPTH


def test_quoting_a_failure_finds_the_original_ask_and_the_task():
    log = SqliteChatLog(connect(":memory:"))
    runs = iter(["r1", "r2"])
    said = []
    n = Notifier(say=lambda t: (said.append(t) or next(runs), False), log=log,
                 recall=lambda run_id: "目标「下载第 3 集」，没做成，原因：网页打不开" if run_id == "r1" else "")
    ch = _Chan()
    n.put(Bot("b", "Telegram", ch, {"done"}))
    n.heard("b", Inbound("做事情", "c", msg_id="1"))
    n.event("end", {"run_id": "r1", "task": True, "status": "failed", "text": "没做成：网页打不开"})
    assert _wait(lambda: log.get("b", "c", "101") is not None)
    assert log.get("b", "c", "101").run_id == "r1" and log.get("b", "c", "1").run_id == "r1"
    # 引用助手那条「没做成」：平台只给这一层，前情里补上最早那句和那件事
    n.heard("b", Inbound("再试一次", "c", quote="没做成：网页打不开", quote_by="bot", msg_id="2", reply_to="101"))
    head = said[-1]
    assert head.startswith("（引用助手说的：「没做成：网页打不开」）【前情：")
    assert "我说「做事情」" in head and "下载第 3 集" in head and head.endswith("再试一次")
    assert _without_attached(head) == "再试一次"


def test_platform_chain_used_when_the_log_has_nothing():
    text = quote_chain.prelude([], (("user", "做事情"), ("bot", "没做成")))
    assert text == "【前情：被引用的那条是在接着这些说的（从最早的起）：我说「做事情」 → 助手说「没做成」】"
    assert quote_chain.prelude([], ()) == ""


def test_telegram_reply_reports_message_ids(monkeypatch):
    from cyber_worker.infra.notify import telegram
    monkeypatch.setattr(telegram, "call", lambda m, url, body=None, **kw: {"ok": True, "result": {"message_id": 55}})
    bot = telegram.TelegramBot("1:abc", "42")
    assert bot.reply("42", "好了") == [("55", "好了")]


def test_recall_describes_a_task():
    from cyber_worker.automation.agent.recall import describe
    got = describe({"objective": "下载第 3 集", "status": "failed", "error": "网页打不开",
                    "steps": [{"name": "打开网页", "failed": True}]})
    assert got == "目标「下载第 3 集」，没做成，原因：网页打不开，最后几步：打开网页（没成）"


def test_discord_fetches_earlier_layers(monkeypatch):
    from cyber_worker.infra.notify import discord
    bot = discord.DiscordBot("tok", "123")
    bot.me = "me"
    msgs = {"2": {"id": "2", "content": "没做成", "author": {"id": "me"}, "message_reference": {"message_id": "1"}},
            "1": {"id": "1", "content": "做事情", "author": {"id": "u"}}}
    monkeypatch.setattr(bot, "_api", lambda method, path, body=None: msgs[path.rsplit("/", 1)[-1]])
    ref = {"id": "3", "content": "再试", "author": {"id": "u"}, "message_reference": {"message_id": "2"}}
    assert bot._earlier(ref) == (("user", "做事情"), ("bot", "没做成"))


def test_a_quoted_line_is_left_out_of_the_goal_and_the_recording_title():
    from cyber_worker.automation.agent.capture import record_title
    from cyber_worker.automation.agent.state import fallback_objective
    said = "（引用助手说的：「周六晴，18 到 25 度」）那改成周六去"
    assert fallback_objective(said) == "那改成周六去" == record_title(said)
