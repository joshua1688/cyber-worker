"""在分析过的视频里找片段：先找台词，台词对上的连同分镜图核对；台词找不到才看网格图。"""
import json

from cyber_worker.engine import video_find
from cyber_worker.engine.ports.llm import Message
from cyber_worker.flow.vision.grid_image import compose

SHOTS = [{"index": n, "start": n * 10.0, "end": n * 10.0 + 10, "image": f"shots/shot{n:02d}.jpg",
          "text": "我们到山顶了" if n == 5 else ("" if n % 2 else "随便聊聊")} for n in range(1, 21)]
SHOTS.append({"index": 5, "start": 300.0, "end": 310.0, "repeat": True, "image": ""})   # 画面切回镜头 5：不单独算


class FakeLLM:
    """按问的是哪一步回话；记下每次有没有带图。"""

    def __init__(self, text_hit=None, grid_hit=None, match=lambda n: True):
        self.text_hit, self.grid_hit, self.match, self.asked = text_hit, grid_hit, match, []

    def chat(self, messages: list[Message], **kw) -> str:
        ask = messages[-1]
        kind = "grid" if "网格图" in ask.content else "verify" if "是不是要找的" in ask.content else "text"
        self.asked.append((kind, bool(ask.images)))
        if kind == "text":
            return json.dumps({"hits": [{"shot": self.text_hit, "score": 0.9}] if self.text_hit else []})
        if kind == "grid":
            hits = [{"shot": self.grid_hit, "score": 0.8}, {"shot": 999, "score": 1}] if self.grid_hit else []
            return json.dumps({"hits": hits})
        n = int(ask.content.split("镜头 ")[1].split("（")[0])
        return json.dumps({"match": self.match(n), "score": 0.9, "what": f"镜头{n}的画面"})


def _find(llm, grids=("grid.jpg", "grid-2.jpg")):
    seen = []
    got = video_find.find(llm, "到山顶那一段", SHOTS, list(grids), lambda p: b"\xff\xd8jpg" if p else None,
                          lambda pct, stage: seen.append(pct))
    return got.hits, seen


def test_words_found_first_are_checked_with_their_picture_and_grids_are_skipped():
    llm = FakeLLM(text_hit=5)
    hits, seen = _find(llm)
    assert [(h.shot, h.start, h.said, h.what) for h in hits] == [(5, 50.0, "我们到山顶了", "镜头5的画面")]
    assert ("verify", True) in llm.asked and not any(k == "grid" for k, _ in llm.asked)   # 带图核对，没看网格图
    assert seen[-1] == 1.0 and seen == sorted(seen)


def test_grids_are_looked_at_only_when_the_words_find_nothing():
    llm = FakeLLM(text_hit=None, grid_hit=12)
    hits, _ = _find(llm)
    assert [h.shot for h in hits] == [12]                       # 999 不是存在的镜头号：不认
    assert [k for k, _ in llm.asked].count("grid") == 2


def test_words_that_fail_the_check_fall_back_to_grids_and_nothing_forced():
    llm = FakeLLM(text_hit=5, grid_hit=12, match=lambda n: False)
    hits, _ = _find(llm)
    assert hits == [] and [k for k, _ in llm.asked].count("grid") == 2   # 都不像：不硬凑


class CueLLM(FakeLLM):
    """台词里 shots 这几个镜头对得上，网格图里 grid 这几个；核对按 match；回答 ask 时说「黑色」。"""

    def __init__(self, text=(), grid=(), match=lambda n: True):
        super().__init__(match=match)
        self.text, self.grid = list(text), list(grid)

    def chat(self, messages, **kw):
        ask = messages[-1]
        if "用户想知道" in ask.content:
            self.asked.append(("ask", len(ask.images)))
            return json.dumps({"answer": "黑色"})
        if "网格图" in ask.content:
            self.asked.append(("grid", True))
            return json.dumps({"hits": [{"shot": n, "score": 0.7} for n in self.grid]})
        if "是不是要找的" in ask.content:
            n = int(ask.content.split("镜头 ")[1].split("（")[0])
            self.asked.append(("verify", n))
            return json.dumps({"match": self.match(n), "score": 0.9 - n / 100, "what": f"镜头{n}"})
        self.asked.append(("text", False))
        return json.dumps({"hits": [{"shot": n, "score": 0.9} for n in self.text]})


