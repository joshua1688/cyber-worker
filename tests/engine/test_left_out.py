"""回答里承认手上的材料缺一样：回去看，不反问用户。"""
import pytest

from cyber_worker.engine.voice import left_out


@pytest.mark.parametrize("answer", [
    "C 是几楼？之前没提楼层，你补一下我帮你算", "表里没有写保修多久", "刚才那份里没列价格，你告诉我一下",
])
def test_a_reply_that_admits_a_gap_is_noticed(answer):
    assert left_out.admits(answer)


@pytest.mark.parametrize("answer", [
    "你之前没说预算，大概多少？", "没写带过几个人，等于没说", "照片没发过来，我这边看不到", "云雀 9 最合适，2499 元",
])
def test_what_only_the_user_knows_is_still_asked(answer):
    assert not left_out.admits(answer)


def test_changed_terms_send_the_pick_back_to_the_source():
    last = "A 小区 4200、58 平、25 分钟；D 小区 4400、66 平、38 分钟。推荐 A"
    assert left_out.picks_again("要是没有电梯也行，但楼层不超过 6 楼呢", [last])
    assert not left_out.picks_again("要是没有电梯也行呢", ["那就看你怕不怕爬楼"])  # 上一份没照着材料挑
    assert left_out.picks_again("通勤最短的是哪个", [last])  # 落选的里面可能有更短的
    assert left_out.picks_again("那个不算的话，平均多少", [last])
    assert left_out.picks_again("去掉小张，剩下的平均多少", [last])
    assert left_out.picks_again("民宿那笔小张只住了一半，她出半份，重新算", [last])
    assert left_out.picks_again("油费改成 300，再算一遍", [last])
    assert not left_out.picks_again("重新算了一卦，说我今年发财", [last])
    assert not left_out.picks_again("A 小区离地铁近吗", [last])
    assert not left_out.picks_again("世界上最高的山是哪座", [last])
    assert not left_out.picks_again("最近怎么样", [last])
