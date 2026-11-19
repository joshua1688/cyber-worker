"""自动拟回复：监控读到新消息 → 模型判断 → 值得回的放进审核；用户自己说的、没字的、拟过的、第一次读的都不拟。"""
from cyber_worker.engine.ports.monitor import MonitorRun, MonitorSpec, Piece
from cyber_worker.engine.ports.review import ReviewItem
from cyber_worker.engine.review import Review
from cyber_worker.engine.tone.generator import Draft, Persona
from cyber_worker.engine.workflow.reply import MAX_PER_READ, ReplyDrafter
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue

SPEC = MonitorSpec("qq/family", "qq", "家庭群", "family", {}, True, 30, False)


class LLM:
    model = "本地模型"


def setup(answer=lambda item: Draft(True, "问你去不去", "去的，到时候见")):
    queue = SqliteReviewQueue(connect(":memory:"))
    review = Review(queue, lambda t: "r", lambda: None)
    seen = []

    def draft(llm, persona, item, edits):
        seen.append(item)
        return answer(item)
    d = ReplyDrafter(lambda: LLM(), lambda: Persona(name="小张"), review.add, program=lambda spec: "QQ", draft=draft)
    return d, queue, seen


def run(*pieces, first=False, ok=True):
    return MonitorRun("2026-11-18T09:00:00", ok, first=first, new=list(pieces))


def test_a_new_message_worth_answering_lands_in_review():
    d, queue, seen = setup()
    ids = d.handle(SPEC, run(Piece("text", "周末爬山吗"), Piece("text", "张三周六去不去？", "李四")))
    item = queue.get(ids[0])
    assert (item.source, item.app, item.to, item.draft, item.said, item.status) == (
        "automation", "QQ", "家庭群 · 李四", "去的，到时候见", "张三周六去不去？", "pending")
    assert [i.said for i in seen] == ["张三周六去不去？"]      # 没有头像（没人说）的那段不拟


def test_skips_own_words_pictures_first_reads_and_failures():
    d, queue, seen = setup()
    d.handle(SPEC, run(Piece("text", "我先走了", "我"), Piece("text", "[图片]", "李四"), Piece("image", "", "王五")))
    d.handle(SPEC, run(Piece("text", "在吗", "李四"), first=True))
    d.handle(SPEC, run(Piece("text", "在吗", "李四"), ok=False))
    assert seen == [] and queue.items() == []


def test_not_worth_answering_adds_nothing_and_the_same_line_is_drafted_once():
    d, queue, seen = setup(lambda item: Draft(False, "群里在闲聊"))
    one = run(Piece("text", "哈哈哈", "李四"))
    d.handle(SPEC, one)
    d.handle(SPEC, one)
    assert len(seen) == 1 and queue.items() == []


def test_a_burst_only_looks_at_the_newest_few():
    d, _, seen = setup()
    d.handle(SPEC, run(*[Piece("text", f"第 {n} 句", "李四") for n in range(10)]))
    assert [i.said for i in seen] == [f"第 {n} 句" for n in range(10 - MAX_PER_READ, 10)]
    assert seen[-1].before == ("李四：第 6 句", "李四：第 7 句", "李四：第 8 句")


def test_no_model_connected_drafts_nothing():
    queue = SqliteReviewQueue(connect(":memory:"))
    d = ReplyDrafter(lambda: None, Persona, Review(queue, lambda t: "r", lambda: None).add)
    assert d.handle(SPEC, run(Piece("text", "在吗", "李四"))) == []


def test_an_approved_draft_becomes_a_reply_instruction():
    from cyber_worker.engine.review import instruction
    item = ReviewItem(1, "", "automation", "QQ", "家庭群 · 李四", "去的", said="张三周六去不去？")
    assert instruction(item) == "打开QQ，回复「家庭群 · 李四」说的「张三周六去不去？」：去的"
