import random

from cyber_worker.flow.audit.reporter import daily_report
from cyber_worker.flow.audit.reviewer import rank, sample, suspicion


def e(id, status, score=None, at="2026-10-23T09:00:00", run="r1", reviewed=0, step="s01"):
    return {"id": id, "status": status, "page_score": score, "at": at, "run_id": run,
            "reviewed": reviewed, "flow": "comment", "step_id": step,
            "suspicious": int(status in ("aborted", "failed"))}


def test_suspicion_order():
    assert suspicion(e(1, "failed")) > suspicion(e(1, "aborted")) > suspicion(e(1, "ok", 0.86)) \
        > suspicion(e(1, "ok", 0.94)) > suspicion(e(1, "ok")) > suspicion(e(1, "ok", 0.99)) \
        > suspicion(e(1, "skipped"))


def test_rank_puts_suspicious_first_then_newest():
    rows = [e(1, "ok", 0.99, at="09:00"), e(2, "aborted", at="09:01"),
            e(3, "ok", 0.99, at="09:02"), e(4, "failed", at="08:00")]
    assert [r["id"] for r in rank(rows)] == [4, 2, 3, 1]


def test_sample_only_unreviewed_ok():
    rows = [e(1, "ok"), e(2, "ok", reviewed=1), e(3, "aborted"), e(4, "ok")]
    picked = sample(rows, 10, random.Random(0))
    assert {r["id"] for r in picked} == {1, 4}


def test_daily_report():
    rows = [
        e(1, "ok", run="a"), e(2, "ok", run="a"),
        e(3, "ok", run="b"), e(4, "aborted", run="b", step="s02"),
        e(5, "ok", run="c"), e(6, "skipped", run="c"),
        e(7, "cancelled", run="d"),
    ]
    r = daily_report(rows)
    assert r["runs"] == 4
    assert r["run_status"] == {"ok": 1, "aborted": 1, "skipped": 1, "cancelled": 1}
    assert r["success_rate"] == round(2 / 3, 3)  # 急停不计入分母
    assert r["top_failures"] == [{"flow": "comment", "step_id": "s02", "status": "aborted", "count": 1}]
    assert r["suspicious_unreviewed"] == 1


def test_you_using_the_computer_counts_like_panic_not_a_failure():
    """执行时你动了鼠标或键盘、程序让给你（记成 aborted）：和急停一样不算失败，不进成功率分母和失败排行。"""
    rows = [e(1, "ok", run="a"), {**e(2, "aborted", run="b", step="s03"), "detail": "检测到你在用电脑，已中止当前步骤"}]
    r = daily_report(rows)
    assert r["run_status"] == {"ok": 1, "cancelled": 1}
    assert r["success_rate"] == 1.0 and r["top_failures"] == []
    assert r["suspicious_unreviewed"] == 0 and suspicion(rows[1]) == 0.0  # 也不用审：没有要判断对错的东西


def test_weak_target_match_needs_a_look():
    """按图找到了、但得分离门槛很近：进「待看」，下次可能就找不到了。"""
    weak = {**e(1, "ok"), "detail": "按图找到目标，位置没变（得分 0.81）"}
    strong = {**e(2, "ok"), "detail": "按图找到目标，位置偏了 +0, -320（得分 0.97）"}
    assert suspicion(weak) >= 0.5 > suspicion(strong) == suspicion(e(3, "ok"))


def test_page_found_after_a_layout_shift_needs_a_look():
    moved = {**e(1, "ok", 0.99), "detail": "页面锚点挪了位置（+195, +0）"}
    assert suspicion(moved) >= 0.3 > suspicion(e(2, "ok", 0.99))


def test_text_found_several_or_unsure_is_pending():
    """按文字找：窗口里有好几处同样的字（可能点了同名的另一个）、认字没把握，都要看一眼。
    用 runner 写的原话测，措辞改了这里会发现。"""
    from cyber_worker.flow.locator.icon import Located
    from cyber_worker.flow.runner import _found_words

    def found(score, count):
        return {**e(1, "ok", 0.99), "detail": _found_words(Located(True, 1, 2, 0, 0, score, count), "张三")}

    assert suspicion(found(0.98, 1)) == 0.05
    assert suspicion(found(0.98, 3)) == 0.5
    assert suspicion(found(0.72, 1)) == 0.4