def _ask(llm, **args):
    q = video_find.Query.of({"what": "克比", **args})
    return video_find.find(llm, q, SHOTS, ["grid.jpg"], lambda p: b"jpg" if p else None)


def test_first_appearance_looks_at_pictures_too_and_stops_at_the_earliest():
    llm = CueLLM(text=[14, 8], grid=[3, 14])           # 名字在台词里第一次是镜头 8，画面里镜头 3 就出现了
    got = _ask(llm, order="time", count=1)
    assert [h.shot for h in got.hits] == [3]
    assert [n for k, n in llm.asked if k == "verify"] == [3]   # 从头核对，找到一个就停


def test_last_two_and_all_and_how_many():
    llm = CueLLM(text=[4, 10, 16], grid=[18])
    assert [h.shot for h in _ask(llm, order="time", from_end=True, count=2).hits] == [18, 16]
    got = _ask(CueLLM(text=[4, 10, 16], grid=[18]), order="time", count=-1)
    assert [h.shot for h in got.hits] == [4, 10, 16, 18] and got.total == 4
    got = _ask(CueLLM(text=[4, 10, 16], grid=[18], match=lambda n: n != 10), tally=True)
    assert got.total == 3                               # 数数是代码数的：核对不过的不算


def test_a_question_about_the_picture_is_answered_from_the_found_shots():
    llm = CueLLM(text=[6])
    got = _ask(llm, ask="他头发是什么颜色")
    assert [h.shot for h in got.hits] == [6] and got.answer == "黑色" and ("ask", 1) in llm.asked


def test_vague_scene_with_after_and_span_only_searches_that_part():
    llm = CueLLM(text=[4, 12, 16])
    q = video_find.Query.of({"what": "她在雨里说你根本不懂我", "said": "你根本不懂我", "looks": "下雨",
                             "after": "吵架", "span": [0.5, 1]})
    got = video_find.find(llm, q, SHOTS, ["grid.jpg"], lambda p: b"jpg")
    assert got.hits and all(h.start >= 100 for h in got.hits)   # 后半段（整部 200 秒）
    assert q.describe().startswith("要找的：她在雨里") and "大概说了：你根本不懂我" in q.describe()


def test_query_args_are_cleaned():
    q = video_find.Query.of({"query": "克比", "count": "all", "span": [0.9, 0.2], "order": "随便"})
    assert (q.what, q.count, q.span, q.order) == ("克比", -1, (0.2, 0.9), "match")
    assert video_find.Query.of({"what": "x", "count": -1}).count == -1 and video_find.Query.of({"what": "x"}).want() == 3


def test_where_it_appears_also_reads_the_words():
    llm = CueLLM(text=[8], grid=[3])
    got = _ask(llm, order="time", count=1, look_in="picture")
    assert [h.shot for h in got.hits] == [3] and any(k == "text" for k, _ in llm.asked)   # 台词也看
    llm = CueLLM(text=[8], grid=[3])
    _ask(llm, look_in="words")
    assert not any(k == "grid" for k, _ in llm.asked)                                          # 只问说了什么：不看网格图


class FakeEmbed:
    """按文字找图：镜头 3、9、15 是「绿头发」（向量 e0），其余是 e1；按图找图也一样。"""

    def __init__(self):
        import numpy as np
        self.np = np

    def vec(self, n):
        v = self.np.zeros(4)
        v[0 if n in (3, 9, 15) else 1] = 1
        return v

    def text(self, words):
        return self.vec(3) * 0.9 + self.vec(1) * 0.1


class GridLLM(CueLLM):
    """候选网格里只认 3、9、15；记下每张候选网格里有哪些镜头。"""

    def chat(self, messages, **kw):
        ask = messages[-1]
        if "挑出来的几个镜头" in ask.content:
            self.asked.append(("pick", True))
            return json.dumps({"hits": [{"shot": n, "score": 0.9} for n in (3, 9, 15)]})
        return super().chat(messages, **kw)


