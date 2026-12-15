from cyber_worker.engine import markup
from cyber_worker.engine.notify import split_answer
from cyber_worker.engine.ports.notify import Notice
from cyber_worker.engine.voice import bubbles
from cyber_worker.infra.notify.render import TELEGRAM, pause_of, sequence


def test_chat_splits_on_blank_lines_and_keeps_list_together():
    assert bubbles.split("好的\n\n1. 甲\n\n2. 乙\n\n就这些") == ["好的", "1. 甲\n2. 乙", "就这些"]


def test_chat_caps_bubbles_task_does_not():
    text = "\n\n".join(str(i) for i in range(10))
    assert len(bubbles.split(text)) == bubbles.CHAT_MAX
    assert len(bubbles.split(text, task=True)) == 10


def test_rich_task_answer_is_one_bubble():
    text = "## 结果\n\n第一段\n\n第二段"
    assert bubbles.split(text, task=True) == [text]
    assert len(bubbles.split(text)) == 3  # 闲聊照旧一段一条


def test_sticker_mark_is_dropped_for_chat_apps():
    assert bubbles.for_chat_app("哈哈\n\n[表情包]\n\n走了") == ["哈哈", "走了"]


def test_split_answer_keeps_cards_after_bubbles():
    said, rest = split_answer("好了\n\n在这", "好了\n\n在这\n\n**视频**\n- a.mp4")
    assert said == ("好了", "在这") and rest == "**视频**\n- a.mp4"
    assert split_answer("好了", "别的") == ((), "别的")


def test_sequence_sends_one_message_per_bubble_with_a_pause():
    seq = sequence(Notice("reply", "", "x", bubbles=("好的", "马上办好")), TELEGRAM)
    assert [str(w) for _, w in seq] == ["好的", "马上办好"]
    assert pause_of(seq[0][1]) == 0 and pause_of(seq[1][1]) > 0


def test_labeled_paragraph_is_a_callout_like_the_page():
    assert markup.parse("注意：别点")[0].alert == "WARNING"
    assert TELEGRAM.render("**小贴士**：先存一下") == ["<blockquote>💡 <b>小贴士</b>：先存一下</blockquote>"]


def test_titled_item_puts_name_above_text():
    assert TELEGRAM.render("1. **甲**：说明\n2. **乙**：再说") == ["① <b>甲</b>\n   说明\n② <b>乙</b>\n   再说"]


def test_sticker_keeps_its_place_or_goes_last():
    assert bubbles.for_chat_app("哈哈\n\n[表情包]\n\n走了", sticker=True) == ["哈哈", "[表情包]", "走了"]
    assert bubbles.for_chat_app("哈哈\n\n走了", sticker=True) == ["哈哈", "走了", "[表情包]"]
    assert bubbles.for_chat_app("[表情包]\n\n[表情包]\n\n好", sticker=True) == ["[表情包]", "好"]


def test_sequence_sends_the_sticker_on_its_own():
    seq = sequence(Notice("reply", "", "x", bubbles=("哈哈", "[表情包]", "走了"), sticker="/s.gif"), TELEGRAM)
    assert [k for k, _ in seq] == ["text", "sticker", "text"] and str(seq[1][1]) == "/s.gif"
    plain = sequence(Notice("reply", "", "x", bubbles=("哈哈", "[表情包]")), TELEGRAM)
    assert [k for k, _ in plain] == ["text"]  # 表情包没做出来：那条不发
