import json
import random

import numpy as np
import pytest
from PIL import Image

from cyber_worker.automation.live import with_sticker
from cyber_worker.automation.vision import meme_caption
from cyber_worker.automation.vision.meme_caption import CaptionJobs
from cyber_worker.engine.chat import Said, quick_chat
from cyber_worker.engine.stickers import StickerBook, offer_rate, offered, solo_rate, solo_turn

WORDS = ["加班", "开心", "无语", "睡觉"]


class FakeEmbed:
    """按关键词出向量：句子里有哪个词，那一维就是 1。"""

    def __init__(self):
        self.calls = 0

    def texts(self, words, query=False):
        self.calls += 1
        v = np.array([[1.0 if w in t else 0.0 for w in WORDS] + [0.01] for t in words])
        return v / np.linalg.norm(v, axis=1, keepdims=True)


def library(tmp_path, items):
    for it in items:
        p = tmp_path / it["file"]
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", it.pop("size", (200, 200)), "white").save(p)
    (tmp_path / "index.json").write_text(json.dumps(items, ensure_ascii=False))
    return tmp_path


def item(name, mood="开心", **kw):
    return {"file": f"a/{name}.png", "mood": mood, "face": name, "text": name, "ok": True, "sure": True, "meme": "",
            "boxes": [], **kw}


def test_pool_finds_the_closest_usable_ones(tmp_path):
    root = library(tmp_path, [item("加班"), item("开心"), item("无语"), item("坏梗", meme="某梗", sure=False),
                              item("不该", ok=False), item("小图", size=(50, 50))])
    embed = FakeEmbed()
    book = StickerBook(root, embed, lambda p: Image.open(p).size, lambda p, b: True)
    got = book.pool("老板又让我加班", k=2)
    assert got[0]["face"] == "加班" and {g["face"] for g in book.pool("随便", k=10)} == {"加班", "开心", "无语"}
    assert all(it["editable"] for it in json.loads((root / "index.json").read_text()) if it["face"] in ("加班", "开心"))
    calls = embed.calls
    StickerBook(root, embed, lambda p: Image.open(p).size).pool("开心")  # 向量存在 vecs.npz：库没变不重算
    assert embed.calls == calls + 1


def test_no_library_means_no_stickers(tmp_path):
    assert StickerBook(tmp_path, FakeEmbed(), lambda p: (200, 200)).pool("加班") == []


def test_emoji_tier_sets_how_often():
    assert offer_rate(1) == 0 and offer_rate(10) > offer_rate(5) > 0
    assert not any(offered(1, random.Random(i)) for i in range(50))


class FakeLLM:
    model = "m"

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return json.dumps(self.answer, ensure_ascii=False)


POOL = [item("加班", text="打工人"), item("就这", text="就这？", editable=False)]


def find(pool=POOL):
    """按意思找图：测试里照给的顺序全给。"""
    return lambda query: list(pool)


WANT = {"face": "斜眼", "text": "想得美"}


def test_the_reply_says_what_sticker_it_wants_and_the_program_finds_it():
    asked = []
    llm = FakeLLM({"route": "chat", "answer": "周末加班？", "sticker": WANT})
    got = quick_chat(llm, "老板让我周末加班", stickers=lambda q: asked.append(q) or list(POOL))
    assert isinstance(got, Said) and got == "周末加班？" and got.sticker["text"] == "想得美"
    assert asked == ["斜眼 想得美"]  # 按它自己要的找，不按用户的话
    assert "可以配一张表情包" in llm.asked[0][1].content and "打工人" not in "".join(m.content for m in llm.asked[0])


def test_a_sticker_can_be_the_whole_reply_and_fixed_text_must_match():
    fixed = [item("就这", text="就这？", editable=False)]
    got = quick_chat(FakeLLM({"route": "chat", "answer": "", "sticker": {"face": "不屑", "text": "就这"}}), "我写完了",
                     stickers=find(fixed))
    assert got and got == "" and got.sticker["text"] == "就这？"  # 字不能改：原字跟要说的差不多才用
    other = quick_chat(FakeLLM({"route": "chat", "answer": "好", "sticker": {"face": "笑", "text": "冲鸭"}}), "我写完了",
                       stickers=find(fixed))
    assert other == "好" and not isinstance(other, Said)


