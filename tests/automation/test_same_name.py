"""画面上两三处同名的东西：每处说清在哪，点完说清点的是哪一处。"""
from __future__ import annotations

from cyber_worker.automation.agent import same_name
from cyber_worker.engine.planner.prompt import screen_lines
from cyber_worker.engine.planner.situation import Situation

# 聊天软件：左边一列会话，右边顶上是打开的那个群的标题
CHAT = {"e10": ("周末徒步群(1)", (363, 88, 150, 20)), "e17": ("周末徒步群 你已成功创建群聊", (160, 122, 120, 40)),
        "e19": ("12:00", (300, 130, 34, 14)), "e25": ("张三 [图片]", (160, 188, 130, 36)),
        "e33": ("家庭群 你撤回了一条消息", (160, 260, 130, 36)), "e38": ("李四 在吗", (160, 325, 130, 36)),
        "e20": ("群公告", (826, 140, 46, 16))}


def told(screen: dict) -> dict[str, str]:
    return same_name.notes({r: t for r, (t, _) in screen.items()}, lambda r: screen[r][1])


def test_the_title_and_the_row_of_the_same_chat_are_told_apart():
    assert told(CHAT) == {"e10": "同名的有 2 处，这是右边靠上、单独的一处", "e17": "同名的有 2 处，这是左边靠下、列表里的一条"}


def test_the_model_sees_which_is_which_and_other_lines_stay_as_they_were():
    screen = tuple((r, t) for r, (t, _) in CHAT.items())
    line = screen_lines(Situation(task="改群资料", screen=screen, same_name=told(CHAT)))[0]
    assert "[e10] 周末徒步群(1)（同名的有 2 处，这是右边靠上、单独的一处）" in line and "[e20] 群公告" in line
    assert "同名" not in screen_lines(Situation(task="改群资料", screen=screen))[0]


def test_one_thing_read_twice_is_one_place():
    """一块和它里面的字各认出一项：是同一处，不算同名。"""
    assert told({"e1": ("直播源 你撤回了一条消息", (100, 100, 200, 40)),
                 "e2": ("直播源 你撤回了一条消息", (110, 105, 150, 30))}) == {}


def test_buttons_repeated_on_every_item_numbers_and_icons_are_left_alone():
    assert told({f"e{i}": ("回复这条", (600, 100 * i, 40, 16)) for i in range(1, 9)}) == {}
    assert told({"e1": ("12:00", (0, 0, 30, 10)), "e2": ("12:00", (300, 0, 30, 10)),
                 "e3": ("图标（右上方）", (0, 90, 30, 10)), "e4": ("图标（右上方）", (300, 90, 30, 10))}) == {}


def test_three_places_and_a_longer_word_that_only_starts_the_same():
    got = told({"a": ("Settings", (0, 0, 80, 20)), "b": ("Settings", (300, 0, 80, 20)), "c": ("Settings", (600, 0, 80, 20)),
                "d": ("SettingsPro", (600, 300, 80, 20))})
    assert [got[k].split("这是")[1].split("、")[0] for k in "abc"] == ["左边", "中间", "右边"] and "d" not in got


def test_no_position_means_no_note_and_nothing_breaks():
    assert same_name.notes({"a": "家庭群聊", "b": "家庭群聊"}, lambda r: None) == {}
    assert same_name.on_screen({"a": "家庭群聊", "b": "家庭群聊"}, object()) == {}
