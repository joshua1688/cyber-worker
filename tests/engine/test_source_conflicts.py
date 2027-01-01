"""资料互相打架：引文核对、退回一次、要紧的写在最后。"""
from __future__ import annotations

import json
from types import SimpleNamespace as NS

from cyber_worker.automation.agent.guards import conflicts
from cyber_worker.engine import source_conflicts
from cyber_worker.engine.cite import Sources
from cyber_worker.engine.ports.web import SearchResult

WARNS = "两种清洁剂混用会放出有毒气体"


class Model:
    def __init__(self, **says) -> None:
        self.says, self.asked = json.dumps(says, ensure_ascii=False), []

    def chat(self, messages, **_kw) -> str:
        self.asked.append(messages[-1].content)
        return self.says


def sources() -> Sources:
    got = Sources()
    got.add("甲", "https://a.example.com/1", "可以一起用，去污更快，没有影响")
    got.add("乙", "https://b.example.com/2", f"使用须知。{WARNS}。")
    return got


def test_pages_written_by_ai_are_left_out():
    rows = [SearchResult("a", "https://x.example.com/medical/ai-qa/7", ""),
            SearchResult("b", "https://x.example.com/main/qa/7", "")]
    assert [r.title for r in source_conflicts.by_people(rows)] == ["b"]


def test_only_quotes_found_in_the_source_and_the_answer_count():
    items, ask, answer = sources().items, "能混着用吗", "可以一起用，放心混就行"
    row = {"n": 2, "quote": WARNS, "answer": "可以一起用"}
    got = source_conflicts.review(Model(conflicts=[row]), ask, answer, items)
    assert got[0].source.n == 2 and "照更稳的" in source_conflicts.told(got)
    for bad in ({**row, "n": 1}, {**row, "quote": "资料里没有的一句话"}, {**row, "answer": "回答里没有这句"}):
        assert not source_conflicts.review(Model(conflicts=[bad]), ask, answer, items), bad
    assert not source_conflicts.review(None, ask, answer, items)


def test_sent_back_once_and_what_is_still_missing_is_written_under_the_answer():
    calls: list = []

    def check(_said, answer, items):
        calls.append(answer)
        return [] if "别混" in answer else [source_conflicts.Conflict(items[1], WARNS, "可以一起用")]

    rt, once = NS(source_conflicts=check), set()
    run = NS(urgent="", careful=True, text="能混着用吗", sources=sources())
    st = NS(steers=[], conflicts=None, once=once, first=lambda k: k not in once and not once.add(k))
    assert conflicts.add_note(rt, run, st, "可以一起用！") == "可以一起用！" and not calls  # 没核对过的不在交差时多问
    assert WARNS in conflicts.sent_back(rt, run, st, "可以一起用[1]！")
    assert conflicts.sent_back(rt, run, st, "可以一起用！") is None and len(calls) == 1
    assert WARNS in conflicts.add_note(rt, run, st, "可以一起用！") and len(calls) == 1
    assert conflicts.add_note(rt, run, st, "别混着用") == "别混着用"
    once.clear()
    run.careful = False  # 不要紧的事不核对
    assert conflicts.sent_back(rt, run, st, "可以一起用") is None and len(calls) == 2
