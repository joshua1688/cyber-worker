"""写好的回答不该白白退回：误伤的几条规矩、退回以后只改几处、换着说法反复搜。"""
import pytest

from cyber_worker.engine.planner import Rejected, Situation, check, draft_edits, plan
from cyber_worker.engine.planner.tools.web import rehashed

LONG = "先看第一眼：名字、学历、经验都在。\n" + (
    "- 原句「负责打针」删了，改成写明每天多少人。接下来要写数字。\n" * 12) + "照着抄就能用。"


def finish(result, **kw):
    return check({"tool": "finish", "args": {"result": result}}, Situation(**kw))


def test_a_long_piece_that_talks_about_changes_is_not_a_claim():
    assert finish(LONG, task="帮我改简历，一句句改好").tool == "finish"
    with pytest.raises(Rejected, match="什么都还没做"):
        finish("那条定时已经删了。", task="把那条定时删掉")


def test_red_words_on_a_page_are_not_an_error():
    assert finish("第一名是它", task="看热搜", done=("滚动 down（新出现：1（红字））",)).tool == "finish"
    with pytest.raises(Rejected, match="红字"):
        finish("提交好了", task="提交", done=("点击 e1（提交）（一闪就没了：「请求失败」（红字））",))


def test_an_edit_copied_a_little_wrong_still_lands_and_a_lost_one_is_skipped():
    draft = "**3. 甲大学 · 软件工程（杭州）**\n- 位次 34986\n- 学费一年五万，家里要先算好账\n"
    got = draft_edits.apply(draft, [{"old": "学费一年五万，家里需要先算好账", "new": "学费高"},
                                   {"old": "早就换掉的那句话，找不到了", "new": "x"}])
    assert "- 学费高\n" in got and "34986" in got
    with pytest.raises(Rejected, match="原稿里没有"):
        draft_edits.apply(draft, [{"old": "位次 34988 名，比你的要靠前", "new": "x"}])


def test_a_long_answer_sent_back_by_a_rule_can_be_fixed_in_place():
    written = LONG.replace("照着抄就能用。", "剩下的稍后再发给你")
    left = [("finish", {"result": written}), ("finish", {"edits": [{"old": "剩下的稍后再发给你", "new": "就这些。"}]})]

    class Model:
        def chat_tool(self, messages, tools, **kw):
            return left.pop(0)
    got = plan(Model(), Situation(task="写一份说明"))
    assert got is not None and got.args["result"].endswith("就这些。") and "负责打针" in got.args["result"]


def test_the_same_words_in_another_order_are_pointed_out():
    done = ["搜索「三顿半咖啡 24颗 价格 淘宝 京东」：9 条", "搜索「三顿半超即溶咖啡 24颗 多少钱 2026」：8 条"]
    assert rehashed(["三顿半 24颗 多少钱 京东 淘宝"], done) and not rehashed(["三顿半 24颗 多少钱"], done[:1])
    games = ["搜索「NBA 2026年12月27日 赛程」：3 条", "搜索「英超 12月27日 对阵」：4 条"]
    assert not rehashed(["CBA 2026年12月27日 赛程", "乒超 2026年12月27日 赛程"], games)
