"""记忆只记用户亲口说的，密码不记；说明书用到才给。"""

from __future__ import annotations

from cyber_worker.adapters.skill_store import SkillStore
from cyber_worker.engine.memory import MemoryBook


def _add(content, quote):
    return {"op": "add", "kind": "preference", "content": content, "quote": quote}


def test_only_what_the_user_really_said_is_kept(tmp_path):
    book = MemoryBook(tmp_path / "m.json")
    assert book.apply([_add("用户点外卖不要香菜", "不要香菜"), _add("用户喜欢猫", "我喜欢猫")], "点外卖不要香菜") == 1
    assert book.lines() == ("用户点外卖不要香菜",)


def test_secrets_are_never_kept(tmp_path):
    book = MemoryBook(tmp_path / "m.json")
    said = "我的密码是 abc，手机号 13800001234"
    assert book.apply([_add("用户的密码是 abc", "我的密码是 abc"), _add("电话", "13800001234")], said) == 0


def test_update_and_forget_by_number(tmp_path):
    book = MemoryBook(tmp_path / "m.json")
    book.apply([_add("用户住北京", "住北京"), _add("用户爱喝茶", "爱喝茶")], "住北京 爱喝茶")
    book.apply([{"op": "update", "target": "#1", "content": "用户住上海", "quote": "搬到上海"},
                {"op": "forget", "target": "#2"}], "搬到上海")
    assert book.lines() == ("用户住上海",)


def test_a_rule_for_this_task_is_not_kept_as_a_lasting_rule(tmp_path):
    book = MemoryBook(tmp_path / "m.json")
    said = "你不准用按键。不准用键盘，只能用鼠标点。\n以后我说要搜什么的时候，就用默认浏览器"
    ops = [{"op": "add", "kind": "procedure", "content": "用户要求只能用鼠标点", "quote": "不准用键盘，只能用鼠标点"},
           {"op": "add", "kind": "procedure", "content": "用户搜东西用默认浏览器",
            "quote": "以后我说要搜什么的时候，就用默认浏览器"}]
    assert book.apply(ops, said) == 1
    assert book.lines() == ("用户搜东西用默认浏览器",)


def test_skills_are_given_only_for_programs_in_use():
    store = SkillStore()
    assert [e.display for e in store.match("打开 QQ 发消息")] == ["QQ"]
    assert [e.display for e in store.match("帮我算一下 1+1")] == ["计算器"]
    assert store.match("你好") == ()
    assert len(store.match("微信 QQ B站 抖音 小红书 知乎")) == 3


def test_skills_describe_the_desktop_programs():
    """这是电脑软件：说明书里不该有手机的说法，也不该教用接口读数据（只操作屏幕）。"""
    for e in SkillStore().entries:
        if e.key in ("install-app", "connect-device"):  # 这两项讲的就是手机
            continue
        for word in ("包名", "底部标签", "手机", "下拉刷新", "接口", "cookie"):
            assert word not in e.body, f"{e.display}: {word}"


def test_games_and_tools_are_tolerant_but_chat_is_not():
    store = SkillStore()
    assert store.layers("打开练习贪吃蛇", ("练习贪吃蛇",)).tolerant
    assert not store.layers("打开 QQ 发消息").tolerant
    assert not store.layers("你好").tolerant


def test_turn_based_games_still_think():
    store = SkillStore()
    assert store.layers("打开练习数独", ("练习数独",)).turn_based  # 益智：回合制
    assert store.layers("打开练习井字棋", ("练习井字棋",)).turn_based  # 棋牌：轮流
    assert not store.layers("打开练习贪吃蛇", ("练习贪吃蛇",)).turn_based  # 实时



def test_an_unknown_program_uses_the_stored_category():
    store = SkillStore()
    assert store.unknown(("某某助手", "QQ", "练习贪吃蛇")) == ["某某助手"]
    layers = store.layers("帮我看看", ("某某助手",), {"某某助手": "social-chat"})
    assert [e.key for e in layers.entries] == ["social-chat"]


def test_an_updated_fact_keeps_the_day_it_was_learned_and_notes_the_day_it_changed(tmp_path, monkeypatch):
    import datetime as dt

    from cyber_worker.engine import memory as memory_mod
    book = MemoryBook(tmp_path / "m.json")

    class Day(dt.date):
        today_is = dt.date(2026, 11, 20)

        @classmethod
        def today(cls):
            return cls.today_is
    monkeypatch.setattr(memory_mod.datetime, "date", Day)
    book.apply([_add("用户住北京", "住北京")], "住北京")
    Day.today_is = dt.date(2026, 11, 25)
    book.apply([{"op": "update", "target": "#1", "content": "用户住上海", "quote": "搬到上海"}], "搬到上海")
    row = book.items()[0]
    assert (row["at"], row["updated"]) == ("2026-11-20", "2026-11-25")


def test_what_is_not_about_the_user_is_not_kept(tmp_path):
    book = MemoryBook(tmp_path / "m.json")
    said = "给你的兴趣里加上露营。帮我排一份减脂餐，女，160，60 公斤。我不吃香菜"
    ops = [{**_add("用户喜欢露营", "给你的兴趣里加上露营"), "about": "assistant"},
           {**_add("用户是女性，160cm", "女，160，60 公斤"), "about": "material"},
           {**_add("用户不吃香菜", "我不吃香菜"), "about": "user"}]
    assert book.apply(ops, said) == 1
    assert book.lines() == ("用户不吃香菜",)
