import random
import re

import pytest

from cyber_worker.engine.voice import humanize as hz
from cyber_worker.engine.voice.humanize import MAX_BY_TALK, Voice, humanize

CHAT = "可以，我记得那边周末人超多。我们早点出发吧，七点前到就行！你带水了吗？"


def bare(text: str) -> str:
    return re.sub(r"[\s，。！？,.!?；;]", "", text)


@pytest.fixture
def no_typos(monkeypatch):
    monkeypatch.setattr(hz, "TYPO_P", 0)


@pytest.mark.parametrize("text", [
    "1. 打开设置\n2. 点通用",
    "第一步先打开设置；\n然后点通用",
    "要这么做：① 打开 ② 保存",
    "这件事说来话长。" * 30,
])
def test_structured_and_long_text_stays_as_is(text):
    assert humanize(text, Voice(10, 10), random.Random(0)) == text.strip()


def test_only_punctuation_and_breaks_change(no_typos):
    for seed in range(200):
        assert bare(humanize(CHAT, Voice(9, 9), random.Random(seed))) == bare(CHAT)


@pytest.mark.parametrize("talk", [1, 3, 5, 7, 10])
def test_bubble_count_follows_talk(talk):
    for seed in range(100):
        got = humanize(CHAT, Voice(talk, 10), random.Random(seed)).split("\n\n")
        assert len(got) <= MAX_BY_TALK[talk - 1] + 1  # +1：改错字补发的那个字


def test_split_differs_between_sends(no_typos):
    seen = {humanize(CHAT, Voice(7, 7), random.Random(seed)) for seed in range(30)}
    assert len(seen) > 3


def test_numbers_links_and_quotes_untouched(no_typos):
    text = "明天下午3点，在「老地方，门口」见，带上1,000块。网址是 https://example.com/a?b=1，别忘了"
    for seed in range(200):
        got = humanize(text, Voice(10, 10), random.Random(seed)).replace("\n\n", "\n")
        for must in ("3点", "「老地方，门口」", "1,000块", "https://example.com/a?b=1"):
            assert must in got


def test_misleading_typo_is_usually_corrected_right_after(monkeypatch):
    monkeypatch.setattr(hz, "TYPO_P", 1)
    fixed = left = 0
    for seed in range(200):
        got = humanize("我打算明天去买菜做饭", Voice(5, 5), random.Random(seed)).split("\n\n")
        k = next((i for i, p in enumerate(got) if "卖" in p), None)
        if k is None:
            continue
        if k + 1 < len(got) and "买" in got[k + 1] and len(bare(got[k + 1])) <= 4:
            fixed += 1
        else:
            left += 1
    assert fixed > left * 3 and left > 0  # 多半改，偶尔没改


def test_harmless_typo_is_usually_left_alone(monkeypatch):
    monkeypatch.setattr(hz, "TYPO_P", 1)
    fixed = left = 0
    for seed in range(200):
        got = humanize("我们明天在公园见面", Voice(1, 5), random.Random(seed)).split("\n\n")
        if "".join(got).count("再") != 1:
            continue
        if any(len(bare(p)) <= 3 and "在" in p for p in got):
            fixed += 1
        else:
            left += 1
    assert left > fixed * 2


def test_typos_are_common_enough_to_notice():
    n = sum(humanize("我觉得应该没问题，到时候联系你，我们一起出发", Voice(5, 5, 5), random.Random(seed))
            != humanize("我觉得应该没问题，到时候联系你，我们一起出发", Voice(5, 5, 5), random.Random(seed), typos=False)
            for seed in range(400))
    assert 0.12 < n / 400 < 0.3


def test_a_quote_stays_on_top_of_the_reply_it_belongs_to(no_typos):
    text = "> 别太怂也别太冲\n先稳住，说周六上午能远程弄两小时。这样不怂也不冲"
    for seed in range(50):
        got = humanize(text, Voice(9, 9), random.Random(seed))
        assert got.startswith("> 别太怂也别太冲\n先稳住") and got.count(">") == 1


def test_no_typo_inside_common_words(monkeypatch):
    monkeypatch.setattr(hz, "TYPO_P", 1)
    for seed in range(100):
        got = humanize("现在可以正在弄", Voice(1, 5), random.Random(seed))
        assert "现再" not in got and "正再" not in got


@pytest.mark.parametrize(("voice", "want"), [
    (Voice(talk=2, grit=5), "好的 我马上去 你等一下"),      # 话少：省事
    (Voice(talk=5, grit=2), "好的 我马上去 你等一下"),      # 不勤奋：省事
    (Voice(talk=5, grit=5), "好的，我马上去。你等一下"),    # 中间：只是句尾不加句号
    (Voice(talk=8, grit=8), "好的，我马上去。你等一下。"),  # 话多又勤奋：规整
])
def test_punctuation_is_a_fixed_habit(voice, want):
    assert hz.casual("好的，我马上去。你等一下。", voice) == want
    assert hz.casual("真的吗？太好了！", voice) == "真的吗？太好了！"  # 问号、感叹号照留


def test_diligent_people_slip_less_and_fix_more():
    text = "我们明天在公园见面然后去买菜，到时候联系你"

    def rate(grit):
        slips = fixes = 0
        for seed in range(600):
            got = humanize(text, Voice(talk=5, grit=grit), random.Random(seed)).split("\n\n")
            plain = humanize(text, Voice(talk=5, grit=grit), random.Random(seed), typos=False).split("\n\n")
            if got != plain:
                slips += 1
                fixes += len(got) > len(plain)
        return slips, fixes / max(slips, 1)
    (lazy_slips, lazy_fix), (neat_slips, neat_fix) = rate(2), rate(9)
    assert lazy_slips > neat_slips * 2 and neat_fix > lazy_fix


