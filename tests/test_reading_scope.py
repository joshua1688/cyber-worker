"""用户要读到什么程度：「全部看完」要读到底，「全部删掉」「一共几个」「滚两屏」不用。"""
import pytest

from cyber_worker.engine.planner import NotReadThrough, Situation, check, plan
from cyber_worker.engine.planner.checks import UNDERWAY
from cyber_worker.engine.planner.reading_scope import span_of, wants_all

BROWSE = ("把手机借进直播窗，打开抖音，往下刷 20 个视频，每个看几秒。中间挑 4 个评论多的视频点开评论区，往下滚两三屏看看评论，"
          "碰到「展开回复」就点开看一下，再往回滚，然后关掉评论区接着刷。最后告诉我一共刷了几个、看了哪几个视频的评论、"
          "评论里大概在聊什么。只看，不点赞、不评论、不关注、不发任何东西。")
TYPE_AND_CLEAR = ("把手机借进直播窗，打开抖音，点开当前视频的评论区（是直播间就往下刷到一个普通视频），"
                  "评论往下滚两次、往上滚一次。然后点开评论输入框，打上「这个视频不错 nice」，看一下输入框里的字对不对，"
                  "再把字全部删掉，退出评论区。绝对不要点发送。")


@pytest.mark.parametrize("task", [
    "把评论全部看完", "看看这个视频的所有评论，总结一下", "往下滚两屏，把评论全部看完", "把这个帖子从头到尾读完",
    "看 3 个视频的全部评论", "看看群里最后一条消息是谁发的", "一共有多少条评论", "把聊天记录翻到底"])
def test_everything_means_reading_to_the_end(task):
    assert wants_all(task)


@pytest.mark.parametrize("task", [
    BROWSE, TYPE_AND_CLEAR, "把搜索结果全部删掉", "把所有消息标为已读", "看看评论，滚两屏看完就关掉", "看 20 条评论，看完告诉我",
    "他评论里到底说了什么", "吃掉所有果子"])
def test_an_operation_a_count_or_a_stated_amount_does_not(task):
    assert not wants_all(task)


def test_a_period_is_read_in_full_unless_an_amount_is_given():
    assert span_of("看看今天的朋友圈") == "今天" and span_of("看看这两个群今天的消息") == "今天"
    assert span_of("看看今天的朋友圈，滚两屏就行") == ""


def test_saying_what_was_not_done_is_not_still_working():
    assert not UNDERWAY.search("差 1 个没凑够 4 个，刷完 20 个后没再回头找")
    assert UNDERWAY.search("还差一个，我回头找") and UNDERWAY.search("我继续往下找")


class Says:
    """每次都回同一个回答的假模型。"""

    def __init__(self, result):
        self.result, self.asked = result, 0

    def chat(self, messages, **_):
        import json
        self.asked += 1
        return json.dumps({"tool": "finish", "args": {"result": self.result}, "think": "做完了"}, ensure_ascii=False)


def test_the_answer_gets_through_after_being_sent_back_twice_and_says_it_is_partial():
    s = Situation(task="把评论全部看完，总结一下", screen=(("e1", "评论"),), done=("滚动 down（新出现：甲）",))
    with pytest.raises(NotReadThrough):
        check({"tool": "finish", "args": {"result": "都在夸好看"}}, s)
    llm, why = Says("都在夸好看"), []
    d = plan(llm, s, why=why, hurry=True)
    assert llm.asked == 3 and len(why) == 2
    assert d.tool == "finish" and d.args["result"].startswith("都在夸好看") and "没有翻到底" in d.args["result"]


def test_the_two_phone_tasks_finish_at_once():
    for task in (BROWSE, TYPE_AND_CLEAR):
        s = Situation(task=task, screen=(("e1", "评论"),), done=("滚动 down（新出现：甲）",))
        assert check({"tool": "finish", "args": {"result": "做完了，看了 4 个评论区"}}, s).tool == "finish"
