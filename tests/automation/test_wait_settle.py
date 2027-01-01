"""等一段字：页面停在别的结果上就提前回来；还在查、一直没变的照等。"""
from cyber_worker.automation.agent.wait_settle import Settle


def test_an_error_page_ends_the_wait_early():
    s = Settle(["查询", "查询中…"], 0.0)
    assert not s.gone_elsewhere(["查询", "查询中…"], 1.0)
    assert not s.gone_elsewhere(["查询", "系统繁忙，请稍后再试"], 2.0)
    assert not s.gone_elsewhere(["查询", "系统繁忙，请稍后再试"], 4.0)
    assert s.gone_elsewhere(["查询", "系统繁忙，请稍后再试"], 5.5) == "「系统繁忙，请稍后再试」"


def test_it_keeps_waiting_while_busy_or_unchanged():
    s = Settle(["聊天"], 0.0)
    assert not s.gone_elsewhere(["聊天"], 30.0)  # 一直没变：等的就是它变
    s.gone_elsewhere(["聊天", "正在上传"], 31.0)
    assert not s.gone_elsewhere(["聊天", "正在上传"], 60.0)
    s.gone_elsewhere(["聊天", "传好了"], 61.0)
    assert not s.gone_elsewhere(["聊天", "传好了"], 70.0, loading=True)


def test_a_greyed_button_that_opens_is_still_that_button():
    from cyber_worker.automation.agent.wait_settle import opened, pressable
    from cyber_worker.engine.planner.checks import PAY_WORD
    grey = "还没开始（灰的，按不了）"
    assert not pressable("e4", {"e4": grey, "e1": "报名"}) and pressable("e4", {"e4": "立即报名"})
    assert not pressable("报名", {"e4": "报名（灰的，按不了）"}) and not pressable("e4", {})
    assert opened(grey, "立即报名", PAY_WORD.search)
    assert not opened(grey, "立即支付", PAY_WORD.search)  # 付钱的一律交给用户
    assert not opened("报名", "删除", PAY_WORD.search) and not opened(grey, None, PAY_WORD.search)
