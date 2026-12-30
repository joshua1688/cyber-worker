"""交差前对着用户的要求核对：引的字对不上的不算，短的小事不问模型。"""
import json

from cyber_worker.automation.agent.shown_cards import cards_text
from cyber_worker.engine.final_check import review, weekdays_right
from cyber_worker.engine.ports.llm import LLMUnavailable

SAID = "帮我整理家长群里的作业和要交的东西，写清楚谁发的、什么时候截止，再列出集合时间"
ANSWER = "作业一共 3 项，语文背诵今天早上检查。" + "要交的有研学回执和 85 元。" * 12 + (
    "你是女生，路上小心。最低按 15 年算，2035 年要 18 年。")


class FakeLLM:
    def __init__(self, raw):
        self.raw, self.asks = raw, []

    def chat(self, messages, **kw):
        self.asks.append(messages[-1].content)
        if isinstance(self.raw, Exception):
            raise self.raw
        return json.dumps(self.raw, ensure_ascii=False)


def test_only_findings_quoted_word_for_word_are_kept():
    llm = FakeLLM({"missing": [{"ask": "列出集合时间", "why": "没写几点集合"}, {"ask": "附上照片", "why": "没有照片"}],
                   "conflicts": [{"a": "最低按 15 年算", "b": "2035 年要 18 年", "why": "应按 18 年"},
                                 {"a": "没写过的话", "b": "2035 年要 18 年", "why": "乱说"}],
                   "strangers": [{"quote": "你是女生"}, {"quote": "你是男生"}], "unsure": [{"quote": "85 元"}]})
    got = review(llm, SAID, ANSWER, looked=True)
    assert got.missing == (("列出集合时间", "没写几点集合"),) and len(got.conflicts) == 1
    assert got.strangers == ("你是女生",) and got.unsure == ()  # 查过资料的，出处另外核对
    assert "没写几点集合" in got.told() and "你是女生" in got.told()
    assert review(llm, SAID, ANSWER, looked=True, known="你是女生").strangers == ()  # 记着的用户情况可以用
    assert review(llm, SAID, ANSWER, looked=False).unsure == ("85 元",)


def test_small_matters_and_a_silent_model_pass():
    llm = FakeLLM({"missing": [{"ask": "几点", "why": "没说"}]})
    assert not review(llm, "几点了", "三点", looked=False) and not llm.asks
    assert not review(FakeLLM(LLMUnavailable("连不上")), SAID, ANSWER, looked=False)
    assert not review(None, SAID, ANSWER, looked=False) and not review(FakeLLM({"missing": "乱写"}), SAID, ANSWER, looked=True)


def test_card_words_are_checked_with_the_answer():
    cards = [{"kind": "show", "view": "blocks", "blocks": [{"type": "section", "title": "作业", "blocks": [
        {"type": "table", "columns": ["科目", "截止"], "rows": [["语文", "今天"]]}]}]}, {"kind": "file", "name": "x"}]
    text = cards_text(cards)
    assert "作业" in text and "| 语文 | 今天 |" in text and "| 科目 | 截止 |" in text and "table" not in text


def test_figures_written_for_the_program_never_reach_the_user():
    from cyber_worker.engine.chat import without_fields
    assert without_fields("一共 33 元。\nsums: [, , ]\n祝好") == "一共 33 元。\n祝好"
    assert without_fields("`sums`：[[8, 15], 23]") == "" and without_fields("consumes: 3") == "consumes: 3"


def test_a_right_weekday_is_not_sent_back_whatever_the_model_says():
    import datetime
    today = datetime.date(2026, 12, 26)
    answer = ANSWER + "出发是 12月27日（周日）下午。"
    wrong = {"conflicts": [{"a": "12月27日", "b": "周日", "why": "2023年12月27日是周三，日期与星期不匹配"},
                           {"a": "最低按 15 年算", "b": "2035 年要 18 年", "why": "应按 18 年"}]}
    llm = FakeLLM(wrong)
    assert [c[2] for c in review(llm, SAID, answer, looked=True, today=today).conflicts] == ["应按 18 年"]
    assert "2026 年 12 月 26 日星期六" in str(llm.asks[0])
    late = ANSWER + "出发是 12月27日（周一）下午。"                              # 真写错的照样退回
    wrong["conflicts"][0]["b"] = "周一"
    assert len(review(FakeLLM(wrong), SAID, late, looked=True, today=today).conflicts) == 2
    assert weekdays_right("1月2日周六", today) and not weekdays_right("2025年12月27日 星期日", today)


def test_whether_sources_are_marked_is_left_to_the_program():
    said = SAID + "，每条写出处"
    rows = {"missing": [{"ask": "每条写出处", "why": "没有可验证的来源"}, {"ask": "列出集合时间", "why": "没写"}]}
    assert review(FakeLLM(rows), said, ANSWER, looked=True).missing == (("列出集合时间", "没写"),)
    assert len(review(FakeLLM(rows), said, ANSWER, looked=False).missing) == 2


