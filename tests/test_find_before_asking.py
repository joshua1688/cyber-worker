"""问用户东西放在哪之前，先自己找一遍。"""
import pytest

from cyber_worker.engine.planner.checks import check
from cyber_worker.engine.planner.situation import Rejected, Situation


def ask(question, *done):
    raw = {"think": "", "tool": "ask_user", "goal": "查体检", "task_title": "查体检", "strategy": "找",
           "args": {"question": question}}
    return check(raw, Situation(task="公司发过一封体检安排的邮件，哪天去", done=done))


def test_where_a_file_is_kept_is_asked_only_after_a_search():
    for question in ("体检邮件在哪个邮箱里？", "你的邮箱在哪个程序里？我去翻那封体检邮件", "那份合同放在哪里了？"):
        with pytest.raises(Rejected, match="先自己找一遍"):
            ask(question)
        assert ask(question, "找文件「体检」：没有。").tool == "ask_user"
    assert ask("两份合同要看哪个版本？").tool == "ask_user"


def test_something_the_user_has_is_looked_for_before_he_is_asked_to_send_it():
    raw = {"think": "", "tool": "ask_user", "goal": "选卡", "task_title": "选卡", "strategy": "看",
           "args": {"question": "照片没收到啊，发过来我才能帮你算"}}
    task = "健身房价目表我拍了张照片，办哪种最划算"
    with pytest.raises(Rejected, match="kind: 图片"):
        check(raw, Situation(task=task, done=()))
    assert check(raw, Situation(task=task, done=("找文件「图片」：没有。",))).tool == "ask_user"
    other = {**raw, "args": {"question": "税号没看到，你发我一下？"}}
    assert check(other, Situation(task="照这个订单开发票", done=())).tool == "ask_user"


def test_giving_up_empty_handed_is_not_an_answer_either():
    raw = {"think": "", "tool": "finish", "goal": "选卡", "task_title": "选卡", "strategy": "看",
           "args": {"result": "照片没发过来，我这边看不到 📷 你点加号把那张价目表拖进来，我帮你算"}}
    task = "健身房价目表我拍了张照片，办哪种最划算"
    with pytest.raises(Rejected, match="kind: 图片"):
        check(raw, Situation(task=task, done=()))
    assert check(raw, Situation(task=task, done=("找文件「图片」：没有。",))).tool == "finish"
