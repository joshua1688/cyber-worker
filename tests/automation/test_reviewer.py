from cyber_worker.automation.audit.reporter import outcome
from cyber_worker.automation.audit.reviewer import suspicion


def e(id, status, score=None, at="2026-10-23T09:00:00", run="r1", step="s01"):
    return {"id": id, "status": status, "page_score": score, "at": at, "run_id": run,
            "workflow": "comment", "step_id": step,
            "suspicious": int(status in ("aborted", "failed"))}


def test_suspicion_order():
    assert suspicion(e(1, "failed")) > suspicion(e(1, "aborted")) > suspicion(e(1, "ok", 0.86)) \
        > suspicion(e(1, "ok", 0.94)) > suspicion(e(1, "ok")) > suspicion(e(1, "ok", 0.99)) \
        > suspicion(e(1, "skipped"))


def test_you_using_the_computer_counts_like_panic_not_a_failure():
    """执行时你动了鼠标或键盘、程序让给你（记成 aborted）：和急停一样不算失败，也不用看。"""
    row = {**e(2, "aborted", run="b", step="s03"), "detail": "检测到你在用电脑，已中止当前步骤"}
    assert outcome(row) == "cancelled" and suspicion(row) == 0.0 and outcome(e(1, "aborted")) == "aborted"


def test_weak_target_match_needs_a_look():
    """按图找到了、但得分离门槛很近：请用户看一眼，下次可能就找不到了。"""
    weak = {**e(1, "ok"), "detail": "按图找到目标，位置没变（得分 0.81）"}
    strong = {**e(2, "ok"), "detail": "按图找到目标，位置偏了 +0, -320（得分 0.97）"}
    assert suspicion(weak) >= 0.5 > suspicion(strong) == suspicion(e(3, "ok"))


def test_page_found_after_a_layout_shift_needs_a_look():
    moved = {**e(1, "ok", 0.99), "detail": "页面锚点挪了位置（+195, +0）"}
    assert suspicion(moved) >= 0.3 > suspicion(e(2, "ok", 0.99))


def test_text_found_several_or_unsure_is_pending():
    """按文字找：窗口里有好几处同样的字（可能点了同名的另一个）、认字没把握，都要看一眼。
    用 runner 写的原话测，措辞改了这里会发现。"""
    from cyber_worker.automation.locator.icon import Located
    from cyber_worker.automation.runner import _found_words

    def found(score, count):
        return {**e(1, "ok", 0.99), "detail": _found_words(Located(True, 1, 2, 0, 0, score, count), "张三")}

    assert suspicion(found(0.98, 1)) == 0.05
    assert suspicion(found(0.98, 3)) == 0.5
    assert suspicion(found(0.72, 1)) == 0.4