def test_a_sum_the_program_found_right_is_not_a_conflict():
    answer = ANSWER + "门票 85×2=170 元，也就是 170 元上下。"
    row = {"conflicts": [{"a": "门票 85×2=170 元", "b": "170 元上下", "why": "应该是 175"}]}
    assert not review(FakeLLM(row), SAID, answer, looked=True).conflicts


def test_what_was_looked_up_is_not_overruled_from_memory():
    """「某队不可能参加这个联赛」是模型记的旧事：查过的不退回；没查过的照旧提醒。"""
    llm = FakeLLM({"conflicts": [{"a": "最低按 15 年算", "b": "2035 年要 18 年", "why": "这个队不可能参加，通常在 12 月中旬"}]})
    assert review(llm, SAID, ANSWER, looked=True).conflicts == ()
    assert len(review(llm, SAID, ANSWER, looked=False).conflicts) == 1


def test_a_right_date_in_the_quote_is_not_sent_back_though_another_is_wrong():
    import datetime
    today = datetime.date(2026, 12, 27)
    answer = ANSWER + "春节 2027年2月5日（周五）放假。元旦 1月1日（周六）放假。"
    llm = FakeLLM({"conflicts": [{"a": "2027年2月5日（周五）", "b": "放假", "why": "2027年2月5日是星期四"},
                                 {"a": "1月1日（周六）", "b": "放假", "why": "1月1日是星期五"}]})
    assert [c[0] for c in review(llm, SAID, answer, looked=True, today=today).conflicts] == ["1月1日（周六）"]


def test_picks_the_user_never_wants_are_sent_back():
    from cyber_worker.engine.taste import Taste
    likes = Taste(likes=("科技",), skips=("八卦",), people=("张三",))
    row = {"mode": "让助手挑", "unwanted": [{"quote": "某明星官宣离婚", "kind": "八卦"}, {"quote": "没写过的话", "kind": "八卦"},
                        {"quote": "新显卡跑分", "kind": "科技"}]}
    answer = "某明星官宣离婚，闹得很大。新显卡跑分翻倍。" + "这一条讲的是新机器拆开以后的样子。" * 12
    got = review(FakeLLM(row), "随便刷刷", answer, looked=True, likes=likes)  # 话短也核对
    assert got.unwanted == (("某明星官宣离婚", "八卦"),) and "某明星官宣离婚" in got.told()
    assert not review(FakeLLM(row), "看看今天有什么八卦", answer, looked=True, likes=likes)  # 点名要的不拦
    assert not review(FakeLLM({**row, "mode": "要全部"}), "大家都发了什么", answer, looked=True, likes=likes)
    llm = FakeLLM(row)
    assert not review(llm, "随便刷刷", answer, looked=False, likes=likes) and not llm.asks  # 没看过东西：不是在浏览
    assert not review(llm, "随便刷刷", answer, looked=True, likes=Taste(likes=("科技",))) and not llm.asks


def test_a_reason_that_admits_no_conflict_is_dropped():
    llm = FakeLLM({"conflicts": [{"a": "最低按 15 年算", "b": "2035 年要 18 年", "why": "计算正确，此处为误判，实际无冲突"}]})
    assert not review(llm, SAID, ANSWER, looked=True)


def test_absence_needs_a_source_that_says_so():
    answer = ANSWER + "今天英超没有比赛。瑜伽裤没查到价格。"
    llm = FakeLLM({"absent": [{"quote": "今天英超没有比赛"}, {"quote": "瑜伽裤没查到价格"}]})
    assert review(llm, SAID, answer, looked=True, read=("英超最新消息：森林拉开差距",)).absent == ("今天英超没有比赛",)
    assert not review(llm, SAID, answer, looked=True, read=("圣诞期间英超今天没有比赛，明天再踢",))
    assert not review(llm, SAID, answer, looked=True)  # 没有网上的原文可对：不挑


def test_a_listed_item_must_be_said_to_have_what_was_asked_for():
    said = "上网查几款现在卖的头戴式降噪耳机，写出价格和一句优点，再写出处"
    answer = ANSWER + "5. JBL T450BT，1179 元。6. 索尼 WH-CH720N，500 元。"
    llm = FakeLLM({"unmet": [{"item": "JBL T450BT", "need": "降噪"}, {"item": "索尼 WH-CH720N", "need": "降噪"},
                             {"item": "JBL T450BT", "need": "防水"}]})
    read = ("JBL T450BT 无线蓝牙头戴式耳机 1179 元。" + "别的介绍" * 60 + "索尼WH-CH720N 主动降噪，192 克",)
    got = review(llm, said, answer, looked=True, read=read)
    assert got.unmet == (("JBL T450BT", "降噪"),) and "没写它有「降噪」" in got.told()
