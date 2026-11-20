import json
import random

import numpy as np
from PIL import Image

from cyber_worker.engine.chat import Said, quick_chat
from cyber_worker.engine.stickers import StickerBook, lines, offer_rate, offered
from cyber_worker.flow.live import with_sticker
from cyber_worker.flow.vision.meme_caption import CaptionJobs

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


def test_the_reply_ask_also_picks_a_sticker():
    llm = FakeLLM({"route": "chat", "answer": "周末加班？", "sticker": 1, "sticker_text": "想得美"})
    got = quick_chat(llm, "老板让我周末加班", stickers=POOL)
    assert isinstance(got, Said) and got == "周末加班？" and got.sticker["text"] == "想得美"
    assert "可以配的表情包" in llm.asked[0][0].content and "原字「打工人」" in llm.asked[0][0].content


def test_a_sticker_can_be_the_whole_reply_and_fixed_text_stays():
    got = quick_chat(FakeLLM({"route": "chat", "answer": "", "sticker": 2, "sticker_text": "改了"}), "我写完了", stickers=POOL)
    assert got and got == "" and got.sticker["text"] == "就这？"  # 字不能改的只用原字


def test_a_wrong_number_is_no_sticker():
    got = quick_chat(FakeLLM({"route": "chat", "answer": "好", "sticker": 9}), "嗯", stickers=POOL)
    assert got == "好" and not isinstance(got, Said)
    assert quick_chat(FakeLLM({"route": "chat", "answer": "", "sticker": 0}), "嗯", stickers=POOL) is None


def test_only_comfort_stickers_when_the_user_is_hurt():
    pool = [item("湖南考生", cat="嘲讽"), item("抱抱", cat="求抱抱")]
    mocked = quick_chat(FakeLLM({"route": "chat", "feel": "受挫", "answer": "抱抱", "sticker": 1}), "挂科了", stickers=pool)
    assert mocked == "抱抱" and not isinstance(mocked, Said)
    hug = quick_chat(FakeLLM({"route": "chat", "feel": "难过", "answer": "抱抱", "sticker": 2}), "挂科了", stickers=pool)
    assert isinstance(hug, Said) and hug.sticker["item"]["cat"] == "求抱抱"
    joke = quick_chat(FakeLLM({"route": "chat", "feel": "斗嘴", "answer": "哈", "sticker": 1}), "你真菜", stickers=pool)
    assert isinstance(joke, Said)


def test_lines_tell_the_model_what_each_can_do():
    text = lines(POOL)
    assert "1. 脸：加班" in text and "字不能改，只能原样发" in text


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
    assert same == src  # 字没变：原图照发
    assert jobs.wait("nope", 0.1) is None


def test_no_emoji_next_to_a_sticker():
    llm = FakeLLM({"route": "chat", "answer": "哇塞！500块🚀 快说😜\n\n请我吃饭🫂", "sticker": 1})
    got = quick_chat(llm, "中奖了", stickers=POOL)
    assert got == "哇塞！500块 快说\n\n请我吃饭" and got.sticker


def test_a_sticker_just_sent_is_not_offered_again(tmp_path):
    root = library(tmp_path, [item("加班"), item("开心"), item("无语")])
    book = StickerBook(root, FakeEmbed(), lambda p: Image.open(p).size, lambda p, b: True)
    first = book.pool("加班", k=1)[0]
    book.sent(first["file"])
    assert book.pool("加班", k=1)[0]["file"] != first["file"]


def test_the_model_places_the_sticker_and_history_says_where():
    llm = FakeLLM({"route": "chat", "answer": "[表情包]\n周末加班？想得美", "sticker": 1})
    got = quick_chat(llm, "老板让我周末加班", stickers=POOL)
    assert got.startswith("[表情包]\n\n") and got.sticker
    assert with_sticker("[表情包]\n\n想得美", {"src": "/x", "alt": "打工人"}) == "（发了表情包「打工人」）\n\n想得美"
    only = quick_chat(FakeLLM({"route": "chat", "answer": "[表情包]", "sticker": 1}), "嗯", stickers=POOL)
    assert only == "" and only.sticker  # 只发一张图


def test_the_emoji_tier_wording_is_hidden_when_stickers_are_offered():
    llm = FakeLLM({"route": "chat", "answer": "恭喜😄", "sticker": 0})
    got = quick_chat(llm, "发工资了", persona="你叫「小张」，说话随意，很少用表情符号，偶尔开玩笑", stickers=POOL)
    system = llm.asked[0][0].content
    assert "很少用表情符号" not in system and "说话随意" in system
    assert got == "恭喜"  # 原来的档是很少用：程序去掉 emoji
