"""交差被退回以后：正文不能丢；照用户的话写的东西不核对「读没读到过」。"""

from types import SimpleNamespace as NS

from cyber_worker.automation.agent.guards.finish import lost_body, nothing_read
from cyber_worker.automation.agent.tools.workflows import missing_page
from cyber_worker.engine import planner


def test_a_second_answer_that_only_explains_has_lost_the_body():
    body = "她对你有好感。" * 60
    assert lost_body("6.5 是我自己打的分，不是读来的。", body)
    assert not lost_body(body[:-20], body)
    assert not lost_body("好了", "做完了，一共三条")  # 本来就短
    assert not lost_body("三笔结清。", body + "\n等等，不对，差了 104，再算一遍。")  # 删的是自言自语


def test_an_answer_written_from_your_words_read_nothing():
    run = NS(steps=[])
    assert nothing_read(run, (), {}, ["聊天时读懂的意思：分析聊天"])
    assert not nothing_read(run, (), {}, [f"搜索：{planner.DATA_OPEN}……"])
    assert not nothing_read(run, (("e1", "热搜"),), {}, [])


def test_a_404_page_is_told_apart_from_a_slow_one():
    url = "https://www.bilibili.com/popular/all"
    def net(status):
        return NS(running=True, since=lambda t: [NS(kind="document", url=url, status=status)])
    assert "404" in missing_page(net(404), url, 0)
    assert missing_page(net(200), url, 0) == ""
    assert missing_page(None, url, 0) == ""


def test_a_phone_number_seen_on_screen_is_masked_unless_asked_for():
    from cyber_worker.engine.shown import mask_phones
    assert mask_phones("微信没登录（手机号 186 0000 2892）", "分享到朋友圈") == "微信没登录（手机号 186••••2892）"
    assert mask_phones("店里电话 13800000000", "查一下这家店的电话") == "店里电话 13800000000"
    assert mask_phones("给 13800000000 发了", "给 13800000000 发短信") == "给 13800000000 发了"
    assert mask_phones("单号 9138000000001", "查快递") == "单号 9138000000001"


def test_a_transcript_on_one_long_line_can_be_read_whole(tmp_path):
    from cyber_worker.automation.agent.tools.local_files import page_of
    f = tmp_path / "transcript.md"
    f.write_text("# 标题\n" + "话" * 9000 + "最后一句", encoding="utf-8")
    assert "最后一句" in page_of(f)


def test_no_more_messages_is_not_claimed_when_an_end_was_not_reached():
    """「就这两条」「没有别的评论了」：最近一次按范围读没看到边界就退回；读全了、照实说没看到那头的不管。"""
    from cyber_worker.automation.agent.guards.finish import no_more_unproved
    short = ["截长图按范围读（「比「七天」早的」）：读了 2 条。没读全：开头那头没看到边界"]
    whole = ["截长图按范围读（「比「昨天」早的」）：读了 2 条，两头都看到了，读全了"]
    assert "没看到边界" in no_more_unproved("最近七天就这两条消息，再往前没有了", short)
    assert no_more_unproved("一共 3 条，没有别的评论了", short)
    assert not no_more_unproved("读到 2 条，再往前那段没看到", short)
    assert not no_more_unproved("就这两条消息", whole) and not no_more_unproved("就这两条消息", [*short, *whole])


def test_an_answer_that_needs_evidence_is_looked_up():
    """用户要出处，一样没查就交差：退回一次去查。没要凭据的照常直接写。"""
    from live_fakes import D, agent_runner, wait_end
    cases = (("喝红酒软化血管靠谱吗，给我个依据", True), ("打坐能治失眠吗，要有出处的", True), ("写句生日祝福给我奶奶", False))
    for ask, back in cases:
        r, _, _, asked = agent_runner([D("finish", result="有研究说可以"), D("finish", result="没查到可靠的说法")])
        r.start(ask)
        st = wait_end(r)
        assert (st["note"] == "没查到可靠的说法") is back
        assert any("web_search" in x for x in asked[-1]["done"]) is back


def test_a_page_left_open_is_not_looking_things_up():
    from cyber_worker.automation.agent.guards.finish import nothing_looked_up
    from cyber_worker.engine.cite import Sources
    run = NS(steps=[], sources=Sources())
    assert nothing_looked_up(run, ["聊天时读懂的意思：起名"])
    run.sources.add("名字", "https://a.cn/1", "字")
    assert not nothing_looked_up(run, [])


def test_a_phone_number_left_over_from_another_chat_is_not_read_in_this_one():
    """上一件事里别家的电话，不能在这件查过网的事里安到新的单位头上。"""
    from cyber_worker.automation.agent.guards.finish import unread_numbers
    from cyber_worker.engine.cite import Sources
    sources = Sources()
    sources.add("录取线", "https://a.cn/1", "最低 543 分")
    c = NS(run=NS(text="查录取线", sources=sources, steps=[]), seen=(("[1]", "最低 543 分"),),
           task=NS(viewed={}, done=["搜索：录取线"], steers=[]))
    rt = NS(_history=[("选学校", "西湖区咨询电话 0571-89511751")], _video_facts=lambda: [])
    assert unread_numbers(rt, c, "最低 543 分，打教育局电话 0571-89511751 问") == ["89511751"]
    c.run.sources = Sources()  # 没查网、接着上一件聊：照用
    assert unread_numbers(rt, c, "电话是 0571-89511751") == []


def test_only_an_answer_that_passed_the_checks_is_polished():
    """被退回重写的那份不润色：白问一次，还会把这件事的缓存挤走。"""
    from live_fakes import D, FakeDriver, agent_runner, wait_end
    polished = []

    def polish(text):
        polished.append(text)
        return f"{text}呀"
    first, second = D("finish", result="一共 4371 个"), D("finish", result="没查到有多少个")
    first.refine = second.refine = polish
    r, *_ = agent_runner([D("open", target="记事本"), first, second], FakeDriver())
    r.start("数一数有多少个")
    assert wait_end(r)["result"] == "没查到有多少个呀" and polished == ["没查到有多少个"]


def test_figures_from_the_calculator_count_as_known():
    from cyber_worker.automation.agent.tools.control import worked_out
    got = worked_out(["搜索：1500", "算好了：\n基础：8537*0.15 = 1280.55\n合计：基础+525 = 1805.55", "算：1+1 = 2"]).split()
    assert {"1280.55", "1281", "1806", "2"} <= set(got) and "1500" not in got
