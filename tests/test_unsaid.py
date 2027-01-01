"""代写的稿子：替用户编的具体的事认得出，只认稿子里原样有的字。"""
import json
from types import SimpleNamespace as NS

from cyber_worker.automation.agent.tools import local_files
from cyber_worker.engine.voice.grounded import unsaid


class Reply:
    def __init__(self, made_up):
        self.made_up, self.asked = made_up, []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return json.dumps({"made_up": self.made_up}, ensure_ascii=False)


def test_only_words_that_are_in_the_draft_count():
    llm = Reply(["给一只三花猫喂罐头", "稿子里没有的话", "猫", "2027年"])
    text = "我第一次见你，你蹲在笼子前面，给一只三花猫喂罐头。2027年祝你们幸福。"
    assert unsaid(llm, "妹妹结婚，新郎是在救助站认识的", text) == ["给一只三花猫喂罐头"]
    assert "妹妹结婚" in llm.asked[0][1].content


def test_an_open_window_does_not_skip_the_check():
    asked: list[str] = []

    def check(said, _text):
        asked.append(said)
        return ["小时候是我带大的"]

    run = NS(text="给妹妹写份致辞", talk=[], sources=NS(items=[]))
    turn = NS(args={"name": "致辞.docx", "text": "小时候是我带大的。" * 20}, run=run, done=[],
              task=NS(viewed={"沙发清洗 120 元": None}, steers=[]))
    assert local_files._written_for_user(NS(unsaid=check), turn) == ["小时候是我带大的"] and "沙发清洗" in asked[0]
    turn.done = ["读了「材料.docx」"]
    assert local_files._written_for_user(NS(unsaid=check), turn) == []


def test_one_search_does_not_skip_the_check_of_a_letter():
    web = NS(text="夜间噪声一般指晚上十点到次日早上六点之间")
    run = NS(text="写封投诉信", talk=[], sources=NS(items=[web]))
    turn = NS(args={"name": "投诉信.docx", "text": "我楼上凌晨 1 点至 3 点拖椅子。" * 20}, run=run, done=[],
              task=NS(viewed={}, steers=[]))
    rt = NS(unsaid=lambda _said, _text: ["凌晨 1 点至 3 点", "晚上十点到次日早上六点"])
    assert local_files._written_for_user(rt, turn) == ["凌晨 1 点至 3 点"]
    turn.args["text"] = "夜间噪声的危害，凌晨 1 点至 3 点。" * 20  # 不是用谁的口气写的：照网上写的文章
    assert local_files._written_for_user(rt, turn) == []
