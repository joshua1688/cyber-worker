"""表情符号换着用（engine/voice/emoji.py）。"""

from cyber_worker.engine.chat import history_lines
from cyber_worker.engine.voice import emoji


def test_an_emoji_used_in_a_recent_answer_is_dropped():
    assert emoji.vary("投好了 🫡\n\n选了方案 A。", ["报好了 🫡"]) == "投好了\n\n选了方案 A。"
    assert emoji.vary("查到了 🫡。", ["报好了 🫡"]) == "查到了。"
    assert emoji.vary("**查到了 🫡**", ["报好了 🫡"]) == "**查到了**"


def test_an_emoji_standing_in_for_a_full_stop_leaves_one():
    assert emoji.vary("约好了 🫡 编号 V-3108", ["报好了 🫡 周四"]) == "约好了。编号 V-3108"
    assert emoji.vary("改好了 🫡「家」那条", ["报好了 🫡"]) == "改好了。「家」那条"
    assert emoji.vary("约好了 🎉 编号 V-3108", ["报好了 🫡"]) == "约好了 🎉 编号 V-3108"


def test_a_new_emoji_stays_and_is_not_repeated_in_one_answer():
    assert emoji.vary("投好了 🎉\n还剩一票 🎉", ["报好了 🫡"]) == "投好了 🎉\n还剩一票"
    assert emoji.vary("好 👍🏻", ["行 👍"]) == "好"  # 换个肤色还是同一个


def test_an_emoji_comes_back_after_a_while():
    before = ["报好了 🫡", *["好"] * emoji.BACK]
    assert emoji.vary("投好了 🫡", before) == "投好了 🫡"


def test_emoji_that_are_layout_or_content_stay():
    before = ["完成 🟢", "看这个 📊", "行 🔥"]
    for text in ("📊 三月开销", "| 房租 | 🟢 |\n| 水费 | 🟢 |", "标题是「热卖 🔥」", "✓ 已交", "- 房租 🟢 已交\n- 水费 🟢 已交"):
        assert emoji.vary(text, before) == text
    assert emoji.vary("改成了 🔥", before, said="把标题后面加个 🔥") == "改成了 🔥"


def test_the_model_is_told_which_ones_to_avoid():
    assert "🫡" in history_lines([("投票", "投好了 🫡")])[-1]
    assert history_lines([("投票", "投好了")]) == ["- 用户：投票\n  助手：投好了"]