def test_no_sticker_asked_or_one_that_echoes_the_user_is_not_sent():
    got = quick_chat(FakeLLM({"route": "chat", "answer": "好", "sticker": None}), "嗯", stickers=find())
    assert got == "好" and not isinstance(got, Said)
    assert quick_chat(FakeLLM({"route": "chat", "answer": "", "sticker": None}), "嗯", stickers=find()) is None
    echo = quick_chat(FakeLLM({"route": "chat", "answer": "哼", "sticker": {"face": "斜眼", "text": "你懂个屁"}}),
                      "你懂个屁", stickers=find())
    assert echo == "哼" and not isinstance(echo, Said)  # 学用户说话：不发


def test_only_comfort_stickers_when_the_user_is_hurt():
    pool = [item("湖南考生", cat="嘲讽"), item("抱抱", cat="求抱抱")]
    hug = quick_chat(FakeLLM({"route": "chat", "feel": "难过", "answer": "抱抱", "sticker": {"face": "笑", "text": "抱抱"}}),
                     "挂科了", stickers=find(pool))
    assert isinstance(hug, Said) and hug.sticker["item"]["cat"] == "求抱抱"  # 跳过排在前面的嘲讽图
    joke = quick_chat(FakeLLM({"route": "chat", "feel": "斗嘴", "answer": "哈", "sticker": WANT}), "你真菜", stickers=find(pool))
    assert isinstance(joke, Said) and joke.sticker["item"]["cat"] == "嘲讽"


def test_history_notes_the_sticker():
    assert with_sticker("好", {"src": "/api/stickers/made/k", "alt": "想得美"}) == "好（发了表情包「想得美」）"
    assert with_sticker("好", {"ask": "stickers"}) == "好"  # 只是问要不要下模型，没发图
    assert with_sticker("好", None) == "好"


def test_caption_job_gives_a_picture(tmp_path):
    src = tmp_path / "s.png"
    img = Image.new("RGB", (300, 300), "white")
    img.paste((0, 0, 0), (100, 60, 200, 160))
    img.save(src)
    jobs = CaptionJobs(tmp_path / "out")
    made = jobs.wait(jobs.make(src, "想得美", []), 10)
    assert made and made.is_file() and made != src
    same = jobs.wait(jobs.make(src, "原字", [], original="原字"), 10)
    assert same and same.read_bytes() == src.read_bytes()  # 字没变：原图照发
    assert jobs.wait("nope", 0.1) is None
    again = CaptionJobs(tmp_path / "out")  # 重启以后：聊天记录里的图都还在（换了字的、原图照发的）
    assert again.wait(made.stem, 0.1) == made and again.wait(same.stem, 0.1) == same
    assert again.wait("../s", 0.1) is None


def test_erase_margins_follow_the_text_size_so_scaling_keeps_the_verdict():
    box = [{"text": "配字", "x": 40.0, "y": 380.0, "w": 400.0, "h": 60.0}]
    half = [{**b, "x": b["x"] / 2, "y": b["y"] / 2, "w": b["w"] / 2, "h": b["h"] / 2} for b in box]
    big = meme_caption._region(box, 480, 480)
    small = meme_caption._region(half, 240, 240)
    assert all(abs(a / 2 - b) <= 1 for a, b in zip(big, small))


def test_text_over_a_picture_is_covered_in_place(tmp_path):
    src = tmp_path / "s.png"
    ramp = np.tile(np.linspace(170, 230, 300, dtype=np.uint8), (300, 1))  # 底色不平，但不算人物
    img = np.dstack([ramp] * 3).copy()
    img[195:225, 60:240] = 250  # 原配字
    Image.fromarray(img).save(src)
    box = [{"text": "原来的配字", "x": 60.0, "y": 195.0, "w": 180.0, "h": 30.0}]
    out = meme_caption.swap(src, "新字", tmp_path / "o.png", box)
    got = np.asarray(Image.open(out).convert("RGB"))
    assert got.shape[:2] == (300, 300)  # 没加边：写在原位置
    assert np.abs(got[195:225, 60:240].astype(int) - img[195:225, 60:240]).max() > 100
    assert np.abs(got[:150].astype(int) - img[:150]).max() < 8  # 别处不动


