from cyber_worker.engine.chat import history_lines, reach_out


class FakeLLM:
    model = "m"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    @property
    def answer(self):
        return self.answers[0]

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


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
    told = ["| 白鹭 S | 2699 |\n| 云雀 9 | 2499 |"]  # 刚读过的表里的价格、它们的差：不是编的，不多问
    assert check_live_facts(quiet, "差多少钱", "价格差 200，白鹭 2699，云雀 2499", told) and not quiet.asked


def test_claiming_work_in_progress_with_nothing_on_hand_is_asked_again():
    from cyber_worker.engine.chat import JOB_HEAD, Hunch, quick_chat
    history = (("把这个视频自动剪一下", "（没做成：连不上放模型的那台电脑）"),)
    llm = FakeLLM('{"route": "chat", "answer": "这活已经在跑了 等它弄完我喊你"}',
                  '{"route": "task", "intent": "把今天那个视频压到5分钟以内"}')
    assert quick_chat(llm, "把今天那个视频压缩到5分钟以内", history=history) == Hunch("", "把今天那个视频压到5分钟以内")
    busy = FakeLLM('{"route": "chat", "answer": "还在跑 等它弄完我喊你"}')
    assert quick_chat(busy, "好了没", on_hand=(JOB_HEAD, "剪视频 40%")) == "还在跑 等它弄完我喊你"
    # 问过一次还说在跑 / 已经打开了：不信，交给干活那一路照原话去做
    stubborn = FakeLLM('{"route": "chat", "answer": "已经在跑了 刚启动还没出结果"}',
                       '{"route": "chat", "answer": "已经打开了，你直接看就行"}')
    assert quick_chat(stubborn, "对这个视频做一下视频分析") == Hunch("", "对这个视频做一下视频分析")
    marked = FakeLLM('{"route": "chat", "answer": "还在后台磨呢 没跑完", "claims": false}',
                     '{"route": "chat", "answer": "快好了别急", "claims": true}')  # 字面没认出也算：模型自己标了
    assert quick_chat(marked, "做一下视频分析") == Hunch("", "做一下视频分析")
    plain = FakeLLM('{"route": "chat", "answer": "我现在没在跑任何东西，闲着呢"}')
    assert quick_chat(plain, "你在忙啥", deai=False) == "我现在没在跑任何东西，闲着呢"


def test_claims_work_ignores_negations():
    from cyber_worker.engine.chat import claims_work
    assert claims_work("已经帮你打开了") and claims_work("下载好了，去看看") and claims_work("在跑着呢")
    assert claims_work("行 张三那边我接着跟") and claims_work("有动静就写给你看")  # 答应长期盯着，其实什么都没开
    assert not claims_work("我现在没在跑任何东西") and not claims_work("今天天气不错")


def test_say_keeps_the_indent_of_points_under_points():
    """分点下面再分点：缩进是层级，留着；第一行的缩进和字中间多的空格照样去掉。"""
    from cyber_worker.engine.chat import say
    text = "  1. 基本功\n   - 番茄炒蛋   要嫩\n      - 先炒蛋\n2. 煮"
    assert say(text) == "1. 基本功\n   - 番茄炒蛋 要嫩\n      - 先炒蛋\n2. 煮"


def test_the_message_being_answered_is_not_work_in_progress():
    """你的话一到就开了帮手、还没认定是干活：聊天时它不算「在做的事」（不然模型说「后台还在跑」）。"""
    from cyber_worker.automation.live import LiveRunner, Run
    from cyber_worker.automation.workers import Worker
    r = LiveRunner(None)
    deciding = Run("r1", "对这个视频做一下视频分析")
    r._workers["w1"] = Worker("w1", run=deciding)
    assert r.work_lines() == ()
    deciding.task = True  # 认定是干活了
    assert r.work_lines() == ("「对这个视频做一下视频分析」（做到第 0 步，还没做完）",)


def test_a_long_answer_is_kept_instead_of_thinking_it_all_over_again():
    import json

    from cyber_worker.engine.chat import quick_chat
    plan = "## 第一天\n" + "早饭鸡蛋，午饭鸡胸，晚饭青菜。\n" * 100
    llm = FakeLLM(json.dumps({"asks": "别的", "route": "chat", "answer": plan, "claims": False}))
    got = quick_chat(llm, "给我写一份训练日吃什么的说明，写细一点")
    assert got == plan.strip() and len(llm.asked) == 1  # 排版照原样，不再加工、不重问


