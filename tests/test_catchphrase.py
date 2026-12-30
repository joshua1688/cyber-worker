"""口头禅、笑声有分寸：正经事不带，不句句同一个打头；清单一行一条，不从半句话断开。"""

import random

import pytest

from cyber_worker.engine.chat import no_emoji, say
from cyber_worker.engine.voice.catchphrase import settle
from cyber_worker.engine.voice.humanize import Voice, humanize

Q = ("哈哈哈", "确实", "说真的", "卧槽")


@pytest.mark.parametrize("answer, want", [
    ("哈哈哈 确实，先打 110 报警", "先打 110 报警"),
    ("说真的，这个药别停。确实", "这个药别停。"),
    ("嘿嘿\n\n先去医院看看", "先去医院看看"),
])
def test_serious_talk_has_no_laugh_or_catchphrase(answer, want):
    assert settle(answer, [], Q, serious=True) == want


def test_the_same_opening_is_not_used_again_and_again():
    before = ["哈哈哈哈 确实，早点睡", "哪有"]
    assert settle("哈哈哈，确实 我也觉得", before, Q) == "我也觉得"
    assert settle("卧槽，这么快", before, Q) == "卧槽，这么快"             # 没用过的照留
    assert settle("哈哈哈 你真行", ["行吧"], Q) == "哈哈哈 你真行"
    assert settle("说真的，别去。说真的，太远", [], Q) == "说真的，别去。太远"  # 一次回答只用一回


def test_a_catchphrase_copied_from_history_goes_when_it_is_not_its_turn():
    assert settle("确实，两点有雨", [], Q, turn=False) == "两点有雨"


def test_words_inside_a_sentence_and_lone_replies_stay():
    assert settle("他确实来过，说真的假的不重要", ["确实，好"], Q, turn=False) == "他确实来过，说真的假的不重要"
    assert settle("确实", ["确实"], Q, turn=False) == "确实"


@pytest.mark.parametrize("text", [
    "收拾一下：\n- 牛仔裤\n- 鞋子 👟",
    "备料：鸡蛋两个\n做法：打散下锅",
    "周一：练腿\n周二：练背\n周三：歇着",
    "步骤\n1. 关机\n   - 先存盘\n2. 拔线",
])
def test_lists_and_labeled_lines_keep_one_item_a_line(text):
    got = no_emoji(say(text))
    assert got.split("\n") == [x.replace(" 👟", "") for x in text.split("\n")]


def test_a_folded_sentence_is_still_joined():
    assert say("今天太阳很大\n出门记得带伞") == "今天太阳很大 出门记得带伞"


def test_never_breaks_right_after_a_lead_in():
    for text in ("就两个动作：第一，肩膀往后收，第二，下巴往里收，每天十次就行",
                 "我建议换一家，比如，街角那家面馆，便宜又近", "先别急，首先，把电源关了，然后，等它凉下来再拆"):
        for seed in range(150):
            for piece in humanize(text, Voice(9, 9), random.Random(seed), typos=False).split("\n\n")[:-1]:
                assert not piece.rstrip("，, ").endswith(("：", "第一", "第二", "比如", "首先", "然后"))
