"""分摊费用：每人差多少、谁给谁，由程序算。"""
import pytest
from live_fakes import D, FakeDriver, agent_runner, wait_end

from cyber_worker.engine.expense_split import balances, report
from cyber_worker.engine.voice.settlement import wrong

ALL = "小岑、阿满、老邓、闻溪"
TRIP = [{"payer": "小岑", "amount": "960", "for": ALL}, {"payer": "阿满", "amount": "312", "for": "小岑、阿满、老邓"},
        {"payer": "老邓", "amount": "240 元", "for": ALL}, {"payer": "闻溪", "amount": "66", "for": "阿满，闻溪"},
        {"payer": "小岑", "amount": "-160", "for": ALL}]


def test_who_pays_whom():
    said = report(TRIP)
    assert "小岑：应付 364.00，实付 800.00，多付 436.00，该收钱" in said
    assert all(x in said for x in ("闻溪 给 小岑 227.00", "老邓 给 小岑 124.00", "阿满 给 小岑 85.00", "3 笔"))


def test_unequal_shares():
    half = [{**TRIP[0], "for": "小岑、阿满、老邓、闻溪*0.5"}, *TRIP[1:]]
    due = {p: round(d, 2) for p, (d, _) in balances(half).items()}
    assert due == {"小岑": 398.29, "阿满": 431.29, "老邓": 398.29, "闻溪": 190.14}


def test_names_separated_by_spaces():
    each = balances([{"payer": "阿东", "amount": "90", "for": "阿东 小美*2 大刘 *3"}])
    assert list(each.values()) == [(15, 90), (30, 0), (45, 0)]


def test_the_odd_cent_is_settled_too():
    said = report([{"payer": "甲", "amount": "100", "for": "甲、乙、丙"}])
    assert "乙 给 甲 33.33" in said and "丙 给 甲 33.33" in said and "多付 66.66" in said


@pytest.mark.parametrize("items", [None, [], [{"payer": "甲", "amount": "很多", "for": "乙"}], [{"payer": "甲", "amount": "3"}],
                                   [{"amount": "3", "for": "乙"}],
                                   [{"payer": "晚饭", "amount": "3", "for": "乙"},
                                    {"payer": "门票", "amount": "4", "for": "甲、乙"}]])
def test_a_line_that_cannot_be_split_says_how_to_write_it(items):
    with pytest.raises(ValueError, match="掏钱的人"):
        report(items)


def test_the_tool_hands_the_result_back():
    r, _, _, asked = agent_runner([D("calc", bills=TRIP), D("finish", result="好了")], FakeDriver())
    r.start("这趟旅行四个人怎么结清")
    wait_end(r)
    assert any(x.startswith("分好了") and "闻溪 给 小岑 227.00" in x for x in asked[1]["done"])


def test_gaps_that_do_not_cancel_out_are_sent_back():
    text = "小岑多付 436，阿满少付 19，老邓少付 124，闻溪少付 127\n"
    assert "加起来差 166" in wrong(text + "小岑 → 阿满：19\n小岑 → 老邓：124\n小岑 → 闻溪：7")
    assert wrong(text + "小岑 → 阿满：19") == ""  # 只说了其中两个人：看不全，不管