def test_no_emoji_next_to_a_sticker():
    llm = FakeLLM({"route": "chat", "answer": "哇塞！500块🚀 快说😜\n\n请我吃饭🫂", "sticker": WANT})
    got = quick_chat(llm, "中奖了", stickers=find())
    assert got == "哇塞！500块 快说\n\n[表情包]\n\n请我吃饭" and got.sticker  # 没写放哪：放第一句后面


def test_a_sticker_just_sent_is_not_offered_again(tmp_path):
    root = library(tmp_path, [item("加班"), item("开心"), item("无语")])
    book = StickerBook(root, FakeEmbed(), lambda p: Image.open(p).size, lambda p, b: True)
    first = book.pool("加班", k=1)[0]
    book.sent(first["file"])
    assert book.pool("加班", k=1)[0]["file"] != first["file"]


def test_the_model_places_the_sticker_and_history_says_where():
    llm = FakeLLM({"route": "chat", "answer": "[表情包]\n周末加班？想得美", "sticker": WANT})
    got = quick_chat(llm, "老板让我周末加班", stickers=find())
    assert got.startswith("[表情包]\n\n") and got.sticker
    assert with_sticker("[表情包]\n\n想得美", {"src": "/x", "alt": "打工人"}) == "（发了表情包「打工人」）\n\n想得美"
    only = quick_chat(FakeLLM({"route": "chat", "answer": "[表情包]", "sticker": WANT}), "嗯", stickers=find())
    assert only == "" and only.sticker  # 只发一张图


def test_the_emoji_tier_wording_is_hidden_when_stickers_are_offered():
    llm = FakeLLM({"route": "chat", "answer": "恭喜😄", "sticker": None})
    got = quick_chat(llm, "发工资了", persona="你叫「小张」，说话随意，很少用表情符号，偶尔开玩笑", stickers=find())
    system = llm.asked[0][0].content
    assert "很少用表情符号" not in system and "说话随意" in system
    assert got == "恭喜"  # 原来的档是很少用：程序去掉 emoji


def test_one_broken_picture_does_not_stop_the_whole_library(tmp_path):
    good, bad = item("好", text="好"), item("坏", text="坏")
    (tmp_path / "index.json").write_text(json.dumps([good, bad], ensure_ascii=False))

    def editable(path, boxes):
        if "坏" in str(path):
            raise OSError("image file is truncated")
        return True

    class Embed:
        def texts(self, texts, query=False):
            import numpy as np
            return np.ones((len(texts), 4), np.float32)

    book = StickerBook(tmp_path, Embed(), lambda p: (300, 300), editable)
    for it in (good, bad):
        (tmp_path / it["file"]).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / it["file"]).write_bytes(b"x")
    assert [p["file"] for p in book.pool("好")] == [good["file"]]


def test_the_lowest_emoji_tier_never_shows_emoji_and_high_tiers_are_told_to_send():
    got = quick_chat(FakeLLM({"route": "chat", "answer": "好的 😏"}), "嗯", persona="不用表情符号")
    assert got == "好的"  # 没带候选也去掉
    llm = FakeLLM({"route": "chat", "answer": "哈", "sticker": WANT})
    quick_chat(llm, "你真菜", persona="几乎每句都带表情符号", stickers=find())
    assert "喜欢多发表情包" in llm.asked[0][1].content


def test_a_gentle_persona_never_gets_rude_stickers():
    pool = [item("懂个卵", mood="嘲讽", cat="嘲讽"), item("抱抱", cat="求抱抱")]
    llm = FakeLLM({"route": "chat", "answer": "好嘛", "sticker": {"face": "委屈", "text": "好嘛好嘛"}})
    got = quick_chat(llm, "你懂个屁", persona="性子温顺，顺着用户说", stickers=find(pool))
    assert got.sticker["item"]["cat"] == "求抱抱"  # 排在前面的嘲讽图跳过


