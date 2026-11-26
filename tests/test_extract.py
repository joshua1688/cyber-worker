"""抽取内容：分段交给模型、合起来；没挑到的段不算。"""

import json

from cyber_worker.engine import extract as ex


class LLM:
    def __init__(self, answers):
        self.answers, self.asked = list(answers), []

    def chat(self, messages, **kw):
        self.asked.append(messages[-1].content)
        return self.answers.pop(0)


def test_long_pages_are_cut_by_line_into_chunks():
    text = "\n".join(f"第{n}条评论：" + "好" * 50 for n in range(600))
    parts = ex.chunks(text, size=4000)
    assert len(parts) > 1 and all(len(p) <= 4000 for p in parts)
    assert "\n".join(parts) == text  # 不丢、不切断一行


def test_answers_from_each_chunk_are_joined_and_empty_ones_dropped(monkeypatch):
    monkeypatch.setattr(ex, "CHUNK", 15)
    monkeypatch.setattr(ex, "PARALLEL", 1)  # 假模型按问的先后回答  # 切成三段：张三+王五、王五+王五、李四
    llm = LLM(['{"found": true, "answer": "张三：质量差"}', '{"found": false, "answer": ""}',
               '{"found": true, "answer": "李四：用两天就坏了"}'])
    got, whole = ex.extract(llm, "张三：质量差\n" + "王五：挺好的\n" * 3 + "李四：用两天就坏了", "说质量差的评论")
    assert len(llm.asked) == 3
    assert got == "张三：质量差\n李四：用两天就坏了" and whole
    assert "要什么：说质量差的评论" in llm.asked[0]


def test_each_part_reports_its_picks_and_quotes_not_in_the_page_are_dropped(monkeypatch):
    monkeypatch.setattr(ex, "CHUNK", 15)
    monkeypatch.setattr(ex, "PARALLEL", 1)  # 假模型按问的先后回答
    llm = LLM(['{"found": true, "answer": "张三：质量差", "picks": [{"quote": "质量差", "note": "张三说质量差"},'
               ' {"quote": "改写过的话", "note": "x"}]}', '{"found": false, "answer": ""}'])
    told = []
    ex.extract(llm, "张三：质量差\n王五：挺好的挺好的", "差评", on_part=lambda i, n, picks: told.append((i, n, picks)))
    assert told == [(1, 2, [{"quote": "质量差", "note": "张三说质量差"}]), (2, 2, [])]  # 已看完几行 / 一共几行


def test_chunks_are_asked_together_and_joined_in_page_order(monkeypatch):
    monkeypatch.setattr(ex, "CHUNK", 6)

    class ByText:
        def chat(self, messages, **kw):
            said = messages[-1].content
            hit = next((w for w in ("甲差", "乙差", "丙差") if w in said), "")
            return json.dumps({"found": bool(hit), "answer": hit}, ensure_ascii=False)

    got, whole = ex.extract(ByText(), "甲差\n好的\n乙差\n好的\n丙差", "差评")
    assert got == "甲差\n乙差\n丙差" and whole


def test_read_progress_comes_as_parts_finish_and_picks_in_page_order(monkeypatch):
    monkeypatch.setattr(ex, "CHUNK", 6)
    import threading
    import time
    order = []

    class Slow:
        def chat(self, messages, **kw):
            said = messages[-1].content
            if "甲差" in said:
                time.sleep(0.2)  # 第一段最慢：后面的先看完
            hit = next((w for w in ("甲差", "乙差", "丙差") if w in said), "")
            return json.dumps({"found": bool(hit), "answer": hit, "picks": [{"quote": hit, "note": hit}] if hit else []},
                              ensure_ascii=False)

    reads, parts = [], []
    lock = threading.Lock()
    ex.extract(Slow(), "甲差\n好的\n乙差\n好的\n丙差", "差评",
               on_part=lambda upto, of, picks: parts.append([p["quote"] for p in picks]),
               on_read=lambda read, of: (lock.acquire(), reads.append(read), order.append(len(parts)), lock.release()))
    assert reads[-1] == 5 and order[0] == 0  # 「已读」先走：第一段还没回来时后面的已经算进去了
    assert parts == [["甲差"], ["乙差"], ["丙差"]]  # 标注按页面顺序


def test_pick_credited_to_the_next_person_is_dropped():
    part = "segfaultex 2 days ago\nI honestly don't see the value there.\ndingaling911 2 days ago\nOther words."
    raw = {"picks": [{"who": "dingaling911", "quote": "I honestly don't see the value there.", "note": "x"},
                     {"who": "segfaultex", "quote": "I honestly don't see the value there.", "note": "y"}]}
    assert [p["note"] for p in ex.picks_of(raw, part)] == ["y"]
