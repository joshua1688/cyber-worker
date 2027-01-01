"""写好的回答不该白白退回：误伤的几条规矩、退回以后只改几处、换着说法反复搜。"""
import pytest

from cyber_worker.engine.planner import Rejected, Situation, check, draft_edits, plan
from cyber_worker.engine.planner.tools.screen import red_alert
from cyber_worker.engine.planner.tools.web import rehashed

LONG = "先看第一眼：名字、学历、经验都在。\n" + (
    "- 原句「负责打针」删了，改成写明每天多少人。接下来要写数字。\n" * 12) + "照着抄就能用。"


def finish(result, **kw):
    return check({"tool": "finish", "args": {"result": result}}, Situation(**kw))


def test_a_long_piece_that_talks_about_changes_is_not_a_claim():
    assert finish(LONG, task="帮我改简历，一句句改好").tool == "finish"
    with pytest.raises(Rejected, match="什么都还没做"):
        finish("那条定时已经删了。", task="把那条定时删掉")


def test_saying_a_file_is_saved_needs_a_step_that_saved_it():
    ask = "写张请假条，存成 Word 文档放到桌面"
    for done in ((), ("读了「/Users/a/模板.txt」第 1–3 行",)):
        with pytest.raises(Rejected, match="save_file"):
            finish("写好了，存到桌面了 🫡\n\n请假条……", task=ask, done=done)
    assert finish("写好了，存到桌面了", task=ask, done=("存好了：/Users/a/Desktop/请假条.docx",)).tool == "finish"
    assert finish("Claude Code 存到桌面了", task=ask, done=("Claude Code 干完了（27 秒）",)).tool == "finish"
    assert finish("微信的图默认存到「下载」文件夹了，去那里找", task="微信里的图片在哪找").tool == "finish"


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


@pytest.mark.parametrize(("line", "bad"), [
    ("点击 e1（提交预约）（新出现：预约成功：2027-02-16 18:30（红字））", False),
    ("点击 e1（保存）（新出现：已保存（红字））", False),
    ("点击 e1（加一件）（新出现：¥58.00（红字）、合计 89 元（红字））", False),
    ("点击 e1（报名）（新出现：名额已满（红字））", True),
    ("点击 e1（提交）（新出现：已保存（红字）、手机号不对（红字））", True),
])
def test_red_text_is_judged_by_what_it_says(line, bad):
    assert red_alert(line) is bad


def test_saved_in_red_and_written_on_a_page_count_as_done():
    assert not red_alert("点击 e3（保存）（新出现：保存了 4 个（红字））")
    assert red_alert("点击 e3（保存）（新出现：保存了草稿，但提交失败（红字））")
    done = ("点击 e1（输入框） 输入 乐乐（新出现：乐乐）", "点击 e3（保存）（新出现：保存了 4 个）")
    assert finish("4 个孩子都登记好了", task="登记一下今天的晨检", done=done).tool == "finish"


def test_a_forgotten_path_is_taken_from_what_the_user_said():
    said = "/Users/me/文档/账.csv 是今年的账，和 ~/下载/旧账.xlsx 比一比"
    ask = {"tool": "read_file", "args": {}}
    assert check(ask, Situation(task=said)).args["paths"] == ["/Users/me/文档/账.csv", "~/下载/旧账.xlsx"]
    assert check(ask, Situation(task="看看 /Users/me/账.csv")).args["path"] == "/Users/me/账.csv"
