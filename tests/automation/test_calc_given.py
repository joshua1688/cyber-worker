"""计算器：先列条件再算、按范围归档，在一件事里走一遍。"""
from live_fakes import D, FakeDriver, agent_runner, wait_end


def test_conditions_are_checked_before_the_sums_use_them():
    given = [{"name": "工龄", "value": "12 年", "from": "用户说的"}, {"name": "基数", "value": "4552", "from": "用户说的"},
             {"name": "比例", "value": "20%", "from": "估的"}]
    exprs = [{"name": "月数", "expr": "工龄*12"}, {"name": "每月", "expr": "基数*比例"}, {"name": "一成", "expr": "100*比例"}]
    r, _, _, asked = agent_runner([D("calc", exprs=exprs, given=given), D("finish", result="好了")], FakeDriver())
    r.start("交了 12 年，帮我算算")
    wait_end(r)
    told = next(x for x in asked[1]["done"] if x.startswith("算好了"))
    assert "工龄*12 = 144" in told and "100*比例 = 20" in told and "基数*比例 算不了" in told
    assert "工龄：12 年（用户说的）" in told and "比例：20%（估的）" in told and "用户的话 里没有这个数" in told


def test_sorting_into_bands_is_kept_and_checked_in_the_answer():
    from cyber_worker.engine import bands
    ranges = [{"name": "便宜", "to": 199}, {"name": "中等", "from": 200, "to": 599}, {"name": "贵", "from": 600}]
    items = [{"name": "甲耳机", "value": "159 元"}, {"name": "乙耳机", "value": "1299"}]
    r, _, _, asked = agent_runner([D("calc", op="band", bands=ranges, items=items), D("finish", result="好了")], FakeDriver())
    r.start("把这些耳机按价格分三档")
    wait_end(r)
    done = asked[1]["done"]
    assert any(x.startswith(bands.HEAD) and "一样都没有" in x for x in done)
    assert "乙耳机" in bands.flaw("## 中等\n- 乙耳机 1299 元", done)[0]


def test_a_day_worked_out_in_the_head_is_sent_back_to_the_starting_date():
    exprs = [{"name": "超期", "expr": "今天 - 2026-12-21"}, {"name": "到期", "expr": "2026-12-01 + 30"}]
    r, _, _, asked = agent_runner([D("calc", exprs=exprs), D("finish", result="好了")], FakeDriver())
    r.start("2026年12月1日借的书，借期 30 天，超期了吗")
    wait_end(r)
    told = next(x for x in asked[1]["done"] if x.startswith("算好了"))
    assert "2026-12-21 在用户的话和读到的内容里都没有" in told and "2026-12-01 在" not in told