def test_a_task_says_whether_it_needs_the_screen_left_open():
    from cyber_worker.engine.chat import quick_chat
    assert quick_chat(FakeLLM('{"route": "task", "intent": "查热搜", "screen": false}'), "看看热搜").screen is False
    assert quick_chat(FakeLLM('{"route": "task", "intent": "点第三条"}'), "点第三条").screen is True  # 没说就要


def test_promising_to_send_once_you_nod_goes_to_the_side_that_can():
    """聊天这一路没有能点的确认，也发不出去：答应「你点头我就发」的，转给干活那一路。替用户写的正文不算它在说自己。"""
    from cyber_worker.engine.chat import Hunch, claims_work, quick_chat
    assert claims_work("你看看，你点确认我就发") and claims_work("你说行我就给你发上去")
    assert not claims_work("你确认好了就自己发吧")
    offer = '{"route": "chat", "answer": "写好了，你说行我就发上去", "claims": false}'
    assert quick_chat(FakeLLM(offer, offer), "给楼下那条拟句留言") == Hunch("", "给楼下那条拟句留言")
    report = "本周修好了三处问题，已经发了两版更新，参加例会两次，下周继续跟进剩余的反馈和测试安排。"
    said = json_answer(report)
    assert quick_chat(FakeLLM(said, said), "周报帮我写一段", deai=False) == report


def json_answer(text):
    import json
    return json.dumps({"route": "chat", "asks": "别的", "answer": text, "claims": False}, ensure_ascii=False)


def test_reach_out_knows_what_never_to_bring_up():
    from cyber_worker.engine.taste import Taste
    llm = FakeLLM('{"say": "忙完了没"}')
    reach_out(llm, "care", likes=Taste(likes=("音乐",), topics=("催婚",)))
    system = llm.asked[0][0].content
    assert "催婚" in system and "一个字都不提" in system


def test_the_quick_path_gets_its_weekdays_from_the_calendar():
    from cyber_worker.engine.chat import quick_chat
    got = quick_chat(FakeLLM('{"route": "chat", "answer": "第四次是 2027年5月16日 星期四"}'), "第四次是哪天", deai=False)
    assert "星期日" in got and "星期四" not in got


def test_the_chat_prompt_is_the_same_with_and_without_stickers():
    """这句配不配表情包是现抽的：系统提示词不能跟着变，变了一万多 Token 要从头读。"""
    from cyber_worker.engine.chat import quick_chat
    asked = []

    class Llm(FakeLLM):
        def chat(self, messages, **kw):
            asked.append(messages)
            return super().chat(messages, **kw)
    persona = "说话随意，很少用表情符号，话不多"
    for find in (None, lambda said: []):
        quick_chat(Llm('{"route": "chat", "answer": "好呀"}'), "在吗", persona=persona, stickers=find, deai=False)
    plain, with_stickers = asked[0], asked[1]
    assert plain[0].content == with_stickers[0].content
    assert "很少用表情符号" in plain[1].content and "很少用表情符号" not in with_stickers[1].content


def test_a_question_that_takes_working_out_thinks_first():

    from cyber_worker.engine.chat import quick_chat
    asked = []

    class Llm(FakeLLM):
        def chat(self, messages, **kw):
            asked.append(kw.get("think"))
            return super().chat(messages, **kw)
    for work_out in (False, True):
        quick_chat(Llm('{"route": "chat", "answer": "好"}'), "各出多少", deai=False, work_out=work_out)
    assert asked == [False, True]


def test_a_text_written_for_someone_else_keeps_its_punctuation():
    """替用户写给别人的成稿：称呼、标点、分段照原样，也不配表情包。"""
    from cyber_worker.engine.chat import quick_chat
    note = "您好，最近夜里常听到拖椅子的声音，影响休息。\\n\\n麻烦轻一点，谢谢。"
    llm = FakeLLM('{"route": "chat", "copy": true, "answer": "' + note + '", "sticker": {"face": "笑", "text": "哈"}}')
    got = quick_chat(llm, "写个纸条贴楼上邻居门上", stickers=lambda said: [])
    assert got == note.replace("\\n", "\n") and got.as_is and not got.sticker

