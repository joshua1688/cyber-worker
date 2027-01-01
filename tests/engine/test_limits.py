"""用户给的上限：读得出来，合计超了、某一项超了没说都抓得到（engine/voice/limits）。"""
from cyber_worker.engine.voice.budget import hint, over_budget
from cyber_worker.engine.voice.limits import limits, silent_over, total_over


def test_limits_are_read_with_their_units():
    assert [(x.kind, x.most) for x in limits("预算 5 万")] == [("钱", 50000)]
    assert [(x.side, x.most) for x in limits("柜子的位置宽 60 深 55 厘米")] == [("宽", 600), ("深", 550)]
    assert [x.most for x in limits("30 分钟以内能做好")] == [30] and [x.most for x in limits("行李别超过 7 公斤")] == [7000]
    assert not limits("耳机按 500 以下、500 到 1500、1500 以上分三档") and not limits("身高 178 厘米，体重 72 公斤")


def test_the_first_total_has_to_fit():
    ask = "挑三样，预算 500"
    assert "777" in total_over(ask, "合计\n\n399 + 179 + 199 = **¥777**，超了 277。\n换便宜的：合计 499 元")
    assert "517" in over_budget(ask, "合计约 517 元，基本卡住 500 预算")
    for fits in ("合计约 499 元", "合计 480–520 元", "便宜那套合计 450 元\n贵的那套合计 700 元", "每月合计 900 元"):
        assert not total_over(ask, fits), fits
    each = "4 个人，每人 200"
    assert not total_over(each, "合计 670–790 元") and total_over(each, "合计 900 元") and total_over(each, "每人合计 230 元")


def test_a_thing_over_the_limit_has_to_say_so():
    ask = "放柜子的位置深 55 厘米，预算 5000 以内"
    assert silent_over(ask, "- 深度：约 599mm，能塞进去")
    for fine in ("- 深度：599mm（超了 4.9cm）", "- 深度：540mm", "- 深度：599mm\n- 备注：塞不进你的柜子",
                 "如果深度有 60cm 就能放"):
        assert not silent_over(ask, fine), fine


def test_the_limit_is_told_before_writing():
    assert "450 元左右" in hint("挑三样，预算 500") and "深 55 厘米" in hint("位置深 55 厘米") and not hint("今天天气")
