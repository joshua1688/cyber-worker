from cyber_worker.engine.chat import history_lines, reach_out


class FakeLLM:
    model = "m"

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return self.answer


def test_reach_out_says_one_short_message():
    llm = FakeLLM('{"say": "早呀\\n\\n昨天那个方案后来怎么样了？"}')
    got = reach_out(llm, "care", persona="比较主动：会主动问、主动关心人", memory=("在改一个方案",))
    assert got == "早呀\n\n昨天那个方案后来怎么样了？"
    system = llm.asked[0][0].content
    assert "主动" in system and "在改一个方案" in system and "这次：care" in llm.asked[0][1].content


def test_reach_out_can_stay_quiet():
    assert reach_out(FakeLLM('{"say": ""}'), "night") is None
    assert reach_out(FakeLLM('{"say": "嗨"}'), "随便") is None  # 不认识的理由：不问模型
    assert reach_out(FakeLLM("不是 JSON"), "morning") is None


def test_history_marks_what_it_said_first():
    assert history_lines([("", "早"), ("你好", "嗨")]) == ["- 助手主动说：早", "- 用户：你好\n  助手：嗨"]


def test_offer_at_the_end_is_dropped():
    from cyber_worker.engine.chat import drop_offer
    assert drop_offer("降价也太快了吧 😅\n\n要不要我帮你查查能不能申请价保？") == "降价也太快了吧 😅"
    assert drop_offer("别通电。要我帮你查点急救办法吗？") == "别通电。"
    assert drop_offer("想聊聊就随时喊我，我都在。") == "想聊聊就随时喊我，我都在。"  # 不是在问，留着


def test_memes_are_checked_one_by_one():
    from cyber_worker.engine.chat import check_memes, meme_table
    table = meme_table()
    assert "回旋镖" in table and "薛定谔" in table and "卷" not in table  # 单字不收
    assert check_memes(FakeLLM('{"ok": true}'), "你好", "你好呀") == "你好呀"  # 没用梗：不问
    llm = FakeLLM('{"ok": false, "wrong": ["回旋镖"], "fixed": "降价来得也太快了"}')
    assert check_memes(llm, "刚买就降价了", "这回旋镖甩得太快了") == "降价来得也太快了"
    assert "回旋镖：" in llm.asked[0][1].content
    many = FakeLLM('{"ok": true}')
    check_memes(many, "加班", "牛马本马，血压拉满")
    assert "只留最贴切的一个" in many.asked[0][1].content


def test_a_long_piece_is_still_chat_with_room_and_time_to_write():
    from cyber_worker.engine.chat import wanted_length
    assert wanted_length("给我整个1500字的") == 1500
    assert wanted_length("写一篇两千字的作文") == 2000
    assert wanted_length("讲个故事") == 800
    assert wanted_length("你好") == 0
