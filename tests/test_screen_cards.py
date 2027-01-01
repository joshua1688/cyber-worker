"""滚着看过的一列卡片：一条一行，半截露出来的补全，换了画面从头记。"""
from __future__ import annotations

from cyber_worker.automation import table_query
from cyber_worker.automation.agent import screen_table
from cyber_worker.automation.agent.screen_cards import WHOLE, ScreenCards

AREAS, STATES = ("园区", "吴中"), ("9成新", "7成新")


def card(i: int) -> list[tuple[str, str]]:
    sold = [(f"s{i}", "已卖出")] if i % 5 == 0 else []
    return [(f"t{i}", f"座椅{i}"), (f"m{i}", f"{AREAS[i % 2]} · {STATES[i % 3 > 0]}"), *sold, (f"p{i}", f"¥{100 + i}")]


def screen(first: int, last: int, cut: int = 0):
    """第 first 到 last 条；cut：第一条上面被切掉几段。"""
    seen = [("nav", "首页"), *(x for i in range(first, last) for x in card(i))]
    groups = {r: i for i in range(first, last) for r, _ in card(i)} | {"nav": 999}
    return seen[:1] + seen[1 + cut:], groups


def test_cards_are_kept_whole_across_screens_and_can_be_filtered(tmp_path):
    c = ScreenCards()
    c.look(*screen(0, 12))
    c.look(*screen(11, 24, cut=2), "滚动 down", True)
    c.add(*screen(22, 40))
    head, rows = c.table()
    assert head == [WHOLE, "价格"] and len(rows) == 40
    assert rows[11] == ["座椅11 | 吴中 · 7成新 | ¥111", "111"]
    assert "40 条" in c.note()
    path = screen_table.write_rows(tmp_path, [head, *rows])
    said = table_query.query(path, where=[{"col": WHOLE, "has": "园区"}, {"col": WHOLE, "has": "9成新"},
                                          {"col": WHOLE, "lacks": "已卖出"}], of="价格", top=-3)
    want = [i for i in range(40) if i % 2 == 0 and i % 3 == 0 and i % 5]
    assert f"的 {len(want)} 行" in said and "不含「已卖出」" in said
    assert [line.split("\t")[1] for line in said.splitlines()[-3:]] == [str(100 + i) for i in want[:3]]


def test_a_click_or_another_page_starts_over():
    c = ScreenCards()
    c.look(*screen(0, 30))
    c.look(*screen(0, 30), "算", False)
    assert len(c.table()[1]) == 30
    c.look(*screen(50, 53), "点击 「园区」", True)
    assert len(c.table()[1]) == 3 and not c.note()


def test_things_without_a_number_to_compare_are_not_a_list():
    c = ScreenCards()
    c.look([(f"e{i}", f"第 {i} 条评论") for i in range(30)], {f"e{i}": i for i in range(30)})
    assert c.table() == ([], []) and not c.note()
