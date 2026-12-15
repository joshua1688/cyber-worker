"""人格页 › 记忆的接口：看、删、留下、开关。"""

from studio_fakes import client  # noqa: F401 —— 共用同一个装好的 studio

from cyber_worker.engine.memory import InMemoryStore


def stores(c):
    app = c.app.state.studio.app
    app.memory_store, app.lesson_store, app.proposal_store = InMemoryStore(), InMemoryStore(), InMemoryStore()
    app.memory_store.save([{"kind": "fact", "content": "用户住北京", "quote": "住北京"},
                           {"kind": "preference", "content": "外卖不要香菜", "quote": "不要香菜"}])
    app.lesson_store.save([{"situation": "群名会被截断", "action": "看标题", "confirmed": 3}], "QQ")
    return app


def test_everything_is_listed_and_can_be_forgotten(client):  # noqa: F811
    stores(client)
    got = client.get("/api/memory").json()
    assert [a["content"] for a in got["about"]] == ["用户住北京", "外卖不要香菜"] and got["remember"] is True
    assert got["lessons"][0]["program"] == "QQ" and "pending" not in got
    assert [a["kind"] for a in got["about"]] == ["fact", "preference"]  # 「关于你」按类型分组
    cats = {c["key"]: c for c in got["categories"]}  # 侧栏的分类树和表格的分组
    assert cats["puzzle"]["parent"] == "games" and cats["games"]["parent"] == "" and "规则" in cats["games"]["fields"]
    got = client.delete("/api/memory/about/0").json()
    assert [a["content"] for a in got["about"]] == ["外卖不要香菜"]
    assert client.delete("/api/memory/lessons/QQ/0").json()["lessons"] == []
    assert client.delete("/api/memory/about/5").status_code == 404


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


def test_things_are_listed_and_your_choice_wins(client):  # noqa: F811
    from cyber_worker.engine.things import ThingBook
    app = stores(client)
    app.thing_store = InMemoryStore()
    book = ThingBook(app.thing_store)
    book.learn("练习贪吃蛇", "(125,125,125)", by="seen", kind="敌人", name="灰色方块", pic="data:image/png;base64,x", touched=2)
    got = client.get("/api/memory").json()
    t = got["things"][0]
    assert (t["program"], t["kind"], t["how"]) == ("练习贪吃蛇", "敌人", "会动、会来伤我")
    assert "练习贪吃蛇" in [a["program"] for a in got["apps"]] and len(got["thing_kinds"]) == 5
    t = client.put(f"/api/memory/things/练习贪吃蛇/{t['id']}", json={"kind": "障碍", "name": "墙"}).json()["things"][0]
    assert (t["kind"], t["name"], t["by"], t["how"]) == ("障碍", "墙", "user", "绕开，过不去")
    book.learn("练习贪吃蛇", "(125,125,125)", by="seen", kind="敌人", touched=1)
    assert client.get("/api/memory").json()["things"][0]["kind"] == "障碍"
    assert client.put(f"/api/memory/things/练习贪吃蛇/{t['id']}", json={"kind": "宝物"}).status_code == 400
    assert client.delete(f"/api/memory/things/练习贪吃蛇/{t['id']}").json()["things"] == []
    assert client.delete("/api/memory/things/练习贪吃蛇/t9").status_code == 404


def test_clearing_an_app_forgets_its_lessons_things_and_game_experience(client):  # noqa: F811
    from cyber_worker.engine.things import ThingBook
    app = stores(client)
    app.thing_store = InMemoryStore()
    ThingBook(app.thing_store).learn("贪吃蛇", "(1,2,3)", by="seen", kind="奖励", name="苹果")
    app.lesson_store.save([{"situation": "蛇长了", "action": "留退路", "confirmed": 1}], "贪吃蛇")
    know = app.config.paths.user_data / "game" / "knowledge"
    know.mkdir(parents=True, exist_ok=True)
    (know / "贪吃蛇.grid_move.transitions.jsonl").write_text("{}")
    (know / "贪吃蛇测试.json").write_text("{}")  # 名字只是开头一样的别的游戏：不碰
    app.class_store = InMemoryStore()
    app.class_store.save([{"category": "games", "by": "user"}], "贪吃蛇")
    got = client.delete("/api/memory/apps/贪吃蛇").json()
    assert "贪吃蛇" not in [a["program"] for a in got["apps"]]  # 连归类一起删：列表里没有它了
    assert [t for t in got["things"] if t["program"] == "贪吃蛇"] == []
    assert [x for x in got["lessons"] if x["program"] == "贪吃蛇"] == []
    assert [x["program"] for x in got["lessons"]] == ["QQ"]  # 别的应用照旧
    assert sorted(f.name for f in know.iterdir()) == ["贪吃蛇测试.json"]
    assert list((app.config.paths.user_data / ".trash").glob("game-贪吃蛇-*/贪吃蛇.grid_move.transitions.jsonl"))


def test_programs_named_by_a_web_address_can_be_changed_and_cleared(client):  # noqa: F811
    from urllib.parse import quote
    app = stores(client)
    url = "https://www.baidu.com/s?wd=立冬公历几月几号"  # 不带 %：测试客户端会把路径多解码一次，uvicorn 不会
    app.lesson_store.save([{"situation": "搜索结果第一条是广告", "action": "往下看", "confirmed": 1}] * 2, url)
    got = client.delete(f"/api/memory/lessons/{quote(url, safe='')}/0").json()
    assert len([x for x in got["lessons"] if x["program"] == url]) == 1
    got = client.delete(f"/api/memory/apps/{quote(url, safe='')}").json()
    assert [x for x in got["lessons"] if x["program"] == url] == []