def test_picture_vectors_pick_candidates_and_one_grid_is_enough():
    fe = FakeEmbed()
    vectors = {r["index"]: fe.vec(r["index"]) for r in SHOTS if not r.get("repeat")}
    llm = GridLLM()
    q = video_find.Query.of({"what": "绿头发的男人", "en": "a man with green hair", "order": "time", "count": 1,
                             "look_in": "picture"})
    got = video_find.find(llm, q, SHOTS, ["grid.jpg", "grid-2.jpg"], lambda p: _JPG, vectors=vectors, embed=fe, compose=compose)
    assert [h.shot for h in got.hits] == [3]
    kinds = [k for k, _ in llm.asked]
    assert kinds.count("pick") == 1 and "grid" not in kinds    # 一张候选网格，不再一张张看网格图
    got = video_find.find(GridLLM(), video_find.Query.of({**q.__dict__, "span": list(q.span), "tally": True}),
                          SHOTS, [], lambda p: _JPG, vectors=vectors, embed=fe, compose=compose)
    assert got.total == 3


def _jpg():
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (32, 18), (90, 200, 90)).save(buf, "JPEG")
    return buf.getvalue()


_JPG = _jpg()


def test_all_hits_are_listed_by_time_and_grouped_into_appearances():
    r = video_find.Result(hits=[video_find.Hit(n, t, t + 4, "", "", "", 0.9) for n, t in ((9, 90), (2, 10), (3, 16), (8, 80))])
    assert [(a, b, [h.shot for h in g]) for a, b, g in r.spans()] == [(10, 20, [2, 3]), (80, 94, [8, 9])]
    fe = FakeEmbed()
    vectors = {r["index"]: fe.vec(r["index"]) for r in SHOTS if not r.get("repeat")}
    got = video_find.find(GridLLM(), video_find.Query.of({"what": "绿头发", "en": "green hair", "tally": True,
                                                          "look_in": "picture"}), SHOTS, [], lambda p: _JPG,
                          vectors=vectors, embed=fe, compose=compose)
    assert got.total == 3 and [h.shot for h in got.hits] == [3, 9, 15]   # 都列出来，按时间


def test_a_full_search_is_reused_for_follow_ups_without_asking_again():
    fe = FakeEmbed()
    vectors = {r["index"]: fe.vec(r["index"]) for r in SHOTS if not r.get("repeat")}
    found, llm = {}, GridLLM()
    base = {"what": "绿头发", "en": "green hair", "look_in": "picture"}
    got = video_find.find(llm, video_find.Query.of({**base, "tally": True}), SHOTS, [], lambda p: _JPG,
                          vectors=vectors, embed=fe, found=found, compose=compose)
    asked = len(llm.asked)
    first = video_find.find(llm, video_find.Query.of({**base, "order": "time", "count": 1}), SHOTS, [], lambda p: _JPG,
                            vectors=vectors, embed=fe, found=found, compose=compose)
    last = video_find.find(llm, video_find.Query.of({**base, "order": "time", "from_end": True}), SHOTS, [],
                           lambda p: _JPG, vectors=vectors, embed=fe, found=found, compose=compose)
    assert got.total == 3 and [h.shot for h in first.hits] == [3] and [h.shot for h in last.hits] == [15]
    assert len(llm.asked) == asked                                  # 接着问：一次模型都没问


def test_a_long_talk_in_one_shot_is_read_to_the_end():
    """一镜到底的讲话：要找的那句在几百字后面，切成块都读到；核对时交出那句原话。"""
    talk = "我们从需求端说起。" * 40 + "我妈听歌，我发现她都是听的AI的。" + "平台也更喜欢推AI。" * 20
    shots = [{"index": 1, "start": 0.0, "end": 500.0, "image": "shots/shot01.jpg", "text": talk}]

    class Reads(FakeLLM):
        def chat(self, messages, **kw):
            ask = messages[-1].content
            if "是不是要找的" in ask:
                return json.dumps({"match": "我妈听歌" in ask, "score": 0.9, "what": "博主对着镜头讲",
                                   "quote": "我妈听歌，我发现她都是听的AI的。"})
            return json.dumps({"hits": [{"shot": 1, "score": 0.9}] if "我妈听歌" in ask else []})

    got = video_find.find(Reads(), "他妈平时听什么歌", shots, [], lambda p: b"\xff\xd8jpg")
    assert [h.shot for h in got.hits] == [1] and "对得上的话：我妈听歌，我发现她都是听的AI的。" in got.hits[0].what
    assert all(len(x) <= video_find.PIECE for x in video_find.pieces(talk)) and len(video_find.pieces(talk)) > 1


