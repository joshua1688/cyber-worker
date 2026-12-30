"""做成一件事给多少修为：按难度、开平方、加成，防刷。"""

from cyber_worker.engine import growth
from cyber_worker.engine.growth import Work, award, difficulty, task_key

DAY = "2026-12-11"


def ask(tool, *steps, failed=False, **args):
    return {"tool": tool, "args": args, "steps": list(steps), "failed": failed}


def test_difficulty_counts_only_real_work():
    work = Work(asks=[ask("open", "打开计算器", target="计算器"), ask("steps", "点1", "点+", "点2"),
                      ask("zoom", "放大看"), ask("click", "点=", failed=True), ask("finish")])
    assert difficulty(work) == 4


def test_presses_that_changed_nothing_dont_count():
    work = Work(asks=[{**ask("steps", "点1", "点+", "点2"), "idle": 1}, {**ask("press_key", key="cmd+tab"), "idle": 1}])
    assert difficulty(work) == 2
    assert difficulty(Work(asks=[{**ask("steps", "点1", "点+", "点2", failed=True), "idle": 1}])) == 2  # 一步失败，其余照算
    assert award(Work(asks=[{**ask("press_key", key="cmd+tab"), "idle": 1}, ask("finish")]), "写一句", {}, DAY)[0] is None


def test_repeated_action_counts_little():
    work = Work(asks=[ask("click", "点=") for _ in range(11)])
    assert abs(difficulty(work) - (1 + 10 * growth.DUPLICATE)) < 1e-9


def test_background_job_time_counts():
    assert difficulty(Work(asks=[ask("video_brief", "分析视频")], job_seconds=600)) == 1 + 5


def test_longer_tasks_give_more_but_slower():
    small = award(Work(asks=[ask("steps", *[f"s{i}" for i in range(4)])]), "a", {"programs": []}, DAY)[0]
    big = award(Work(asks=[ask("steps", *[f"s{i}" for i in range(16)])]), "b", {"programs": []}, DAY)[0]
    assert big.points == 2 * small.points  # √16 = 2 × √4


def test_first_program_and_clean_bonus():
    work = Work(asks=[ask("open", "打开", target="计算器"), ask("click", "点")])
    got, led = award(work, "算一下", {}, DAY)
    assert got.first and got.clean
    assert got.points == round(growth.BASE * 2 ** 0.5 * growth.FIRST * growth.CLEAN)
    again, _ = award(work, "别的事", led, DAY)
    assert not again.first


def test_same_task_same_day_drops_off():
    work = Work(asks=[ask("click", "点", ), ask("type", "打字")], asked_user=True)
    led: dict = {}
    got = []
    for n in range(5):
        a, led = award(work, f"算 {n}+{n}", led, DAY)  # 只换了数字：同一件事
        got.append(a.points)
    assert got[1] == round(got[0] / 2) and got[3] == 0 and got[4] == 0
    fresh, _ = award(work, "算 1+1", led, "2026-12-12")  # 第二天重新算
    assert fresh.points == got[0]


def test_daily_soft_cap():
    work = Work(asks=[ask("steps", *[f"s{i}" for i in range(400)])], asked_user=True)
    got, _ = award(work, "x", {"day": DAY, "today": growth.DAILY - 10}, DAY)
    assert got.tired and got.points == round(10 + (growth.CAP - 10) * growth.TIRED)


def test_nothing_done_gives_nothing():
    assert award(Work(asks=[ask("finish")]), "你好", {}, DAY)[0] is None


def test_task_key_ignores_numbers_links_punctuation():
    assert task_key("算 1+1") == task_key("算2 + 3！")
    assert task_key("下载 https://a.com/x") == task_key("下载https://b.com/y")


def test_task_xp_queues_until_a_page_claims(tmp_path):
    from cyber_worker.infra.sqlite.db import connect
    from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
    from cyber_worker.studio.growth import TaskXp

    events = []
    book = TaskXp(SqliteRecordStore(connect(tmp_path / "s.db"), "growth"), events.append)
    xp = book.earn(Work(asks=[ask("click", "点")]), "点一下", "r7")
    assert xp["points"] > 0 and [e["type"] for e in events] == ["task_done", "xp"]
    gains = book.claim()
    assert [g["what"] for g in gains] == ["点一下"] and gains[0]["run"] == "r7" and book.claim() == []


def test_replayed_workflow_counts_its_app_as_used():
    work = Work(asks=[ask("reuse_workflow", "回放", "按 =")], used={"计算器"})
    got, led = award(work, "算", {}, DAY)
    assert got.first and led["programs"] == ["计算器"]
