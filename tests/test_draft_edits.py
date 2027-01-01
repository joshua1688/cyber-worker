"""交差被退回以后只改几处：替换进原稿，别的字不动。"""
import pytest

from cyber_worker.engine import final_check
from cyber_worker.engine.planner import draft_edits
from cyber_worker.engine.planner.checks import check
from cyber_worker.engine.planner.conversation import update
from cyber_worker.engine.planner.prompt import describe
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools import PARAMS

DRAFT = "合计 **410 元**[2]，超 12 元。\n\n| 项目 | 金额 |\n|---|---|\n| 门票 | 12.5 |\n| 打车 | 30 |\n\n一共 410 元。"


def test_every_place_is_changed_and_the_rest_stays():
    got = draft_edits.apply(DRAFT, [{"old": "410", "new": "980"}])
    assert got == DRAFT.replace("410", "980")


def test_a_number_inside_a_longer_number_is_left_alone():
    assert draft_edits.apply(DRAFT, [{"old": "12", "new": "15"}]) == DRAFT.replace("超 12 元", "超 15 元")


def test_missing_stars_spaces_and_source_marks_still_match():
    assert draft_edits.apply(DRAFT, [{"old": "合计 410 元，超 12 元", "new": "合计 980 元"}]).startswith("合计 980 元。")


def test_a_removed_table_row_leaves_no_gap():
    assert "| 门票 | 12.5 |\n\n一共" in draft_edits.apply(DRAFT, [{"old": "| 打车 | 30 |", "new": ""}])


def test_text_that_is_not_in_the_draft_is_refused():
    with pytest.raises(Rejected, match="没有「住宿」"):
        draft_edits.apply(DRAFT, [{"old": "住宿", "new": "x"}])
    with pytest.raises(Rejected, match="old"):
        draft_edits.apply(DRAFT, [{"new": "x"}])


def finish(args, draft=""):
    return check({"think": "", "tool": "finish", "args": args}, Situation(task="算一下", done=("算：1",), draft=draft)).args


def test_finish_puts_the_edits_into_the_draft():
    assert finish({"edits": [{"old": "410", "new": "980"}]}, DRAFT)["result"] == DRAFT.replace("410", "980")
    assert finish({"edits": []}, DRAFT)["result"] == DRAFT  # 核对过没错：原样交
    assert finish({"result": "整篇新写的", "edits": []}, DRAFT)["result"] == "整篇新写的"
    assert finish({"result": "第一次交", "edits": []}) == {"result": "第一次交"}
    with pytest.raises(Rejected, match="完整的回答"):
        finish({"edits": [{"old": "a", "new": "b"}]})


def test_a_conflict_that_admits_both_can_be_true_is_dropped():
    row = {"a": "2048 年 63 岁退休", "b": "1985 年生"}
    answer = "你 1985 年生，2048 年 63 岁退休"
    def kept(why):
        return final_check._proved({"conflicts": [{**row, "why": why}]}, "", answer, True, "").conflicts
    assert kept("应该是 62 岁") and not kept("是 63 周岁，但没过生日时是 62，严格意义上存在模糊")


def test_a_task_that_asks_for_sources_is_told_to_look_first():
    from cyber_worker.engine.planner.prompt import describe
    s = Situation(task="帮我给孩子起 10 个名字，每个写出处")
    assert "直接 web_search" in describe(s).splitlines()[-1]
    assert "直接 web_search" not in describe(Situation(task="起 10 个名字"))


def test_the_list_of_videos_sits_in_the_part_that_is_cached():
    """分析过的视频难得变：放在固定的系统提示里、人格和记忆前面，不跟着每件事重读。"""
    from cyber_worker.engine.planner.conversation import static_system
    from cyber_worker.engine.planner.prompt import describe
    s = Situation(task="今晚吃什么", videos=("家常红烧肉：教做菜",), recent_video="家常红烧肉", memory=("爱吃辣",))
    fixed = static_system(s)
    assert fixed.index("家常红烧肉：教做菜") < fixed.index("爱吃辣")
    assert "家常红烧肉：教做菜" not in describe(s) and "刚才在聊的视频：家常红烧肉" in describe(s)


def test_a_returned_answer_ends_with_how_to_change_only_a_few_places():
    before = Situation(task="查一下", done=("搜了",))
    after = Situation(task="查一下", done=("搜了", "退回"), draft="原稿")
    assert "只写 edits" in update(before, after).splitlines()[-1]
    assert "只写 edits" not in update(before, before)
    assert next(iter(PARAMS["finish"][0])) == "edits"


def test_a_task_that_needs_sources_searches_first_without_thinking():
    from cyber_worker.engine.planner import thinks_first
    asked = Situation(task="起 10 个名字，每个说清出处")
    assert not thinks_first(asked)
    assert thinks_first(Situation(task=asked.task, done=("搜索「名字」：2 条",)))
    assert thinks_first(Situation(task="给我讲个故事"))


def test_words_carried_over_from_the_chat_do_not_count_as_begun():
    from cyber_worker.automation.agent.loop import KEPT_NOTE
    from cyber_worker.engine.planner import READ_AS, SAID_FIRST, thinks_first
    carried = Situation(task="起 10 个名字，每个说清出处", done=(KEPT_NOTE, READ_AS + "起名", SAID_FIRST + "「我想想」"))
    assert not thinks_first(carried)
    assert "直接 web_search" in describe(carried)


def test_finishing_with_nothing_after_a_return_hands_in_the_draft():
    assert finish({"sure": True}, DRAFT)["result"] == DRAFT


def test_an_edit_copied_from_an_older_draft_is_told_what_the_line_says_now():
    now = "1. **新年贺词**（第1名）\n主席发表二〇二七年新年贺词，回顾今年经济、油价物价稳定[13]。\n\n" \
          "2. **股市收官**\n三大股指全线收涨"
    with pytest.raises(Rejected, match="油价物价稳定"):
        draft_edits.apply(now, [{"old": "国家主席发表二〇二七年新年贺词，全文公布，还举行了茶话会", "new": "x"}])
    with pytest.raises(Rejected, match="一字不差"):
        draft_edits.apply(now, [{"old": "香蕉苹果梨子", "new": "x"}])
