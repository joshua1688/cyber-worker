"""字数压到用户要的范围、安排前后一致、不替用户编计划。"""
import json

import pytest

from cyber_worker.engine.chat import quick_chat, say
from cyber_worker.engine.voice.condense import condense, size
from cyber_worker.engine.voice.consistency import daily_mismatch
from cyber_worker.engine.voice.deliverable import as_told, flaws, length_range


class Llm:
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return json.dumps(self.replies.pop(0), ensure_ascii=False)


STORY = "".join(f"第{c}句话写了十个字呀。" for c in "一二三四五六七八九十")


def test_whole_sentences_are_dropped_until_it_fits():
    got = condense(Llm({"drop": [3, 1, 5, 7, 8]}), STORY, 70, 90)
    assert 70 <= size(got) <= 90 and got.startswith("第一句") and got.endswith("第十句话写了十个字呀。")
    assert "第三句" not in got and "第二句" in got            # 只删挑出来的，头一句不动


@pytest.mark.parametrize("reply", [{"drop": []}, {"drop": "3"}, {"drop": [99, "a"]}, {}])
def test_a_useless_pick_leaves_the_text_alone(reply):
    assert condense(Llm(reply), STORY, 70, 90) == STORY


def test_a_text_that_fits_is_never_asked_about():
    llm = Llm()
    assert condense(llm, "刚好。", 1, 10) == "刚好。" and not llm.asked


def test_the_range_comes_from_the_users_words():
    assert length_range("写一段三百字左右的小说") == (255, 345) and length_range("60 字以内") == (36, 60)
    assert length_range("写一篇 3000 字左右的文章") == (0, 0) and length_range("你好") == (0, 0)


def test_a_story_too_long_is_cut_instead_of_written_again():
    long = "\n".join("他站在拥挤的车厢里冷冷看着所有人的脸一言不发。" for _ in range(20))
    llm = Llm({"asks": "别的", "route": "chat", "tone": "平时", "act": "直接答", "answer": long},
              {"drop": list(range(2, 20))})
    got = quick_chat(llm, "把我今天的经历写成一段小说，三百字左右", deai=False)
    assert 255 <= size(got) <= 345 and len(llm.asked) == 2


PLAN = "每天动 30–40 分钟就够。\n\n周一：快走 {}\n\n周二：跳绳 {}\n\n周三：休息，拉伸 10 分钟\n\n周四：慢跑 35 分钟"


@pytest.mark.parametrize(("one", "two", "wrong"), [
    ("15 分钟", "20 分钟", True), ("35 分钟", "30–40 分钟", False), ("15 分钟，拉伸 15 分钟", "30 分钟", False)])
def test_the_opening_and_the_days_agree(one, two, wrong):
    said = daily_mismatch(PLAN.format(one, two))
    assert bool(said) == wrong and "周三" not in said
    assert ("两边改成一致" in flaws("排个计划", PLAN.format(one, two))) == wrong


REPORT = ("一、今日工作\n1. 改了登录页的三个问题\n2. 写了下周的测试计划\n\n二、明日计划\n1. 跟进登录页的测试\n2. 参加评审会\n\n"
          "三、备注\n无")


def test_a_plan_the_user_never_told_is_taken_out():
    told = "帮我写一份今天的工作日报。今天做了：改了登录页的三个问题，写了下周的测试计划"
    assert "明日计划" in flaws(told, REPORT)
    assert as_told(told, REPORT) == "一、今日工作\n1. 改了登录页的三个问题\n2. 写了下周的测试计划\n\n二、备注\n无"
    assert as_told(told, REPORT.replace("二、", "**二、").replace("计划\n1. 跟", "计划**\n1. 跟").replace("三、", "**三、")
                   ).endswith("无")
    numbered = "1. 今日工作\n- 改了登录页的三个问题\n2. 明日计划\n- 参加评审会\n3. 备注\n- 无"
    assert as_told(told, numbered) == "1. 今日工作\n- 改了登录页的三个问题\n3. 备注\n- 无"
    for more in ("，明天接着测", "。下一步：联调"):
        assert as_told(told + more, REPORT) == REPORT
    assert as_told("明天怎么安排", REPORT) == REPORT


OUTFITS = "1. 白衬衫 + 黑西裤 + 短靴\n2. 灰毛衣 + 牛仔裤 + 小白鞋\n3. {}"


@pytest.mark.parametrize(("third", "wrong"), [
    ("黑大衣 + 白衬衫 + 黑西裤 + 短靴", True), ("短靴 + 黑西裤 + 白衬衫（扎进去）", True),
    ("白衬衫 + 黑西裤 + 小白鞋", False), ("黑大衣 + 灰毛衣 + 黑西裤 + 短靴", False)])
def test_outfits_that_only_add_a_piece_are_not_new(third, wrong):
    said = flaws("配出 3 套，一天一套不重样", OUTFITS.format(third))
    assert ("第 3 套和第 1 套" in said) == wrong
    assert not flaws("随便配 3 套", OUTFITS.format(third))


@pytest.mark.parametrize(("text", "answer", "wrong"), [
    ("我忘了她生日，怎么哄", "先认账：「刚看到，你找我啥事？」", True),
    ("我忘了她生日，怎么哄", "直接说：「我错了，忘了你生日，晚上补给你」", False),
    ("我忘了她生日，怎么哄", "先抱抱她，再道歉", False),
    ("她忘了我生日，怎么回", "就说「没关系」", False)])
def test_the_line_to_send_says_sorry_when_the_user_is_at_fault(text, answer, wrong):
    assert ("道歉" in flaws(text, answer)) == wrong


def test_a_paragraph_that_is_all_quoted_is_kept():
    """让用户照抄的那句常写成单独一段引用：不能丢。"""
    text = "她气的是被晾着。\n\n怎么回：\n\n> 对不起，刚才没看手机。\n\n或者：\n\n> 我错了\n> 你说\n\n别解释。"
    assert say(text) == text
    assert say("> 你吃了吗\n\n吃了") == "> 你吃了吗\n吃了"    # 开头引用哪句话，跟着回答走


@pytest.mark.parametrize(("text", "answer", "wrong"), [
    ("挑 3 支口红，预算 200", "总价约 211 元，超预算 11 块", True), ("200 块以内挑三样", "一共 215，超了 15 元", True),
    ("挑 3 支口红，预算 200", "一共 180，没超预算", False), ("预算 200", "再加一支就超预算了，先买两支", False),
    ("预算 5 万", "| 某月子中心 | 6 万 | 超预算 |\n选便宜的那家，一共 4.5 万", False),
    ("预算 200", "别买那支，会超预算", False), ("随便挑 3 支", "超预算 11 块", False)])
def test_a_plan_over_the_budget_is_sent_back(text, answer, wrong):
    assert ("硬条件" in flaws(text, answer)) == wrong
