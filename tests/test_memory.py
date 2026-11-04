"""记忆只记用户亲口说的，密码不记；说明书用到才给。"""

from __future__ import annotations

from cyber_worker.adapters.knowledge_store import KnowledgeStore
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


def test_knowledge_is_given_only_for_programs_in_use():
    store = KnowledgeStore()
    assert [e.display for e in store.match("打开 QQ 发消息")] == ["QQ"]
    assert [e.display for e in store.match("帮我算一下 1+1")] == ["计算器"]
    assert store.match("你好") == ()
    assert len(store.match("微信 QQ B站 抖音 小红书 知乎")) == 3


def test_knowledge_describes_the_desktop_programs():
    """这是电脑软件：说明书里不该有手机的说法，也不该教用接口读数据（只操作屏幕）。"""
    for e in KnowledgeStore().entries:
        for word in ("包名", "底部标签", "手机", "下拉刷新", "接口", "cookie"):
            assert word not in e.body, f"{e.display}: {word}"
