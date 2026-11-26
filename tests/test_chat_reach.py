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


def test_reach_out_is_told_what_it_already_asked():
    llm = FakeLLM('{"say": "感冒好点没"}')
    reach_out(llm, "care", before=("2026-11-19：面试怎么样了",))
    assert "面试怎么样了" in llm.asked[0][0].content


def test_unsure_fact_says_its_hunch_then_goes_to_check():
    from cyber_worker.engine.chat import Hunch, quick_chat
    got = quick_chat(FakeLLM('{"route": "task", "say": "我记得好像是六点 我查一下"}'), "香山几点开门")
    assert got == Hunch("我记得好像是六点 我查一下")
    assert quick_chat(FakeLLM('{"route": "task"}'), "帮我打开微信") is None


def test_chat_sees_what_is_on_hand_and_hands_work_over_with_what_it_understood():
    """聊天和干活是同一个助手：聊天看得到手头的清单；要动手就切过去，读懂的意思一起交过去。"""
    from cyber_worker.engine.chat import Hunch, quick_chat
    hand = ("最近抓到的清单：", "清单 1「分类」（https://ex.com，2 条，20:42 抓的）：", "  1. 甲片", "  2. 乙片 三上")
    llm = FakeLLM('{"route": "task", "intent": "下载清单 1 第 2 条：乙片 三上"}')
    assert quick_chat(llm, "就这部吧", on_hand=hand) == Hunch("", "下载清单 1 第 2 条：乙片 三上")
    assert "2. 乙片 三上" in llm.asked[0][1].content
    told = FakeLLM('{"route": "task", "say": "我查一下", "intent": "查香山几点开门"}')
    assert quick_chat(told, "香山几点开门") == Hunch("我查一下", "查香山几点开门")


def test_say_keeps_a_leading_quote():
    from cyber_worker.engine.chat import say
    assert say("> 别太怂也别太冲\n先稳住  说周六\n上午\n\n好的   呀") == "> 别太怂也别太冲\n先稳住 说周六 上午\n\n好的 呀"
    assert say("普通 \n 一句 > 不是引用") == "普通 一句 > 不是引用"


def test_invented_weather_is_checked_only_when_the_topic_is_live():
    from cyber_worker.engine.chat import check_live_facts
    llm = FakeLLM('{"answer": "冷就多穿点"}')
    assert check_live_facts(llm, "好冷啊今天", "杭州这周五开始冷了\n\n冷就多穿点") == "冷就多穿点"
    quiet = FakeLLM('{"answer": "不该问"}')
    assert check_live_facts(quiet, "今天心情不错", "那挺好") == "那挺好" and not quiet.asked  # 不像实时的事：不多问


def test_quick_chat_can_guess_the_next_line_but_never_a_risky_one():
    """闲聊快路也能猜你下一句（视频名字是自动起的 → 猜你要改名）；发消息、删东西这类不替你起头。"""
    from cyber_worker.engine.chat import quick_chat
    got = quick_chat(FakeLLM('{"route": "chat", "answer": "讲的是去理塘的一路", "suggest": "把 player-3 改名叫理塘之旅"}'),
                     "player-3 讲的啥")
    assert got == "讲的是去理塘的一路" and got.suggest == "把 player-3 改名叫理塘之旅"
    risky = quick_chat(FakeLLM('{"route": "chat", "answer": "好", "suggest": "把它删了"}'), "嗯")
    assert risky == "好" and not getattr(risky, "suggest", "")
