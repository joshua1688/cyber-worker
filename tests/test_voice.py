"""拟人表达：场合、AI 腔检查、去 AI 味改写（engine/voice）。"""
import json
import random

from cyber_worker.engine.ports.llm import Message
from cyber_worker.engine.voice import occasions, rewrite, tells
from cyber_worker.engine.voice.humanize import Voice, humanize


def kinds(text, occasion=occasions.CHAT):
    return {t.kind for t in tells.find(text, occasion)}


def test_finds_common_ai_tells():
    assert "总结收尾" in kinds("周末去爬山挺好的。总之，注意安全就行")
    assert "客服式收尾" in kinds("可以试试重启路由器，如果还有什么问题随时告诉我")
    assert "捧场开头" in kinds("好问题！其实这个要看情况")
    assert "对仗句式" in kinds("这不仅是一次旅行，更是一次成长")
    assert "书面公文词" in kinds("我们明天进行一下沟通")
    assert "破折号" in kinds("我想了想——还是算了")
    assert "表情堆砌" in kinds("太好了😄🎉✨恭喜恭喜")
    assert "感叹号太多" in kinds("太棒了！真厉害！我也想去！")
    assert "让对方二选一" in kinds("你是想吐槽一下，还是想让我帮你想想办法？")
    assert "不表态" in kinds("这事没有标准答案，看你自己")
    assert "空泛的夸" in kinds("恭喜！这是你应得的")


def test_plain_chat_has_no_tells():
    for text in ("行啊 那周六见", "我也觉得那家不错，上次去排了半小时", "哈哈哈 你这也太倒霉了",
                 "你说得对，是我想多了", "明天下雨吗？"):
        assert tells.find(text) == [], text


def test_quotes_and_links_are_not_counted():
    assert tells.find("他原话是「总之，不仅要快而且要好」") == []
    assert tells.find("看这个 https://example.com/a——b") == []


def test_lists_are_fine_in_a_post_but_not_in_chat():
    text = "这次去了三个地方：\n1. 西湖\n2. 灵隐寺"
    assert "分点列清单" in kinds(text, occasions.COMMENT)
    assert "分点列清单" not in kinds(text, occasions.POST)
    assert "分点列清单" not in kinds(text, occasions.CHAT)  # 问步骤、要推荐时列出来本来就对


class FakeLLM:
    model = "m"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def chat(self, messages: list[Message], **kw) -> str:
        self.asked.append(messages)
        return json.dumps({"text": self.answers.pop(0)}, ensure_ascii=False)


def test_polish_asks_only_when_something_is_wrong():
    llm = FakeLLM()
    assert rewrite.polish(llm, "行啊 周六见") == "行啊 周六见" and not llm.asked
    llm = FakeLLM("可以试试重启一下路由器")
    got = rewrite.polish(llm, "可以试试重启一下路由器，希望对你有帮助")
    assert got == "可以试试重启一下路由器" and len(llm.asked) == 1
    assert "客服式收尾" in llm.asked[0][1].content


def test_a_rewrite_that_changes_facts_or_keeps_the_tell_is_dropped():
    text = "明天下午3点在西门见，总之别迟到"
    assert rewrite.polish(FakeLLM("明天下午4点在西门见"), text) == text          # 数字变了
    assert rewrite.polish(FakeLLM("总而言之明天下午3点西门见"), text) == text    # 毛病没少
    assert rewrite.polish(FakeLLM("见"), text) == text                          # 删光了
    books = "推荐《小王子》——很短，还有《岛上书店》"
    assert rewrite.polish(FakeLLM("推荐《小王子》，很短"), books) == books           # 删了一本
    assert rewrite.polish(FakeLLM("明天下午3点西门见，别迟到"), text) == "明天下午3点西门见，别迟到"


def test_sticker_mark_must_stay():
    text = "哈哈哈\n\n[表情包]\n\n总之你别慌"
    assert rewrite.polish(FakeLLM("哈哈哈 你别慌"), text) == text
    assert rewrite.polish(FakeLLM("哈哈哈\n\n[表情包]\n\n你别慌"), text) == "哈哈哈\n\n[表情包]\n\n你别慌"


def test_occasions_decide_splitting_and_typos():
    text = "今天天气不错，我们去公园走走吧，应该人不多，顺便买点水果回来"
    for seed in range(50):
        got = humanize(text, Voice(9, 9, 1), random.Random(seed), occasion=occasions.MOMENTS)
        assert "\n\n" not in got and "因该" not in got and "卖" not in got


def test_acts_are_read_and_monotony_is_nudged():
    from cyber_worker.engine.voice import acts
    assert acts.of("逗一下 + 卖关子") == "逗一下" and acts.of("随便") == ""
    lucky, unlucky = random.Random(0), random.Random(0)
    lucky.random = lambda: 0.0      # 掷到了：这句可以调味
    unlucky.random = lambda: 0.99   # 没掷到：这句正常接
    assert acts.nudge(["直接答", "直接答", "直接答"], lucky).startswith("前几句都是一问一答")
    assert acts.nudge(["表态", "反问"], lucky) == ""
    assert "这次不用卖关子" in acts.nudge(["表态", "反问"], unlucky)


