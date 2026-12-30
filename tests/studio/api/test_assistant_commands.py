"""助手改软件里的东西（经真的接口）：外部服务列得出编号、不带密钥；本事、画面上的东西、监控、作息、配图能改能撤。"""
import pytest

from cyber_worker.automation.schema import Workflow
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore


@pytest.fixture
def reg(client, tmp_path):
    st, conn = client.app.state.studio, connect(tmp_path / "records.db")
    for kind in ("memory", "lesson", "thing"):
        setattr(st.app, f"{kind}_store", SqliteRecordStore(conn, kind))
    st.persona.store = SqliteRecordStore(conn, "persona")
    return st.actions


def test_services_are_listed_with_ids_and_without_secrets(client, reg):
    r = client.patch("/api/stream", json={"key": "sk-secret-123456"})
    assert r.status_code == 200
    said = reg.query("services")
    assert "推流码填了" in said and "sk-secret" not in said and "123456" not in said
    assert "助手问你问题" in said and "ask" not in said  # 只有名字，没有内部编号
    assert "哔哩哔哩" in said and "推送：还没接" in said


def test_recordings_edits_and_hotkeys_can_be_asked(client, reg):
    assert reg.query("recordings") == "还没有录像" and reg.query("edits") == "还没有剪好的视频"
    assert "全局快捷键" in reg.query("settings")


def test_a_hotkey_can_be_changed_and_put_back(client, reg):
    got = reg.run("hotkey.set", {"which": "record", "combo": "ctrl+alt+k"})
    assert got["card"]["rows"][0]["after"] == "ctrl+alt+k"
    assert reg.undo(got["card"]["id"])
    with pytest.raises(ValueError):
        reg.run("hotkey.set", {"which": "record", "combo": "k"})


def test_lessons_and_memory_are_edited_by_words_with_undo(client, reg):
    app = client.app.state.studio.app
    app.lesson_store.save([{"situation": "搜不到人", "action": "换群名搜"}, {"situation": "弹窗挡住", "action": "按 Esc"}], "QQ")
    assert "搜不到人" in reg.query("lessons")
    got = reg.run("lesson.edit", {"words": "搜不到", "action": "换备注名搜"})
    assert app.lesson_store.load("QQ")[0]["action"] == "换备注名搜"
    reg.undo(got["card"]["id"])
    got = reg.run("lesson.forget", {"words": "弹窗"})
    assert len(app.lesson_store.load("QQ")) == 1
    reg.undo(got["card"]["id"])
    assert len(app.lesson_store.load("QQ")) == 2
    with pytest.raises(ValueError, match="没找到"):
        reg.run("lesson.forget", {"words": "没有这条"})


def test_monitor_timing_is_changed_with_undo_and_live_needs_a_still_window(client, reg):
    st = client.app.state.studio
    path = st.user_data / "platforms/qq/workflows/家庭群.yaml"
    path.parent.mkdir(parents=True)
    Workflow.model_validate({"name": "家庭群", "platform": "qq", "window": {"app": "QQ", "width": 800, "height": 600},
                         "auto": {"when": "every", "every_minutes": 30}, "steps": [
                             {"id": "s01", "action": "click", "x": 1, "y": 1},
                             {"id": "s02", "action": "read", "x": 0, "y": 0, "w": 90, "h": 90}]}).dump(path)
    got = reg.run("monitor.set", {"name": "家庭群", "minutes": 10})
    assert Workflow.load(path).auto.every_minutes == 10 and "每 10 分钟" in got["say"]
    reg.undo(got["card"]["id"])
    assert Workflow.load(path).auto.every_minutes == 30
    for bad in ({"when": "live"}, {"minutes": 1}, {}):
        with pytest.raises(ValueError):
            reg.run("monitor.set", {"name": "家庭群", **bad})


def test_hours_and_portrait_are_saved_and_undone(client, reg):
    persona = {"name": "小明", "work": [9], "rest": [], "portrait": "🤖"}
    assert client.put("/api/persona", json={"persona": persona}).status_code == 200
    got = reg.run("persona.hours", {"day": "work", "hours": "9-12"})
    assert client.get("/api/persona").json()["persona"]["work"] == [9, 10, 11]
    reg.undo(got["card"]["id"])
    assert client.get("/api/persona").json()["persona"]["work"] == [9]
    reg.run("persona.portrait", {"emoji": "🐱"})
    assert client.get("/api/persona").json()["persona"]["portrait"] == "🐱"
    with pytest.raises(ValueError):
        reg.run("persona.portrait", {"emoji": "猫"})


def test_things_on_screen_are_corrected_by_name(client, reg):
    from cyber_worker.engine.things import ThingBook
    store = client.app.state.studio.app.thing_store
    ThingBook(store).learn("贪吃蛇", "s1", name="石头", kind="障碍", by="model")
    assert "石头" in reg.query("things")
    got = reg.run("thing.edit", {"name": "石头", "kind": "危险"})
    assert store.load("贪吃蛇")[0]["kind"] == "危险"
    reg.undo(got["card"]["id"])
    assert store.load("贪吃蛇")[0]["kind"] == "障碍"
    got = reg.run("thing.forget", {"name": "石头"})
    assert reg.query("things") == "还没记着画面上的东西"
    reg.undo(got["card"]["id"])
    assert "石头" in reg.query("things")


def test_a_remembered_fact_is_reworded_and_put_back(client, reg):
    store = client.app.state.studio.app.memory_store
    store.save([{"id": 1, "kind": "about", "content": "用户喜欢喝茶"}])
    got = reg.run("memory.edit", {"value": "喝茶", "new": "用户喜欢喝咖啡"})
    assert store.load()[0]["content"] == "用户喜欢喝咖啡"
    reg.undo(got["card"]["id"])
    assert store.load()[0]["content"] == "用户喜欢喝茶"