def test_sticker_mark_stays_where_the_model_put_it(no_typos):
    text = "哈哈哈\n[表情包]\n这老板绝了，周末还想让你加班"
    for seed in range(30):
        got = humanize(hz.place_sticker(text, True), Voice(9, 9), random.Random(seed)).split("\n\n")
        assert got.count("[表情包]") == 1 and got[0] == "哈哈哈" and got[1] == "[表情包]"
    assert hz.place_sticker("好[表情包]的[表情包]", False) == "好\n\n的"  # 没发图：去掉
    assert hz.place_sticker("[表情包] 先甩图", True) == "[表情包]\n\n先甩图"
    assert hz.without_mark("好\n\n[表情包]\n\n的") == "好\n\n的"


def test_markdown_is_stripped_for_chat_bubbles():
    got = hz.plain("截至6月是 **12条**，`3号线`\n## 小结\n1. 第一条\n- 第二条 __重点__ 和 snake_case_name")
    assert got == "截至6月是 12条，3号线\n小结\n1. 第一条\n- 第二条 重点 和 snake_case_name"


def test_a_reply_that_repeats_the_last_one_is_asked_again(no_typos):
    import json

    from cyber_worker.engine.chat import quick_chat, repeated

    class Seq:
        model = "m"

        def __init__(self, *answers):
            self.answers, self.asked = list(answers), []

        def chat(self, messages, **kw):
            self.asked.append(messages)
            return json.dumps({"route": "chat", "answer": self.answers.pop(0)}, ensure_ascii=False)

    said = "菜？怼人这块我还没输过。你老板怼完没？脸绿没？"
    history = (("你也太菜了吧", said),)
    assert repeated("菜？怼人这块我还没输过，你老板怼完没？", history) == said
    assert repeated("晚安", (("晚安", "晚安"),)) == ""  # 短句重复正常
    llm = Seq("傻？怼人这块我还没输过。你老板怼完没？脸绿没？", "傻不傻你心里没数？")
    assert "傻不傻你心里没数" in quick_chat(llm, "你是不是傻", history)
    assert len(llm.asked) == 2 and "几乎一样" in llm.asked[1][-1].content


def test_a_single_message_is_not_quoted_back(no_typos):
    from cyber_worker.engine.chat import no_lone_quote
    assert no_lone_quote("> 你可真是个天才\n少来", "你可真是个天才") == "少来"
    assert no_lone_quote("> 第一句\n回你第一句", "第一句\n第二句") == "> 第一句\n回你第一句"  # 连发几句：引用留着


def test_list_items_keep_their_own_lines():
    from cyber_worker.engine.chat import say
    got = say("最近下的这几个：\n- 健身房练臀的日常\n- 用强化学习训练AI玩游戏\n1. 第一个\n2、第二个\n\n挺杂的。")
    assert got == "最近下的这几个：\n- 健身房练臀的日常\n- 用强化学习训练AI玩游戏\n1. 第一个\n2、第二个\n\n挺杂的。"
    assert say("一句话写到一半\n接着写完") == "一句话写到一半 接着写完"   # 不是清单的折行照旧接起来


def test_a_word_inside_a_longer_word_is_not_swapped(monkeypatch):
    monkeypatch.setattr(hz, "TYPO_P", 1)
    for seed in range(200):
        assert "时侯" not in humanize("到时候再说", Voice(5, 5, 5), random.Random(seed))


def test_plain_drops_layout_marks_for_chat_apps():
    from cyber_worker.engine.voice.humanize import plain
    text = "## 分析\n**重点**在这\n> [!WARNING] 别太急\n```\nls\n```"
    assert plain(text) == "分析\n重点在这\n注意：别太急\nls\n"


def test_asking_again_about_something_that_changes_goes_and_looks_again():
    """又问一遍「那个群这周有什么消息」：不拿上一遍的答案回；追问细节、闲聊照常直接答。"""
    import json

    from cyber_worker.engine.chat import Hunch, claims_work, quick_chat

    class Once:
        def __init__(self, asks):
            self.asks = asks

        def chat(self, messages, **kw):
            return json.dumps({"asks": self.asks, "route": "chat", "answer": "就你发的那两条"}, ensure_ascii=False)

    history = (("家庭群这周有什么消息", "两条，都是你发的"),)
    assert quick_chat(Once("现况"), "家庭群这一周有什么消息？", history) == Hunch("", "家庭群这一周有什么消息？")
    assert "那两条" in quick_chat(Once("追问"), "第二条是谁发的", history)
    assert claims_work("翻了翻 这周就你说话") and claims_work("我手上这份是刚翻出来的")
    assert not claims_work("我看了挺喜欢的") and not claims_work("别看了，睡吧")


def test_an_explanation_gets_no_typo(monkeypatch):
    monkeypatch.setattr("cyber_worker.engine.voice.humanize.typo", lambda *_: ["打错了"])
    assert humanize("我在想要不要应该去买菜") == "打错了"
    assert "打错了" not in humanize("隔夜菜冷藏好、吃之前热透就行，真正该扔的是室温放了太久的" * 3)


def test_the_space_between_chinese_and_latin_is_no_pause():
    """「青山 X」「下载 PDF」里的空格只是排版：不从名字中间断成两条。"""
    import random

    from cyber_worker.engine.voice.humanize import DEFAULT_VOICE, split
    for seed in range(60):
        pieces = split("青山 X 有货，下载 PDF 看看", DEFAULT_VOICE, random.Random(seed))
        assert not any(p.endswith(("青山", "下载")) for p in pieces)
    assert any(len(split("我先去吃饭 你慢慢弄", DEFAULT_VOICE, random.Random(seed))) == 2 for seed in range(60))