def test_game_records_show_as_rows_and_go_with_the_app(client):  # noqa: F811
    import json
    app = stores(client)
    know = app.config.paths.user_data / "game" / "knowledge"
    know.mkdir(parents=True, exist_ok=True)
    day = "2026-11-14"
    recs = {"best": {"v": 109, "at": day}, "longest": {"v": 200, "at": day}, "rounds": {"v": 27, "at": day}}
    (know / "贪吃蛇.observe.json").write_text(json.dumps({"info": {"genre": "格子"}, "records": recs}, ensure_ascii=False))
    got = client.get("/api/memory").json()["records"]["贪吃蛇"]
    assert [(r["label"], r["value"]) for r in got] == [("最高纪录", "109 分"), ("一局最久", "3 分 20 秒"), ("玩过", "27 局")]
    client.delete("/api/memory/apps/贪吃蛇")
    assert "贪吃蛇" not in client.get("/api/memory").json()["records"]   # 删除这个游戏：纪录一起清掉


def test_game_rules_show_and_your_edit_wins(client):  # noqa: F811
    import json

    from cyber_worker.engine.cards.rules import BUILT_IN
    from cyber_worker.engine.cards.rules.book import apply, entries_of
    from cyber_worker.engine.rulebook import RuleBook
    app = stores(client)
    app.rule_store = InMemoryStore()
    book = RuleBook(app.rule_store)
    rules = BUILT_IN["斗地主"]
    book.offer("练习斗地主甲", entries_of(rules))
    book.set_option("练习斗地主甲", "kinds", "三带二", False, by="seen")  # 游戏拒过
    # 实时游戏开局看懂的玩法也是规则：目标、移动键
    know = app.config.paths.user_data / "game" / "knowledge"
    know.mkdir(parents=True, exist_ok=True)
    f = know / "贪吃蛇.observe.json"
    arrows = {d: d for d in ("up", "down", "left", "right")}
    info = {"goal": "吃果子", "move_keys": arrows, "other_keys": {"重来": "r", "跳": None}}
    f.write_text(json.dumps({"info": info}, ensure_ascii=False))
    got = client.get("/api/memory").json()
    snake = {r["key"]: r for r in got["rules"]["贪吃蛇"]}
    assert snake["move_keys"]["value"] == ["↑", "↓", "←", "→"] and snake["key:重来"]["value"] == ["R"]
    assert "练习斗地主甲" in {a["program"] for a in got["apps"]}

    # 你开回三带二、改顺子张数：以后照这个打，游戏再拒也改不回去
    run = lambda cmd, **a: client.post("/api/commands/run", json={"id": cmd, "args": a})  # noqa: E731
    assert run("rule.option", program="练习斗地主甲", key="kinds", option="三带二", on=True).status_code == 200
    assert run("rule.set", program="练习斗地主甲", key="straight_min", value=6).status_code == 200
    assert run("rule.option", program="练习斗地主甲", key="kinds", option="单张", on=False).status_code == 409  # 关不掉
    book.set_option("练习斗地主甲", "kinds", "三带二", False, by="seen")
    now = apply(rules, book.entries("练习斗地主甲"))
    assert "triple_pair" in now.kinds and now.straight_min == 6
    assert run("rule.set", program="练习斗地主甲", key="straight_min", value=0).status_code == 409

    # 改贪吃蛇的移动键：写回游戏控制器读的文件
    assert run("rule.set", program="贪吃蛇", key="move_keys", value="W S A D").status_code == 200
    assert json.loads(f.read_text())["info"]["move_keys"] == {"up": "w", "down": "s", "left": "a", "right": "d"}
    client.get("/api/memory")  # 控制器那边没变时，再读也不会被模型的旧说法盖回去
    assert json.loads(f.read_text())["info"]["move_keys"]["up"] == "w"

    client.delete("/api/memory/apps/练习斗地主甲")
    assert "练习斗地主甲" not in client.get("/api/memory").json()["rules"]


def _undo(client, got):  # noqa: F811
    assert got.status_code == 200 and got.json().get("undo"), got.text
    return client.post("/api/commands/run", json={"id": "action.undo", "args": {"id": got.json()["undo"]}})


def test_deleting_memory_is_one_click_and_can_be_undone(client):  # noqa: F811
    """记忆窗里删一条、删整个应用：点一下就删，提示里的「撤销」原样放回来（游戏经历文件也挪回来）。"""
    from cyber_worker.engine.things import ThingBook
    app = stores(client)
    run = lambda cmd, **a: client.post("/api/commands/run", json={"id": cmd, "args": a})  # noqa: E731
    _undo(client, run("memory.delete", i=0))
    assert [a["content"] for a in client.get("/api/memory").json()["about"]] == ["用户住北京", "外卖不要香菜"]
    _undo(client, run("lesson.delete", program="QQ", i=0))
    assert client.get("/api/memory").json()["lessons"][0]["situation"] == "群名会被截断"
    app.thing_store = InMemoryStore()
    ThingBook(app.thing_store).learn("贪吃蛇", "(1,2,3)", by="seen", kind="奖励", name="苹果")
    know = app.config.paths.user_data / "game" / "knowledge"
    know.mkdir(parents=True, exist_ok=True)
    (know / "贪吃蛇.grid_move.transitions.jsonl").write_text("{}")
    _undo(client, run("memory.forget_app", program="贪吃蛇"))
    got = client.get("/api/memory").json()
    assert [t["name"] for t in got["things"] if t["program"] == "贪吃蛇"] == ["苹果"]
    assert (know / "贪吃蛇.grid_move.transitions.jsonl").exists()
