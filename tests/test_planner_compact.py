"""长任务的上下文：太长的结果存起来只给头尾，「已做」放不下时较早的写成小结，写不出就熔断成截短。"""

from cyber_worker.engine.planner import compact
from cyber_worker.engine.planner.compact import ResultStore, Summary, compacted
from cyber_worker.engine.planner.conversation import Conversation
from cyber_worker.engine.planner.situation import Situation


def test_long_result_is_stored_and_folds_the_same_every_time():
    store = ResultStore()
    long = "开头" + "字" * 20000 + "结尾"
    a, b = store.folded(long), store.folded(long)
    assert a == b and len(a) < 4000 and "#1" in a and a.startswith("开头") and a.endswith("结尾")
    assert store.folded("短的") == "短的"
    page = store.page(1, 100)
    assert "第 100–" in page and "接着看用 `from`" in page
    assert "没有结果 #2" in store.page(2)


def test_old_steps_become_a_summary_and_recent_ones_stay():
    done = tuple(f"第 {i} 步：" + "读到" * 300 for i in range(40))
    asked = []
    got = compacted(Summary(), "任务", done, budget=10000,
                    write=lambda t, before, lines: asked.append(lines) or "## 已经做成的\n很多")
    assert got.upto == len(done) - compact.KEEP_RECENT and got.text.startswith("## 已经做成的")
    assert asked[0] == done[:got.upto]


def test_breaker_falls_back_to_trimmed_lines():
    done = tuple("x" * 600 for _ in range(40))
    s = Summary()
    for _ in range(compact.BREAKER + 1):
        s = compacted(Summary(s.text, 0, s.failures), "任务", done, 10000, write=lambda *a: None)
    assert s.failures == compact.BREAKER and s.text.startswith("- ")


def test_conversation_restart_carries_the_summary():
    convo = Conversation(budget=10000, write=lambda t, before, lines: "## 已经做成的\n读完了前面")
    done = tuple(f"第 {i} 步 " + "很长" * 400 for i in range(30))
    msgs = convo.prompt(Situation(task="读完这一页", done=done))
    first = msgs[1].content
    assert "前情提要（前 18 步" in first and "第 29 步" in first and "第 0 步" not in first
