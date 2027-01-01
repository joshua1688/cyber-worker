"""最近说过的俏皮话不再原样说一遍。"""
import json

from cyber_worker.engine.voice.repeat import freshen, stale

OLD = ["发了，「在干嘛」已经甩给小王了👀 那边正在输入，这姐们上头得没边了哈哈哈"]
NEW = "发了，「我刚下班」已经甩给小王了👀 她回得挺快，这姐们上头得没边了哈哈哈"


class FakeLLM:
    def __init__(self, text):
        self.text, self.asks = text, 0

    def chat(self, messages, **_kw):
        self.asks += 1
        return json.dumps({"text": self.text}, ensure_ascii=False)


def test_only_the_repeated_clause_is_found():
    assert stale(NEW, OLD) == ["这姐们上头得没边了哈哈哈"]
    assert stale("这姐们真是上头得没边了哈哈哈", OLD)  # 差一两个字也算


def test_facts_and_your_own_words_may_repeat():
    assert stale("《海贼王》更新到第 1150 集了", ["《海贼王》更新到第 1150 集了"]) == []
    assert stale("这姐们上头得没边了哈哈哈", OLD, said="你说这姐们上头得没边了哈哈哈") == []


def test_rewrite_is_used_when_it_keeps_the_facts():
    good = "发了，「我刚下班」已经甩给小王了👀 她回得挺快，估计也刚闲下来"
    assert freshen(FakeLLM(good), NEW, OLD) == good


def test_bad_rewrite_falls_back_to_dropping_the_clause():
    for bad in (NEW, "发了", ""):
        got = freshen(FakeLLM(bad), NEW, OLD)
        assert "上头得没边" not in got and "「我刚下班」" in got and not got.endswith("，")


def test_no_question_when_nothing_repeats():
    llm = FakeLLM("x")
    assert freshen(llm, "天气不错，适合出去走走", OLD) == "天气不错，适合出去走走" and llm.asks == 0


def test_all_repeated_and_unfixable_stays():
    assert freshen(FakeLLM(""), "这姐们上头得没边了哈哈哈", OLD) == "这姐们上头得没边了哈哈哈"


def test_cutting_a_repeated_clause_leaves_clean_sentences():
    from cyber_worker.engine.voice.repeat import _without
    assert _without("先睡一觉，明天又是一条好汉。醒了再说", ["明天又是一条好汉"]) == "先睡一觉。醒了再说"
    assert _without("明天又是一条好汉，先睡一觉！", ["明天又是一条好汉"]) == "先睡一觉！"
    praise = "你可真是个小机灵鬼"
    assert _without(f"- 少吃甜的\n- {praise}\n- 多喝水，{praise}", [praise] * 2) == "- 少吃甜的\n- 多喝水"


def test_the_same_content_asked_for_again_is_given_whole():
    """换个问法又要一遍同样的内容：重复的小句成片，一句都不能删；偶尔带出来的一句俏皮话照样去掉。"""
    from cyber_worker.engine.voice.repeat import stale
    guide = "先把锅烧热再倒油，油温六成热下葱姜，倒进番茄炒出汁水，加一勺糖提鲜味，最后放鸡蛋翻两下，出锅之前撒点葱花"
    assert stale(guide + "。趁热吃", [guide]) == []
    packing = "护照和签证放随身包里。充电器单独装一个小袋。常用的药各带三天的量。拖鞋塞在箱子最边上。洗漱用品分装成小瓶"
    assert stale(packing, ["今天真热", packing]) == []
    assert stale("机票订好了，周五早上出发，你就等着躺平享受吧", ["你就等着躺平享受吧"]) == ["你就等着躺平享受吧"]


def test_the_unchanged_lines_of_a_revised_piece_stay():
    notice = "【小饭馆元宵团圆宴】\n\n正月十五，吃口热乎的才算过年。\n\n全场 %s 折\n满 200 送汤圆一份\n\n" \
        "解放路18号\n\n带上家人，来坐坐。"
    assert stale(notice % "8.5", [notice % "8.8"]) == []


def test_a_catchphrase_next_to_a_carried_over_block_is_still_one():
    block = "地点：三楼活动室靠窗\n要带：身份证和报名表\n\n"
    old = block + "这姐们上头得没边了哈哈哈"
    new = block + "明天记得早点到\n另外停车要绕到后门\n找保安登记一下\n\n还是那句，这姐们上头得没边了哈哈哈"
    assert stale(new, [old]) == ["这姐们上头得没边了哈哈哈"]
