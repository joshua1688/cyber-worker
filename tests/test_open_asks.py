"""聊天软件里点了过去的按钮：说这一问过去了，不当成新的一句话去派活。"""
import time

from cyber_worker.engine.notify import Bot, Notifier
from cyber_worker.engine.ports.notify import Inbound
from cyber_worker.infra.notify import telegram


class Chan:
    two_way = True
    state = ("connected", "")

    def __init__(self):
        self.sent, self.replies = [], []

    def send(self, notice):
        self.sent.append(notice)

    def reply(self, target, notice):
        self.replies.append((target, notice))

    def start(self, on_message):
        pass

    def stop(self):
        pass


def wait(cond):
    end = time.monotonic() + 2
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    return cond()


LOGIN = {"run_id": "r1", "text": "京东要登录，怎么登？", "options": [{"title": "我来操作", "takeover": True}], "worker": "w1"}


def _notifier():
    said, held = [], []
    n = Notifier(say=lambda t: (said.append(t), ("", "asked"))[1], hold=held.append,
                 spoken=lambda: ("你想说什么？", [{"title": "接着等"}, {"title": "另开一个"}]))
    ch = Chan()
    n.put(Bot("b", "Telegram", ch, {"ask"}))
    return n, ch, said, held


def _ask(n, ch, payload=LOGIN):
    before = len(ch.sent)
    n.event("ask", payload)
    assert wait(lambda: len(ch.sent) > before)
    return ch.sent[-1].buttons[0].ask


def test_a_press_on_a_question_already_answered_is_not_a_new_message():
    n, ch, said, held = _notifier()
    key = _ask(n, ch)
    n.event("status", {"run_id": "r1", "phase": "act"})  # 在电脑上答过了，接着干
    n.heard("b", Inbound("1", "c", ask=key))
    assert wait(lambda: ch.replies) and "已经过去了" in ch.replies[-1][1].text and not said and not held
    n.heard("b", Inbound("1", "c"))  # 自己打的「1」也一样
    assert wait(lambda: len(ch.replies) == 2) and not said


def test_an_open_question_still_takes_the_answer():
    n, ch, said, held = _notifier()
    n.heard("b", Inbound("1", "c", ask=_ask(n, ch)))
    assert held == ["w1"] and not said


def test_each_button_answers_its_own_question():
    """登录那一问还开着，点的是另一问的「1」：不能当成选了登录办法。"""
    n, ch, said, held = _notifier()
    _ask(n, ch)
    n.heard("b", Inbound("在吗", "c"))
    assert wait(lambda: ch.replies)
    n.heard("b", Inbound("1", "c", ask=ch.replies[-1][1].buttons[0].ask))
    assert said == ["在吗", "1"] and not held


def test_a_number_after_a_finished_result_is_left_to_the_assistant():
    n, ch, said, _ = _notifier()
    key = _ask(n, ch)
    n.event("end", {"run_id": "r1", "text": "1. 甲\n2. 乙", "status": "done", "title": "查"})
    n.heard("b", Inbound("1", "c"))
    assert said == ["1"]
    n.heard("b", Inbound("1", "c", ask=key))
    assert wait(lambda: any("已经结束了" in r[1].text for r in ch.replies)) and said == ["1"]


def test_telegram_buttons_carry_the_question(monkeypatch):
    from cyber_worker.engine.ports.notify import Button
    bot, heard = telegram.TelegramBot("1:abc", "42"), []
    bot._on_message = heard.append
    monkeypatch.setattr(bot, "_api", lambda *a, **k: {})
    data = bot._button(Button("1. 好", "1", ask="k7"))["callback_data"]
    bot._pressed({"id": "q", "data": data, "message": {"chat": {"id": 42}, "message_id": 5}})
    assert (heard[0].text, heard[0].ask) == ("1", "k7")
    long = bot._button(Button("好", "很长的一句话" * 20, ask="k7"))["callback_data"]
    bot._pressed({"id": "q", "data": long, "message": {"chat": {"id": 42}, "message_id": 5}})
    assert len(long.encode()) <= 64 and (heard[1].text, heard[1].ask) == ("很长的一句话" * 20, "k7")