class DoingLLM:
    def __init__(self):
        self.asked = []

    def chat(self, messages, **kw):
        self.asked.append((messages[-1].content, len(messages[-1].images)))
        return json.dumps({"doing": "他在山顶挥手"})


def test_what_each_place_is_doing_is_looked_at_once_per_span_and_kept():
    def hit(n, what=""):
        r = SHOTS[n - 1]
        return video_find.Hit(n, r["start"], r["end"], what, r["text"], r["image"], 0.9)
    found = {"巴基": [hit(1), hit(2), hit(3), hit(10, "他在讲话")]}   # 1–3 连成一段（网格确认的，没写在干嘛）
    q = video_find.Query(what="巴基", tally=True, doing=True)
    llm = DoingLLM()
    got = video_find.find(llm, q, SHOTS, [], lambda p: b"jpg" if p else None, found=found)
    assert got.described == 1 and len(llm.asked) == 1 and llm.asked[0][1] == 3    # 只看缺的那一段，带这段的图
    assert [h.what for h in got.hits] == ["他在山顶挥手"] * 3 + ["他在讲话"]           # 写过的不动
    assert found["巴基"][0].what == "他在山顶挥手"                                    # 存回找全的结果，下次直接用
    again = video_find.find(llm, q, SHOTS, [], lambda p: b"jpg" if p else None, found=found)
    assert again.described == 0 and len(llm.asked) == 1                              # 第二次不再看
    plain = video_find.find(DoingLLM(), video_find.Query(what="巴基", tally=True), SHOTS, [], lambda p: None,
                            found={"巴基": [hit(4)]})
    assert plain.described == 0 and plain.hits[0].what == ""                          # 只问在哪、几次：不看


def test_words_said_after_the_picture_cuts_back_are_found_at_their_own_time():
    shots = [{"index": 1, "start": 0.0, "end": 11.0, "image": "s1.jpg", "text": "最近很多人发现对话框不好用了"},
             {"index": 2, "start": 11.0, "end": 26.0, "image": "s2.jpg", "text": "一次贴进去超过4万字发不出去"},
             {"index": 2, "start": 29.6, "end": 39.6, "repeat": True, "image": "",
              "text": "由于算力不足，不再支持超过7天不活跃的长对话"}]
    rows = video_find.merge_cutbacks(shots)
    assert "超过7天不活跃" in rows[2]["text"] and len(rows[2]["spans"]) == 2   # 切回来时说的也在这个镜头里找

    class Quote(FakeLLM):
        def chat(self, messages, **kw):
            ask = messages[-1]
            if "是不是要找的" in ask.content:
                return json.dumps({"match": True, "score": 0.9, "what": "提示框", "quote": "不再支持超过7天不活跃的长对话"})
            return super().chat(messages, **kw)
    got = video_find.find(Quote(text_hit=2), "多久不用的对话不能继续", shots, [], lambda p: b"jpg" if p else None)
    assert [(h.shot, h.start) for h in got.hits] == [(2, 29.6)]          # 给出那句话真正出现的时间


def test_a_hit_card_carries_only_the_words_of_its_own_stretch():
    shots = [{"index": 1, "start": 0.0, "end": 5.0, "text": "开头这段", "image": "a.jpg"},
             {"index": 2, "start": 5.0, "end": 9.0, "text": "别的", "image": "b.jpg"},
             {"index": 1, "start": 9.0, "end": 20.0, "text": "切回来以后说的很长很长的话", "image": "a.jpg", "repeat": True}]
    rows = video_find.merge_cutbacks(shots)
    assert "切回来以后" in rows[1]["text"]  # 检索时合在一起
    assert video_find._seen(1, rows[1], 0.9).said == "开头这段"  # 卡片只放命中的那一段
    assert video_find._said_at(rows[1], 9.0) == "切回来以后说的很长很长的话"
