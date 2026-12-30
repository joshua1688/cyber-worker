"""整页读全了、没动过，原样再读就拦下；动过手、没读到头、接着往下读照常。"""
from cyber_worker.automation.agent.guards.rereads import NOTE, Rereads
from cyber_worker.automation.agent.timebound import end_marker
from cyber_worker.automation.agent.tools.read import range_report

READ = {"direction": "down", "since": "今天"}


def test_a_page_read_to_the_bottom_is_not_read_again():
    r = Rereads()
    assert not r.hold("read_all", READ, [])
    done = ["按范围读：整页都读全了", "提醒：很久了"]
    assert r.hold("read_all", READ, done) == NOTE
    assert r.hold("read_all", {"since": "今天"}, done) == NOTE  # 往下读是默认的，写不写一样
    assert not r.hold("read_all", {**READ, "sort": "最新"}, done)  # 换了读法


def test_it_may_be_read_again_after_acting_or_when_it_was_cut_short():
    r = Rereads()
    r.hold("read_all", {}, [])
    assert not r.hold("click", {"target": "e1"}, ["滚动读全部（到头了）"])
    assert not r.hold("read_all", {}, ["点击 e1"])
    assert not r.hold("read_all", {}, ["滚动读（读够了 5 条就停了）"])
    assert not r.hold("read_all", {"more": True}, ["滚动读全部（到头了）"])


def test_the_bottom_of_an_undated_page_counts_as_read_through():
    stop = end_marker(None, "今天")
    told = range_report(["首页", "热搜一", "版权"], None, stop, True, False, 0, bottom=True)
    assert "读全了" in told and "没读全" not in told
    assert "没读全" in range_report(["首页"], None, stop, True, False, 0)
    assert "没读全" in range_report(["首页"], None, stop, True, False, 1, bottom=True)  # 中间断过：不能说读全
