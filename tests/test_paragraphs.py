"""挤成一大段的长回答由程序分段：只加换行，字不动；短的、分好的不碰。"""

import re

import pytest

from cyber_worker.engine.voice.paragraphs import spread

POINTS = ("先说结论：房东多半想涨价。可能的原因：1. 周边都涨了，他听中介说的；2. 合同快到期，他先探探你的口风；"
          "3. 他自己也要用钱，想早点定下来。怎么谈：先问他想涨多少，再说你住得久、按时交、不用重新找人，空一个月他亏得更多。"
          "实在谈不拢，就把附近同样大小的房子价格拿给他看，让他自己算，算完他多半就松口了，你也不用跟他争谁对谁错。")


def test_points_on_one_line_get_their_own_lines():
    got = spread(POINTS)
    assert [x[:2] for x in got.split("\n") if re.match(r"\d\.", x)] == ["1.", "2.", "3."]
    assert "\n\n怎么谈：" in got and re.sub(r"[\s；]", "", got) == re.sub(r"[\s；]", "", POINTS)


def test_one_long_block_is_cut_at_sentence_ends():
    got = spread("他推开门，看了看外面的雨，又坐了回去。" * 25)
    assert got.count("\n\n") >= 2 and all(p.endswith("。") for p in got.split("\n\n"))


@pytest.mark.parametrize("text", [
    "早点睡，明天还要上班呢。", "版本从 1.2 升到 1.3，共 2 处改动。" * 3, "- 第一条\n- 第二条\n" * 20,
    "```\n" + "a = 1; " * 60 + "\n```"])
def test_short_or_laid_out_answers_are_left_alone(text):
    assert spread(text) == text


def test_bold_that_ends_in_a_quote_is_not_torn_from_its_closing_marks():
    line = "1. **选「无糖」而不是「少糖」**：" + "少糖还是加了不少果糖，无糖就省掉这部分，热量还能再降一些。" * 4
    assert "「少糖」**：" in spread(line + "\n" + line)
