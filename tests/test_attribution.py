"""出处核对：数安错了对象照来源改，来源里没写的去掉；模型的意见程序再核一遍，对不上的不采纳。"""
import json

import pytest

from cyber_worker.engine.attribution import SNIPPET, apply, checkable, excerpt, steady, verify
from cyber_worker.engine.cite import Sources, strip

PAGE = ("雄激素性脱发：主要采取外用药，或者口服药。通过早期、长期、联合的治疗，90%的患者可以止脱，60%的患者毛发可以再生。"
        "斑秃：轻度的大部分能自愈。")
ANSWER = ("## 哪些办法有用\n\n- 外用药：目前最常用。90% 患者可以止脱[1]。\n- 这药全国都能走医保报销。\n\n"
          "建议先去医院问医保能不能报。\n别的没查到。")


class Judge:
    def __init__(self, *bad):
        self.replies, self.asked = list(bad), []

    def chat(self, messages, **kw):
        self.asked.append(messages[-1].content)
        return json.dumps({"checks": self.replies.pop(0) if self.replies else []}, ensure_ascii=False)


def sources(text=PAGE):
    s = Sources()
    s.add("脱发怎么治", "https://a.example/1", text if len(text) < 10 else text + "别的话。" * SNIPPET)
    return s


def test_only_statements_that_need_support_are_checked():
    got = checkable(ANSWER)
    assert [c.text for c in got] == ["90% 患者可以止脱。", "这药全国都能走医保报销。"]
    assert got[0].nums == (1,) and got[0].topic == "哪些办法有用" and "外用药" in got[0].before
    assert "通过早期" in excerpt(got[0], PAGE)


def test_a_figure_moved_to_another_subject_takes_the_words_of_the_source():
    quote = "通过早期、长期、联合的治疗，90%的患者可以止脱，60%的患者毛发可以再生。"
    llm = Judge([{"i": 1, "kind": "moved", "quote": quote, "fix": "早期、长期、联合治疗的，90% 的患者可以止脱。"},
                 {"i": 2, "kind": "absent", "quote": "", "fix": ""}],
                [{"i": 1, "kind": "absent", "fix": ""}])
    out = apply(ANSWER, verify(llm, ANSWER, sources()))
    assert "早期、长期、联合治疗的，90% 的患者可以止脱。[1]" in out
    assert "医保报销" not in out and "- \n" not in out and "外用药：目前最常用" in out and "没查到" in strip(out)


def test_opinions_the_page_does_not_bear_out_are_ignored():
    llm = Judge([{"i": 1, "kind": "moved", "quote": "这句来源里根本没有写过", "fix": "95% 有效"},
                 {"i": 9, "kind": "absent"}, "乱"])
    assert verify(llm, ANSWER, sources()) == []
    made = Judge([{"i": 1, "kind": "moved", "quote": "90%的患者可以止脱，60%的患者毛发可以再生。", "fix": "95% 的人有效"}])
    assert "95" not in verify(made, ANSWER, sources())[0].fix    # 改法多出来的数字不要，用原话


def test_a_snippet_is_opened_before_a_statement_is_dropped():
    llm = Judge([{"i": 2, "kind": "absent", "fix": ""}], [])
    opened = []
    page = "这药能走医保。" + "别的话。" * SNIPPET
    found = verify(llm, ANSWER, sources("脱发怎么治"), read=lambda url: opened.append(url) or page)
    assert opened == ["https://a.example/1"] and found == [] and len(llm.asked) == 2


def test_a_page_that_cannot_be_opened_is_left_unchecked():
    llm = Judge([{"i": 2, "kind": "absent", "fix": ""}])
    found = verify(llm, ANSWER, sources("脱发怎么治"), read=lambda url: "")
    assert [f.kind for f in found] == ["unread"] and apply(ANSWER, found) == ANSWER.strip() and len(llm.asked) == 1


@pytest.mark.parametrize(("old", "new", "ok"), [
    ("没有可靠的临床证据，还有肝损伤风险", "可能有一定辅助改善作用，但存在肝损伤风险", False),
    ("没有证据能治，有副作用", "没有证据能治", False),
    ("90% 能止脱", "联合治疗的，90% 能止脱", True),
    ("外用药 90% 有效", "联合治疗 90% 有效，要遵医嘱", True), ("一天掉 50 根", "一天掉 50 根，这样最安全", False)])
def test_corrections_only_ever_make_it_more_careful(old, new, ok):
    assert steady(old, new) == ok


def test_nothing_to_check_asks_nothing():
    llm = Judge()
    assert verify(llm, "去公园走走吧。", sources()) == [] and verify(llm, ANSWER, Sources()) == [] and not llm.asked


def test_an_empty_sentence_leaves_the_rest_of_its_line():
    answer = "- 口服药[1]：每天 1 次[1]。它能报销。\n- 第二条"
    llm = Judge([{"i": 2, "kind": "absent", "fix": ""}], [{"i": 1, "kind": "absent", "fix": ""}])
    assert apply(answer, verify(llm, answer, sources())).startswith("- 口服药[1]：每天 1 次[1]。\n")
