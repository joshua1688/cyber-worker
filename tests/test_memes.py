import json
from types import SimpleNamespace

import pytest

from cyber_worker.engine.chat import quick_chat
from cyber_worker.engine.memory import InMemoryStore
from cyber_worker.engine.ports.web import ListItem, SearchResult, WebList, WebPage
from cyber_worker.engine.voice import acts, memes
from cyber_worker.engine.voice.meme_learn import NotCovered, look_up, searchable, trending
from cyber_worker.studio.wiring.memes import MemeKit


class FakeLLM:
    model = "m"

    def __init__(self, *answers):
        self.answers, self.asked = [json.dumps(a, ensure_ascii=False) for a in answers], []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class FakeWeb:
    def __init__(self, text, hosts=("a.com", "b.com"), videos=()):
        self.text, self.queries, self.hosts, self.videos = text, [], hosts, videos

    def search(self, query, count=8, allowed=(), blocked=()):
        self.queries.append(query)
        return [SearchResult("标题", f"https://{host}/a", "") for host in self.hosts]

    def fetch(self, url, max_chars=6000):
        return WebPage(url, "标题", self.text)

    def list_page(self, url):
        return WebList(url, "", (tuple(ListItem(f"https://b.com/video/{i}", t, f"{n} 3 01:00 {t}")
                                       for i, (t, n) in enumerate(self.videos)),))


def first(said):
    found = memes.MemeBook().find(said)
    return found[0].source if found else ""


def test_every_builtin_row_reads_and_no_line_is_listed_twice():
    rows = [x for x in memes.BUILTIN.read_text(encoding="utf-8").splitlines() if x.strip()]
    book = memes.builtin()
    assert len(book) == len(rows) > 100
    lines = [memes.normalize(x) for m in book for x in m.lines]
    assert len(lines) == len(set(lines))


def test_finds_by_sound_and_with_words_around_it():
    assert "阿甘正传" in first("妈的二等兵干！")
    assert "阿甘正传" in first("你来到军队的唯一目的是什么！")
    assert "打工奇遇" in first("宫廷玉液酒")
    assert "狄仁杰" in first("元芳，你怎么看？")


def test_everyday_words_do_not_hit():
    book = memes.MemeBook()
    for said in ("二等兵是什么军衔", "今天好累", "我爸今天住院了", "帮我打开微信", "明天几点上课", "你好", "最近上火了怎么办",
                 "这个视频多大", "晚上吃什么", "把音量调低一点", "你没事吧，听说你刚才崩溃了"):
        assert book.find(said) == [], said


def test_the_scene_goes_on_in_the_next_turns():
    now, before = memes.MemeBook().for_turn("大声点！", (("二等兵甘！", "是，教官！"),))
    assert not now and "阿甘正传" in before[0].source


def test_plays_along_whatever_the_persona_and_keeps_the_line_as_it_is():
    llm = FakeLLM({"asks": "别的", "bit": "阿甘正传", "act": "接梗", "answer": "执行你的一切命令，教官！"})  # 漏写 route
    seen, unknown = [], []
    got = quick_chat(llm, "二等兵甘！", persona="说话一本正经，不开玩笑、不玩梗", acts=seen,
                     memes=memes.MemeBook(), on_unknown=unknown.append)
    assert got == "执行你的一切命令，教官！" and seen == ["接梗"] and unknown == []
    assert len(llm.asked) == 1  # 不再改写、去重
    assert "阿甘正传" in llm.asked[0][1].content


def test_an_unknown_bit_is_reported_once_it_is_answered():
    llm, unknown = FakeLLM({"route": "chat", "bit": "像是梗，出处不确定", "act": "接梗", "answer": "在"}), []
    quick_chat(llm, "紫薯精听令", memes=memes.MemeBook(), on_unknown=unknown.append)
    plain = FakeLLM({"route": "chat", "bit": "", "act": "直接答", "answer": "好"})
    quick_chat(plain, "嗯", memes=memes.MemeBook(), on_unknown=unknown.append)
    assert unknown == ["紫薯精听令"]


def test_play_has_no_cooldown():
    assert "别再用它" not in acts.nudge(["接梗", "接梗"])


def test_learns_only_what_the_page_says():
    row = {"lines": ["紫薯精听令"], "source": "短剧《紫薯传》", "scene": "大王喊手下", "next": "末将在！"}
    web = FakeWeb("「紫薯精听令」出自短剧《紫薯传》，手下回「末将在」。")
    got = look_up(FakeLLM({"memes": [row]}), web, "紫薯精听令")
    store = InMemoryStore()
    assert memes.MemeBook(store).learn(got) == 1
    again = memes.MemeBook(store)  # 重开还在
    assert again.find("紫薯精听令")[0].next == "末将在！" and again.learn(got) == 0
    assert look_up(FakeLLM({"memes": [row]}), FakeWeb(web.text, ("a.com",)), "紫薯精听令") == []  # 只有一个网站讲：冷门，不收
    for plays, kept in (("9.7万", 0), ("12万", 1)):  # 一个网站讲，但视频很火：收
        hot = FakeWeb(web.text, ("a.com",), (("紫薯精听令是什么梗", plays),))
        assert len(look_up(FakeLLM({"memes": [row]}), hot, "紫薯精听令")) == kept
    made_up = {**row, "source": "电影《别的》"}
    assert look_up(FakeLLM({"memes": [made_up]}), web, "紫薯精听令") == []


def test_unrelated_search_results_do_not_count_as_checked():
    with pytest.raises(NotCovered):
        look_up(FakeLLM({"memes": []}), FakeWeb("某大学研究生招生简章"), "紫薯精听令")


def test_private_or_long_words_are_never_searched():
    web = FakeWeb("x")
    for said in ("我的密码是啥", "打给 13800000000", "今天跟老板吵了一架然后回家路上又堵了两个小时真的很烦"):
        assert not searchable(said) and look_up(FakeLLM({"memes": []}), web, said) == []
    assert web.queries == []


def test_trending_keeps_only_lines_written_in_the_titles():
    web = FakeWeb("", videos=(("紫薯精听令是什么梗【梗指南】", "20万"),))
    assert trending(FakeLLM({"lines": ["紫薯精听令", "标题里没有的"]}), web, "2026年12月") == ["紫薯精听令"]


def test_daily_refresh_runs_once_a_day_and_remembers_what_it_tried():
    row = {"lines": ["紫薯精听令"], "source": "短剧《紫薯传》", "scene": "大王喊手下", "next": "末将在！"}
    web = FakeWeb("「紫薯精听令」出自短剧《紫薯传》，手下回「末将在」。", videos=(("紫薯精听令是什么梗", "20万"),))
    llm = FakeLLM({"lines": ["紫薯精听令"]}, {"memes": [row]})
    app = SimpleNamespace(meme_store=InMemoryStore(), llm=llm)
    kit = MemeKit(app, lambda: SimpleNamespace(web=web))
    kit.refresh()
    assert kit.book.find("紫薯精听令") and app.meme_store.load("checked")[0]["tried"] == ["紫薯精听令"]
    asked = len(llm.asked)
    kit.refresh()
    assert len(llm.asked) == asked
