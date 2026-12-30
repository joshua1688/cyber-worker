"""回答里夹着边写边改主意的话：抓出来；正常的话、引用的话不算。"""
from cyber_worker.engine.voice.thinking_aloud import flaw, slips


def test_second_thoughts_left_in_the_answer_are_caught():
    assert len(slips("- 最低 614 分\n- 等等，这个位次比你靠前很多，应该是冲不是稳。我重新排。")) == 2
    assert "改对" in flaw("不对，应该是 18。")[0]


def test_ordinary_lines_pass():
    for line in ("苹果、梨等等，都可以", "他说「等等，我重新排」", "出分以后边界要按当年数据重新算。", "> 等等，先别挂电话"):
        assert flaw(line) is None, line
