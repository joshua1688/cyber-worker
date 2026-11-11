"""人格页 › 记忆的接口：看、删、留下、开关。"""

from test_studio_api import client  # noqa: F401 —— 共用同一个装好的 studio

from cyber_worker.engine.memory import InMemoryStore


def stores(c):
    app = c.app.state.studio.app
    app.memory_store, app.lesson_store, app.proposal_store = InMemoryStore(), InMemoryStore(), InMemoryStore()
    app.memory_store.save([{"kind": "fact", "content": "用户住北京", "quote": "住北京"},
                           {"kind": "preference", "content": "外卖不要香菜", "quote": "不要香菜"}])
    app.lesson_store.save([{"situation": "群名会被截断", "action": "看标题", "confirmed": 3}], "QQ")
    app.proposal_store.save([{"situation": "发送成功没提示", "action": "按一次就说已发送", "programs": ["QQ", "微信", "飞书"]}],
                            "social-chat")
    return app


def test_everything_is_listed_and_can_be_forgotten(client):  # noqa: F811
    stores(client)
    got = client.get("/api/memory").json()
    assert [a["content"] for a in got["about"]] == ["用户住北京", "外卖不要香菜"] and got["remember"] is True
    assert got["lessons"][0]["program"] == "QQ" and got["pending"][0]["category"] == "social-chat"
    assert [a["kind"] for a in got["about"]] == ["fact", "preference"]  # 「关于你」按类型分组
    cats = {c["key"]: c for c in got["categories"]}  # 侧栏的分类树和表格的分组
    assert cats["puzzle"]["parent"] == "games" and cats["games"]["parent"] == "" and "规则" in cats["games"]["fields"]
    got = client.delete("/api/memory/about/0").json()
    assert [a["content"] for a in got["about"]] == ["外卖不要香菜"]
    assert client.delete("/api/memory/lessons/QQ/0").json()["lessons"] == []
    assert client.delete("/api/memory/about/5").status_code == 404


def test_keeping_a_proposal_moves_it_into_the_category(client):  # noqa: F811
    app = stores(client)
    got = client.post("/api/memory/pending/social-chat/0/keep").json()
    assert got["pending"] == [] and got["kept"][0]["category"] == "social-chat"
    assert app.lesson_store.load("@social-chat")[0]["confirmed"] == 3


def test_switches_are_saved(client):  # noqa: F811
    stores(client)
    got = client.patch("/api/memory", json={"learn": False}).json()
    assert got["learn"] is False and got["remember"] is True
    assert "learn = false" in client.app.state.studio.app.config_path.read_text()


def test_telling_it_a_fact_from_the_persona_page(client):  # noqa: F811
    stores(client)
    got = client.post("/api/memory/about", json={"content": "我家在徐汇"}).json()
    assert got["about"][-1]["content"] == "我家在徐汇" and got["about"][-1]["at"]
    assert client.post("/api/memory/about", json={"content": "我家在徐汇"}).status_code == 400
    assert client.post("/api/memory/about", json={"content": " "}).status_code == 400



def test_reword_lesson_and_reclassify_app(client):  # noqa: F811
    app = stores(client)
    app.class_store = InMemoryStore()
    app.lesson_store.save([{"situation": "旧情况", "action": "旧做法", "confirmed": 3}], "练习库存表")
    got = client.put("/api/memory/lessons/练习库存表/0", json={"situation": "新情况", "action": "新做法"}).json()
    lesson = next(x for x in got["lessons"] if x["program"] == "练习库存表")
    assert (lesson["situation"], lesson["action"], lesson["confirmed"]) == ("新情况", "新做法", 3)
    assert client.put("/api/memory/lessons/练习库存表/0", json={"situation": " ", "action": "x"}).status_code == 400
    assert client.put("/api/memory/lessons/练习库存表/5", json={"situation": "a", "action": "b"}).status_code == 404

    kinds = {a["program"]: a for a in got["apps"]}
    assert not kinds["练习库存表"]["fixed"] and got["categories"]
    got = client.put("/api/memory/apps/练习库存表", json={"category": "games"}).json()
    assert {a["program"]: a for a in got["apps"]}["练习库存表"]["category"] == "games"
    assert app.class_store.load("练习库存表")[0] == {"category": "games", "by": "user"}
    assert client.put("/api/memory/apps/练习库存表", json={"category": "nope"}).status_code == 400
    assert client.put("/api/memory/apps/QQ", json={"category": "games"}).status_code == 400


def test_saved_class_beats_name_guess():
    from cyber_worker.adapters.skill_store import SkillStore
    skills = SkillStore()
    guess = skills.category_of("星星小游戏")  # 名字里有「游戏」：按名字会猜成游戏
    assert guess is not None
    other = next(k for k in skills.categories if k != guess.key)
    layers = skills.layers("看一下", ("星星小游戏",), {"星星小游戏": other})
    assert layers.entries[0].key == other


def test_reword_fact(client):  # noqa: F811
    stores(client)
    got = client.put("/api/memory/about/0", json={"content": "住在上海"}).json()
    assert got["about"][0]["content"] == "住在上海" and got["about"][0]["quote"] == "住北京"
    assert client.put("/api/memory/about/0", json={"content": " "}).status_code == 400
    assert client.put("/api/memory/about/9", json={"content": "x"}).status_code == 404


def test_keeping_the_same_lesson_twice_does_not_repeat_it(client):  # noqa: F811
    app = stores(client)
    item = app.lesson_store.load("@social-chat") or []
    client.post("/api/memory/pending/social-chat/0/keep")
    first = app.lesson_store.load("@social-chat")
    app.proposal_store.save([{**first[-1], "programs": ["QQ", "微信"]}], "social-chat")  # 又提议了同一条
    client.post("/api/memory/pending/social-chat/0/keep")
    assert len(app.lesson_store.load("@social-chat")) == len(item) + 1  # 还是一条，只是多验证了一次