def test_spice_acts_cool_down():
    """卖关子、逗一下、怼一句用过一次，接下来几句都不再用（问多大、是谁不会句句「你猜」）。"""
    from cyber_worker.engine.voice import acts
    lucky = random.Random(0)
    lucky.random = lambda: 0.0
    assert "这次不用卖关子" in acts.nudge(["卖关子"], lucky)
    assert "这次不用卖关子" in acts.nudge(["卖关子"] + ["直接答"] * (acts.COOLDOWN - 1), lucky)
    assert "这次不用" not in acts.nudge(["卖关子"] + ["表态"] * acts.COOLDOWN, lucky)
    assert "别再用它" in acts.nudge(["表态", "表态"], lucky)


def test_quick_chat_records_the_act_and_passes_the_nudge():
    from cyber_worker.engine.chat import quick_chat

    class LLM:
        model = "m"

        def __init__(self):
            self.asked = []

        def chat(self, messages, **kw):
            self.asked.append(messages)
            return json.dumps({"route": "chat", "act": "卖关子", "answer": "你猜我多大"}, ensure_ascii=False)
    llm, seen = LLM(), ["卖关子", "直接答", "直接答"]
    assert quick_chat(llm, "你多大了", acts=seen) == "你猜我多大"
    assert seen[-1] == "卖关子"
    assert "怎么接" in llm.asked[0][0].content and "这次不用卖关子" in llm.asked[0][1].content


def test_a_task_answer_with_layout_is_checked_by_its_words_and_keeps_its_layout():
    """干活做完的回答：排版标记不算毛病，改的时候小标题、清单原样留着，拆了就用原来的。"""
    text = "## 结论\n\n- 先存钱\n- 再看机会\n\n总之，别裸辞。"
    assert rewrite.polish_answer(FakeLLM(), "## 结论\n\n- 先存钱\n- 再看机会") == "## 结论\n\n- 先存钱\n- 再看机会"
    fixed = "## 结论\n\n- 先存钱\n- 再看机会\n\n别裸辞。"
    llm = FakeLLM(fixed)
    assert rewrite.polish_answer(llm, text, said="该不该换工作") == fixed
    assert "排版标记" in llm.asked[0][0].content
    assert rewrite.polish_answer(FakeLLM("结论：先存钱，再看机会，别裸辞。"), text) == text  # 清单被拆成一句


def test_a_rewrite_that_drops_bold_keeps_the_original():
    text = "**第一天**\n\n- 上午：西湖\n\n总之，玩得开心"
    assert rewrite.polish_answer(FakeLLM("第一天\n\n- 上午：西湖\n\n玩得开心"), text) == text
    kept = "**第一天**\n\n- 上午：西湖\n\n玩得开心"
    assert rewrite.polish_answer(FakeLLM(kept), text) == kept


def test_posts_flag_stacked_hype_and_talking_to_readers_but_not_one_casual_word():
    post = occasions.of("post")
    assert "广告腔" in kinds("风景真的绝，拍照原图直出就很有氛围感", post)
    assert "广告腔" not in kinds("走完腿酸，但风景绝了", post)
    assert "喊话读者" in kinds("如果你最近剧荒，真的可以冲", post)
    assert "喊话读者" in kinds("适合喜欢安静、想放空的人", post)


def test_a_serious_tone_is_reported_and_carries_no_sticker():
    from cyber_worker.engine.chat import quick_chat, style_block
    assert "闺蜜" in style_block("话不多") and "认真" in style_block("话不多")

    class LLM:
        model = "m"

        def chat(self, messages, **kw):
            return json.dumps({"route": "chat", "tone": "认真", "act": "关心", "answer": "先打 96110，把转账冻住。",
                               "sticker": {"face": "哭", "text": "", "where": "结尾"}}, ensure_ascii=False)
    tones: list[str] = []
    looked = []
    got = quick_chat(LLM(), "被人骗了三千", tones=tones, stickers=lambda t: looked.append(t) or [])
    assert tones == ["认真"] and str(got).startswith("先打 96110") and not looked


def test_a_lone_dash_in_a_table_cell_is_not_a_tell():
    from cyber_worker.engine.voice.tells import find
    assert not any(t.kind == "破折号" for t in find("| 苏宁 | — |\n| 京东 | —— |"))
    assert any(t.kind == "破折号" for t in find("这件事——说白了——就是贵"))


def test_a_law_article_from_memory_counts_as_an_unread_source():
    from cyber_worker.engine.voice.deliverable import unread_sources
    said = "依据是《消费者权益保护法》第二十四条，质量问题能退。"
    assert unread_sources(said, ["羽绒服掉毛"]) and not unread_sources(said, ["《消费者权益保护法》第二十四条：……"])
    assert not unread_sources("合同第三条对你不利，按《民法典》可以谈。", [])