def test_what_the_sticker_says_is_not_said_again_in_the_reply():
    llm = FakeLLM({"route": "chat", "answer": "[表情包]\n就这？我还能帮你", "sticker": {"face": "叉腰", "text": "就这？"}})
    got = quick_chat(llm, "就你还想帮我？", stickers=find())
    assert got.sticker["text"] == "就这？" and "就这" not in got and "我还能帮你" in got


def test_a_sticker_goes_after_the_first_sentence_unless_placed():
    from cyber_worker.engine.voice.humanize import place_sticker
    assert place_sticker("你他妈又发一遍？刚才不是刚说过吗", True) == "你他妈又发一遍？\n\n[表情包]\n\n刚才不是刚说过吗"
    assert place_sticker("好的", True) == "好的"  # 只有一句：放最后（页面接在后面）
    assert place_sticker("[表情包]\n先甩图", True) == "[表情包]\n\n先甩图"  # 模型自己放了：照它的
    assert place_sticker("没发图。后面的话", False) == "没发图。后面的话"


def test_the_sticker_goes_where_the_model_says():
    for where, want in (("开头", "[表情包]\n\n那是，你才发现？"), ("结尾", "那是，你才发现？\n\n[表情包]")):
        llm = FakeLLM({"route": "chat", "answer": "那是，你才发现？", "sticker": {**WANT, "where": where}})
        assert quick_chat(llm, "你可真厉害啊", stickers=find()) == want


def test_a_picture_alone_can_be_the_whole_reply():
    raw = {"route": "chat", "feel": "斗嘴", "form": "图", "answer": "想得美你", "sticker": WANT}
    alone = quick_chat(FakeLLM(raw), "周末你替我上班", stickers=find(), solo=True)
    assert isinstance(alone, Said) and alone == "" and alone.sticker["text"] == WANT["text"]
    assert quick_chat(FakeLLM(raw), "周末你替我上班", stickers=find()) != ""  # 没轮到：照样带字
    assert quick_chat(FakeLLM({**raw, "feel": "难过"}), "周末你替我上班", stickers=find(), solo=True) != ""  # 难过时要有字
    lost = quick_chat(FakeLLM(raw), "周末你替我上班", stickers=lambda want: [], solo=True)
    assert lost == "想得美你" and not getattr(lost, "sticker", None)  # 找不到合适的图：改成说话


@pytest.mark.parametrize("answer", ["第一，合同没写交付时间；第二，尾款比例太高；第三，违约责任只约束你这一边。签之前都要改。",
                                    "早上：鸡蛋、燕麦\n中午：鸡胸肉、糙米", "被告迟到\n判：洗碗三天"])
def test_a_written_piece_is_never_replaced_by_a_picture(answer):
    """答案里写了内容（分析、清单、几行的东西）：模型选了只发图也照样带字。"""
    raw = {"route": "chat", "feel": "斗嘴", "form": "图", "answer": answer, "sticker": WANT}
    got = quick_chat(FakeLLM(raw), "帮我弄一份", stickers=find(), solo=True, deai=False)
    assert answer.split("\n")[0][:6] in str(got)


def test_how_often_a_picture_goes_alone():
    assert solo_rate(10, 2, "今天老板又画大饼") > solo_rate(5, 2, "今天老板又画大饼") > solo_rate(1, 2, "今天老板又画大饼") == 0
    assert solo_rate(10, 2, "今天老板又画大饼") > solo_rate(10, 9, "今天老板又画大饼")  # 话少的更爱用图打发
    assert solo_rate(10, 5, "哈哈哈") > solo_rate(10, 5, "今天老板又画大饼")
    assert solo_rate(10, 1, "明天几点开会？") == 0 and solo_rate(10, 1, "？？") > 0
    assert solo_turn(10, 1, "哈哈", [], lambda: 0.0) and not solo_turn(10, 1, "哈哈", [True, False, False], lambda: 0.0)
    assert solo_turn(10, 1, "哈哈", [True, False, False, False], lambda: 0.0)
