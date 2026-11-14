import pytest

from cyber_worker.engine.things import ThingBook, how, kind_of


class MemStore:
    def __init__(self):
        self.d = {}

    def load(self, key=""):
        import copy
        return copy.deepcopy(self.d.get(key, []))

    def save(self, items, key=""):
        import copy
        self.d[key] = copy.deepcopy(items)

    def names(self):
        return list(self.d)

    def delete(self, key=""):
        self.d.pop(key, None)


P = "练习贪吃蛇"


def book():
    return ThingBook(MemStore())


def test_model_guess_then_experience_wins():
    b = book()
    b.learn(P, "red", by="model", kind="危险", name="红块")
    x = b.learn(P, "red", by="seen", kind="奖励", touched=3, score=3)
    assert (x["kind"], x["by"]) == ("奖励", "seen")
    # 碰过以后，模型再怎么说都不改
    x = b.learn(P, "red", by="model", kind="敌人")
    assert x["kind"] == "奖励"


def test_user_choice_is_never_overwritten_and_contradictions_are_counted():
    b = book()
    t = b.learn(P, "grey", by="seen", kind="障碍", touched=2, deaths=2)
    b.set_kind(P, t["id"], "奖励")
    for _ in range(3):
        x = b.learn(P, "grey", by="seen", kind="障碍", touched=1, deaths=1)
    assert (x["kind"], x["by"]) == ("奖励", "user")
    assert x["touched"] == 5 and x["against"] == 3
    assert "和你说的不一样" in how(x) and "输了" in how(x)
    assert b.learn(P, "grey", by="model", kind="敌人")["kind"] == "奖励"


def test_same_role_experience_is_not_a_contradiction():
    b = book()
    t = b.learn(P, "c", by="model", kind="道具")
    b.set_kind(P, t["id"], "奖励")
    x = b.learn(P, "c", by="seen", kind="奖励", touched=4, score=4)
    assert x["against"] == 0 and "一个 +1 分" in how(x)


def test_how_follows_kind_and_drops_facts_that_do_not_fit():
    b = book()
    t = b.learn(P, "red", by="seen", kind="奖励", touched=4, score=4)
    assert how(t) == "去拿、去吃，一个 +1 分"
    t = b.set_kind(P, t["id"], "障碍")
    assert how(t) == "绕开，过不去"          # 「+1 分」和障碍对不上，不写


def test_family_split_and_roles():
    b = book()
    b.learn(P, "b1", by="seen", kind="子弹", name="敌人的子弹", touched=10, deaths=2)
    b.learn(P, "b2", by="seen", kind="子弹", family="b1", touched=5)
    items = b.items(P)
    assert len(items) == 1 and [lk["sig"] for lk in items[0]["looks"]] == ["b1", "b2"]
    assert items[0]["kind"] == "敌人" and items[0]["detail"] == "子弹"
    new = b.split(P, items[0]["id"], "b2")
    assert len(b.items(P)) == 2 and new["touched"] == 5 and b.items(P)[0]["touched"] == 10
    r = b.roles(P)
    assert r["b1"]["role"] == "enemy" and r["b2"]["id"] == new["id"]
    with pytest.raises(ValueError):
        b.split(P, new["id"], "b2")


def test_user_name_sticks_and_delete():
    b = book()
    t = b.learn(P, "red", by="model", kind="奖励", name="红块")
    b.rename(P, t["id"], "食物")
    assert b.learn(P, "red", by="seen", kind="奖励", name="果子")["name"] == "食物"
    b.delete(P, t["id"])
    assert b.items(P) == [] and b.programs() == []


def test_unknown_kinds():
    assert kind_of("钥匙") == "奖励" and kind_of("门") == "障碍" and kind_of("乱写") is None
    b = book()
    assert b.learn(P, "x", by="model", kind="乱写") == {}
    with pytest.raises(ValueError):
        b.learn(P, "x", by="user", kind="奖励")
    with pytest.raises(ValueError):
        b.set_kind(P, "t1", "宝物")


def test_memo_is_kept_per_look():
    b = book()
    b.learn(P, "red", by="seen", kind="奖励", memo={"rew": 3})
    b.learn(P, "red", by="seen", kind="奖励")
    assert b.roles(P)["red"]["memo"] == {"rew": 3}


def test_harm_follows_provenance(tmp_path):
    from cyber_worker.engine.things import ThingBook
    from cyber_worker.infra.sqlite.db import connect
    from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
    book = ThingBook(SqliteRecordStore(connect(tmp_path / "s.db"), "thing"))
    book.learn("跑", "a", by="model", kind="障碍")
    assert book.roles("跑")["a"]["harm"] == "挡路"            # 没记过：按类别的默认
    book.learn("跑", "a", by="model", kind="障碍", harm="掉血")
    assert book.roles("跑")["a"]["harm"] == "掉血"
    book.learn("跑", "a", by="seen", kind="没用的", harm="没事", touched=1)
    assert book.roles("跑")["a"]["harm"] == "没事"            # 亲身碰过的盖过猜的
    book.learn("跑", "a", by="model", kind="危险", harm="一碰就死")
    assert book.roles("跑")["a"]["harm"] == "没事"            # 猜的盖不过碰过的
    tid = book.items("跑")[0]["id"]
    book.set_harm("跑", tid, "一碰就死")
    book.learn("跑", "a", by="seen", kind="没用的", harm="没事", touched=1)
    assert book.roles("跑")["a"]["harm"] == "一碰就死"        # 你定的谁也改不了


def test_deadly_obstacle_is_danger(tmp_path):
    from cyber_worker.engine.things import ThingBook
    from cyber_worker.infra.sqlite.db import connect
    from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
    book = ThingBook(SqliteRecordStore(connect(tmp_path / "s.db"), "thing"))
    book.learn("跑", "a", by="model", kind="障碍", harm="一碰就死")
    item = book.items("跑")[0]
    assert item["kind"] == "危险" and item["detail"] == "陷阱"       # 碰了就死的不是只挡路的障碍
    book.learn("跑", "b", by="model", kind="障碍", harm="挡路")
    assert book.items("跑")[1]["kind"] == "障碍"


def test_deleting_a_record_keeps_its_history(tmp_path):
    from cyber_worker.infra.sqlite.db import connect
    from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
    conn = connect(tmp_path / "s.db")
    store = SqliteRecordStore(conn, "app_class")
    store.save([{"category": "games"}], "https://a.com/b")
    store.delete("https://a.com/b")
    assert store.names() == [] and store.load("https://a.com/b") == []
    rows = conn.execute("SELECT data FROM records_history WHERE key = ? ORDER BY id", ("https://a.com/b",)).fetchall()
    assert [r["data"] for r in rows] == ['[{"category": "games"}]', "[]"]  # 旧的还在历史里
