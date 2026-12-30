"""用户要现在的价：价格表里没依据的几样，退回去一次搜完；有依据的、写明是估的不响。"""
from cyber_worker.engine.cite import Sources
from cyber_worker.engine.price_check import unsourced

ASK = "帮我配一台电脑：上网查现在的价格，列出每样配件多少钱"
HEAD = "| 配件 | 型号 | 价格 |\n|---|---|---|\n"


def read():
    s = Sources()
    s.add("显卡", "https://a.example", "RTX 5060 从 3700 元降到 3300 元")
    s.add("处理器", "https://b.example", "锐龙 7500F 现在 850 元，主板 550 元起")
    return s


def test_prices_nobody_looked_up_are_sent_back():
    table = HEAD + "| 显卡 | RTX 5060 | 3300 元 [1] |\n| 内存 | 光威 16GB | 300 元 |\n| 电源 | 长城 650W | 280 元 |\n"
    got = unsourced(ASK, table, read())
    assert len(got) == 2 and "光威" in got[0] and "280" in got[1]
    assert unsourced("推荐几样配件", table, read()) == []  # 没要价格


def test_backed_or_honest_prices_are_left_alone():
    table = (HEAD + "| 显卡 | RTX 5060 | 3300 元 |\n| 处理器 | 7500F | 850 元 |\n"
             "| 电源 | 长城 650W | 280 元（估） |\n| 合计 | | 4430 元 |\n")
    assert unsourced(ASK, table, read()) == []


def test_the_thing_is_named_in_the_heading():
    by_shop = "## 光威内存\n\n| 平台 | 价格 |\n|---|---|\n| 京东 | 300 元 |\n| 拼多多 | 280 元 |\n"
    assert "光威内存" in unsourced("比比价", by_shop, read())[0]


def test_the_same_number_about_something_else_is_no_proof():
    s = read()
    s.add("内存", "https://c.example", "DDR5 16G 仍要 1200 元起。" + "别的话" * 60 + "显示器立减 400 元")
    table = HEAD + "| 内存 | DDR5 16GB | 400 元 |\n| 电源 | 长城 650W | 280 元 |\n| 处理器 | 7500F | 850 元 |\n"
    assert any("DDR5" in x for x in unsourced(ASK, table, s))
