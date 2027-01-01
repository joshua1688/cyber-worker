"""分账：照回答写的转完，多付、少付的都要平。"""
from cyber_worker.engine.voice import arithmetic
from cyber_worker.engine.voice.settlement import settle, wrong

DUES = "小王多付 91，小李少付 49，小张多付 187，小赵少付 229。\n\n"


def test_transfers_that_do_not_settle_come_back_with_the_right_ones():
    said = wrong(DUES + "1. 小赵给小王 91\n2. 小赵给小李 49\n3. 小张给小李 47")
    assert "小张" in said and "小赵给小张 187" in said and "小李给小王 49" in said
    assert arithmetic.wrong(DUES + "小赵给小王 229") != []


def test_signed_amounts_with_the_label_behind_count_too():
    table = ("| 人 | 实付 | 应付 | 差额 |\n|---|---|---|---|\n| 小岑 | 800 | 364 | +436（多付） |\n"
             "| 闻溪 | 66 | 293 | −227（少付） |\n"
             "| 阿满 | 312 | 397 | −85 元（少付） |\n| 老邓 | 240 | 364 | −124（少付） |\n")
    said = wrong("- **小岑 → 闻溪：227 元**\n- 小岑 → 阿满：85 元\n- 小岑 → 老邓：124 元\n\n" + table)
    assert "闻溪给小岑 227" in said and "老邓给小岑 124" in said
    assert wrong("闻溪 → 小岑：227\n阿满 → 小岑：85\n老邓 → 小岑：124\n\n" + table) == ""


def test_settled_or_unclear_answers_are_left_alone():
    assert wrong(DUES + "- **小赵 → 小张**：187 元\n- 小赵 → 小王：42\n- 小李转给小王 49") == ""
    assert wrong("| 人 | 该摊 | 差额 |\n|---|---|---|\n| 你 | 50 | 多付 50 |\n| 小李 | 50 | 少付 50 |\n小李给你 50") == ""
    assert wrong(DUES) == "" and wrong("小王多付 91，小赵给小王 20") == ""


def test_equal_amounts_are_paired_first():
    assert settle({"甲": 30, "乙": 20, "丙": -20, "丁": -30}) == [("丙", "乙", 20), ("丁", "甲", 30)]
