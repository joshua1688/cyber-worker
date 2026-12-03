"""各组工具的规矩登记表（engine/planner/tools/<组>.py）：名字都对得上真工具，在画面上动手的工具都有规矩。"""

from cyber_worker.engine.planner import STEP_TOOLS, TOOLS
from cyber_worker.engine.planner.checks import FORM, RULES


def test_registered_names_are_real_tools():
    assert set(RULES) <= TOOLS
    assert set(FORM) <= TOOLS


def test_every_screen_tool_has_a_rule():
    assert set(RULES) >= STEP_TOOLS


def test_switching_away_from_the_users_way_asks_first():
    import pytest

    from cyber_worker.engine.planner import Rejected, Situation, check
    s = Situation(task="用画笔画一个圆", building="画圆", done=("拖 e2 到 e5：画布上没出墨",), screen=(("e7", "插入形状"),))
    raw = {"tool": "click", "args": {"target": "e7"}, "think": "改用插入形状", "strategy": "插入形状", "deviates": True}
    with pytest.raises(Rejected, match="ask_user"):
        check(raw, s)
    asked = check({**raw, "tool": "ask_user", "args": {"question": "画笔画不出来，改用插入形状行吗？",
                                                    "options": [{"title": "改用插入形状"}, {"title": "再试试画笔"}]}}, s)
    assert asked.tool == "ask_user"
    agreed = Situation(task=s.task, building=s.building, screen=s.screen,
                       done=(*s.done, "问了用户「画笔画不出来，改用插入形状行吗？」，用户回答：改用插入形状"))
    assert check(raw, agreed).tool == "click"
    assert check({**raw, "deviates": False}, s).tool == "click"


def test_borrowing_the_users_window_needs_the_user_to_have_said_so():
    import pytest

    from cyber_worker.engine.planner import Rejected, Situation, check
    raw = {"tool": "open", "args": {"target": "Google Chrome", "borrow": True, "window": "dino"}, "think": "借过来"}
    assert check(raw, Situation(task="我在chrome里开好了小恐龙，你搬过去玩")).tool == "open"  # 「Google Chrome」拆开的词也算
    assert check(raw, Situation(task="玩小恐龙", steers=("用我 Chrome 里开着的那个",))).tool == "open"
    with pytest.raises(Rejected, match="ask_user"):
        check(raw, Situation(task="玩小恐龙"))
    asked = Situation(task="玩小恐龙", done=("问了用户「小恐龙只有你的浏览器能开，怎么办？」，用户回答：我开好了你借过去",))
    assert check(raw, asked).tool == "open"
    assert check({**raw, "args": {"target": "计算器"}}, Situation(task="算一下")).tool == "open"  # 不借的照旧


def test_a_skill_tool_loads_its_only_skill():
    import pytest

    from cyber_worker.engine.planner import Rejected, Situation, check
    catalog = (("video", "视频", "下载、分析视频", ("video_find", "video_brief")),
               ("games", "游戏", "玩游戏", ("play_game",)), ("arcade", "街机", "街机", ("play_game",)))
    s = Situation(task="视频里他说了什么", catalog=catalog)
    d = check({"tool": "video_find", "args": {"what": "他说了什么"}, "think": "找"}, s)
    assert d.tool == "video_find" and d.load == "video"
    with pytest.raises(Rejected, match="use_skill"):  # 属于好几项：照旧让它先选一项加载
        check({"tool": "play_game", "args": {}, "think": "玩"}, s)
    with pytest.raises(Rejected, match="用不上"):
        check({"tool": "grid", "args": {"find": ["头"]}, "think": "看"}, s)
