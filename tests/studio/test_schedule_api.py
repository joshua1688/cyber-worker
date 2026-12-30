"""定时页的接口：列表（带待审核几条）、开关、删除；页面送来写回复用的人格。"""
import json
import random

import pytest
from fakes import FakeActivity, FakeHotkeys, FakeIO
from fastapi.testclient import TestClient
from helpers import pattern, screen_with
from studio_fakes import fake_clicks, fake_listen, win_config

from cyber_worker.automation.executor import Executor
from cyber_worker.automation.io.hotkeys import HotkeyManager
from cyber_worker.automation.runner import Runner
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.bootstrap import App
from cyber_worker.engine.ports.review import ReviewItem
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue
from cyber_worker.infra.sqlite.schedule_store import SqliteScheduleStore
from cyber_worker.studio.server import create_app


@pytest.fixture
def client(tmp_path):
    io = FakeIO(lambda: screen_with(pattern()))
    data = tmp_path / "user_data"
    conn = connect(data / "state.db")
    storage, audit = ScreenshotStorage(data / "screenshots"), SqliteAuditStore(conn)
    executor = Executor(FakeActivity(), poll_interval=0.01)
    app = App(config=win_config(data), io=io, activity=executor.activity, storage=storage, audit=audit,
              runner=Runner(io, storage, audit, rng=random.Random(0), sleep=lambda s: None), executor=executor,
              listen=fake_listen, wait_click=fake_clicks(), hotkeys=HotkeyManager(FakeHotkeys(), platform="win32"),
              config_path=tmp_path / "config.toml")
    app.review, app.schedule = SqliteReviewQueue(conn), SqliteScheduleStore(conn)
    app.persona_store, app.memory_store = SqliteRecordStore(conn, "persona"), SqliteRecordStore(conn, "memory")
    with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as c:
        c.app_, c.data = app, data
        yield c
    executor.shutdown()


def test_list_toggle_and_delete(client):
    sched = client.app.state.studio.scheduler
    job = sched.add("看家庭群", "看一下家庭群有没有新消息", every=30)
    client.app_.review.add(ReviewItem(0, "", "automation", "QQ", "家庭群 · 李四", "去的", "去不去"))
    got = client.get("/api/schedule").json()
    assert got["pending"] == 1 and got["jobs"][0]["rule"] == "每 30 分钟" and got["jobs"][0]["next_at"]
    off = client.patch(f"/api/schedule/{job.id}", json={"on": False}).json()
    assert off["on"] is False and off["next_at"] == ""
    assert client.delete(f"/api/schedule/{job.id}").json() == {"ok": True}
    assert client.get("/api/schedule").json()["jobs"] == []
    assert client.patch(f"/api/schedule/{job.id}", json={"on": True}).status_code == 404


def test_the_page_sends_the_persona_used_for_reply_drafts(client):
    body = {"name": "小张", "style": "短句为主", "interests": "摄影、徒步", "boundaries": "不聊政治", "never": ["赵老板"],
            "max_chars": 20}
    assert client.put("/api/review/persona", json=body).json() == {"ok": True}
    assert json.loads((client.data / "reply_persona.json").read_text())["never"] == ["赵老板"]
    from cyber_worker.studio.server import _reply_persona
    p = _reply_persona(client.app_, client.app.state.studio.live)
    assert (p.name, p.never_people, p.max_chars) == ("小张", ("赵老板",), 20)


PERSONA = {"name": "小张", "talk": 5, "lively": 5, "emoji": 5, "humor": 9, "reach": 5, "grit": 5, "temper": 9,
           "quirks": ["绝了"], "likes": ["摄影"], "noTopics": ["政治"], "noPeople": [], "log": []}


def test_persona_lives_on_the_server(client):
    assert client.get("/api/persona").json() == {"persona": None}
    client.put("/api/persona", json={"persona": PERSONA, "origin": "tab1"})
    assert client.get("/api/persona").json()["persona"]["name"] == "小张"


def test_assistant_changes_persona_and_undo_puts_back_only_that(client):
    client.put("/api/persona", json={"persona": PERSONA})
    reg = client.app.state.studio.actions
    got = reg.run("persona.stat", {"field": "temper", "delta": -6})
    assert got["card"]["rows"] == [{"label": "脾气", "before": "反骨", "after": "温和"}]
    assert got["card"]["title"] == "人格改了" and got["card"]["icon"] == "mask"   # 标题、图标说的是改了什么
    reg.run("persona.add", {"field": "noPeople", "value": "张三"})
    p = client.get("/api/persona").json()["persona"]
    assert p["temper"] == 3 and p["noPeople"] == ["张三"] and p["log"][0]["what"] == "你说加上不理的人「张三」"
    from cyber_worker.studio.server import _reply_persona
    assert _reply_persona(client.app_, client.app.state.studio.live).never_people == ("张三",)   # 自动拟回复也不理他
    assert client.post(f"/api/actions/undo/{got['card']['id']}").json() == {"ok": True}
    p = client.get("/api/persona").json()["persona"]
    assert p["temper"] == 9 and p["noPeople"] == ["张三"]           # 只撤了脾气那一下
    assert client.post(f"/api/actions/undo/{got['card']['id']}").status_code == 404
    assert "脾气 反骨（9/10）" in reg.query("persona")
    with pytest.raises(ValueError, match="field 只能是"):
        reg.run("persona.stat", {"field": "mood", "delta": 1})


def test_assistant_changes_settings_memory_and_schedule(client):
    reg = client.app.state.studio.actions
    app = client.app_
    got = reg.run("setting.set", {"key": "play_sounds", "value": "关"})
    assert app.config.executor.play_sounds is False
    assert got["card"]["rows"][0] == {"label": "操作音效", "before": "开", "after": "关"}
    reg.undo(got["card"]["id"])
    assert app.config.executor.play_sounds is True
    assert reg.run("setting.set", {"key": "theme", "value": "浅色"})["card"]["rows"][0]["after"] == "浅色"
    with pytest.raises(ValueError, match="key 只能是"):
        reg.run("setting.set", {"key": "llm_api_key", "value": "x"})
    mem = reg.run("memory.add", {"value": "不喜欢张三"})
    assert "不喜欢张三" in reg.query("memory")
    reg.undo(mem["card"]["id"])
    assert reg.query("memory") == "还没记住什么"
    add = reg.run("schedule.add", {"name": "看评论", "say": "看一下评论", "at": "09:00"})
    job = client.app.state.studio.scheduler.store.all()[0]
    reg.run("schedule.pause", {"id": job.id})
    assert client.app.state.studio.scheduler.store.get(job.id).on is False
    gone = reg.run("schedule.delete", {"id": job.id})
    assert gone["card"]["title"] == "定时任务删了" and gone["card"]["icon"] == "trash"
    assert client.app.state.studio.scheduler.store.all() == []
    reg.undo(gone["card"]["id"])                                   # 删掉的定时任务也能撤销回来
    assert [j.name for j in client.app.state.studio.scheduler.store.all()] == ["看评论"]
    assert add["say"].startswith("新建了定时任务")
    a = reg.run("setting.set", {"key": "play_sounds", "value": False})["card"]["id"]
    b = reg.run("setting.set", {"key": "run_chime", "value": False})["card"]["id"]
    reg.merge(a, b)                                              # 并成一张卡片：一起撤
    assert reg.undo(a) and app.config.executor.play_sounds is True and app.config.studio.run_chime is True


def test_review_send_only_what_the_user_named_and_skip_can_be_undone(client):
    reg = client.app.state.studio.actions
    queue = client.app_.review
    li = queue.add(ReviewItem(0, "", "automation", "QQ", "周末徒步群 · 李四", "去的", "去不去"))
    mom = queue.add(ReviewItem(0, "", "automation", "QQ", "家庭群 · 妈妈", "回，七点到", "晚上回来吃饭吗"))
    assert f"#{li} 给「周末徒步群 · 李四」：去的" in reg.query("review")
    with pytest.raises(ValueError, match="用户没说要发"):            # 用户说「都发了」：没点名，不能替他挑
        reg.run("review.send", {"id": li}, said="都发了吧")
    reg.run("review.send", {"id": li, "text": "去的，几点集合"}, said="把李四那条发了，改成去的几点集合")
    assert queue.get(li).status == "approved" and queue.get(li).final == "去的，几点集合"
    skip = reg.run("review.skip", {"id": mom}, said="妈妈那条不回")
    assert queue.get(mom).status == "rejected"
    reg.undo(skip["card"]["id"])
    assert queue.get(mom).status == "pending"
    with pytest.raises(ValueError, match="处理过了"):
        reg.run("review.send", {"id": li}, said=f"第{li}条发了")


def test_delete_a_video_and_switch_a_monitor(client, tmp_path):
    reg = client.app.state.studio.actions
    videos = client.data / "videos"
    videos.mkdir(parents=True)
    for stem in ("手冲咖啡入门", "海边日落"):
        (videos / stem).mkdir()
        for name in (f"{stem}.mp4", "info.json", "cover.jpg"):
            (videos / stem / name).write_text("x")
    (videos / "手冲咖啡入门" / "shots").mkdir()
    (videos / "海边日落" / "summary.json").write_text('{"overall": "傍晚在海边拍日落，最后下起小雨"}', encoding="utf-8")
    listed = reg.query("videos")
    assert "手冲咖啡入门" in listed and "总结：傍晚在海边拍日落，最后下起小雨" in listed  # 存下的总结直接给模型
    with pytest.raises(ValueError, match="没有叫"):
        reg.run("video.delete", {"name": "不存在的"})
    from unittest import mock
    bin_ = client.data / "bin"
    bin_.mkdir()
    with mock.patch("cyber_worker.automation.media.library.trash",   # 测试里不真往废纸篓里放：挪进一个假的废纸篓
                    side_effect=lambda p: __import__("shutil").move(str(p), str(bin_ / p.name)) and bin_ / p.name):
        gone = reg.run("video.delete", {"name": "手冲咖啡"})
    assert [p.name for p in videos.iterdir()] == ["海边日落"] and gone["card"]["undo"]
    reg.undo(gone["card"]["id"])                                     # 撤销：从废纸篓挪回来
    assert sorted(p.name for p in videos.iterdir()) == ["手冲咖啡入门", "海边日落"]
    import yaml
    workflows = client.data / "platforms" / "qq" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "family.yaml").write_text(yaml.safe_dump({
        "name": "看家庭群", "window": {"app": "QQ", "width": 400, "height": 600},
        "steps": [{"id": "s01", "action": "read", "x": 0, "y": 0, "w": 100, "h": 100}],
        "auto": {"on": True, "when": "every", "every_minutes": 30}}, allow_unicode=True))
    assert "看家庭群：开着" in reg.query("monitors")
    off = reg.run("monitor.off", {"name": "家庭群"})
    assert "看家庭群：关着" in reg.query("monitors")
    reg.undo(off["card"]["id"])
    assert "看家庭群：开着" in reg.query("monitors")


def test_assistant_renames_a_video_and_can_undo_it(client):
    import json
    reg = client.app.state.studio.actions
    videos = client.data / "videos"
    (videos / "index").mkdir(parents=True)
    (videos / "index" / "index.mp4").write_text("x")
    (videos / "index" / "info.json").write_text(json.dumps({"title": "index"}))
    card = reg.run("video.rename", {"name": "index", "title": "周末徒步 第一天"})["card"]
    assert [p.name for p in videos.iterdir()] == ["周末徒步 第一天"]
    assert card["rows"] == [{"label": "视频名", "before": "index", "after": "周末徒步 第一天"}]
    assert reg.undo(card["id"])
    assert [p.name for p in videos.iterdir()] == ["index"] and (videos / "index" / "index.mp4").exists()
    assert json.loads((videos / "index" / "info.json").read_text())["title"] == "index"


def test_chat_cards_follow_a_renamed_video(client):
    st = client.app.state.studio
    st.live.video_dir = videos = client.data / "videos"
    (videos / "旧名").mkdir(parents=True)
    file = (videos / "旧名" / "旧名.mp4").resolve()
    file.write_text("x")
    (file.parent / "info.json").write_text('{"title": "旧名"}')
    row = {"id": "v-1", "kind": "video", "name": "旧名", "path": str(file), "play": "旧名"}
    cards = [{"kind": "files", "items": [row]}, {"kind": "settings", "id": "c1", "rows": [{"before": "旧名", "after": "新名"}]}]
    st.live._transcript.append({"kind": "run", "at": 0, "run": {"id": "r1", "cards": cards}})
    card = st.actions.run("video.rename", {"name": "旧名", "title": "新名"})["card"]
    assert (row["play"], row["name"]) == ("新名", "新名") and row["path"].endswith("/新名/新名.mp4")
    assert cards[1]["rows"][0]["before"] == "旧名"                      # 「旧名 → 新名」是记录，不改
    st.actions.undo(card["id"])
    assert (row["play"], row["path"]) == ("旧名", str(file))


def test_assistant_groups_videos_into_a_series_and_can_undo_it(client):
    import json
    reg = client.app.state.studio.actions
    videos = client.data / "videos"
    for name in ("山野厨房 第1集", "山野厨房 第2集", "周末徒步"):
        (videos / name).mkdir(parents=True)
        (videos / name / f"{name}.mp4").write_text("x")
        (videos / name / "info.json").write_text(json.dumps({"title": name}, ensure_ascii=False))
    card = reg.run("video.series", {"names": ["山野厨房 第1集", "山野厨房 第2集"], "series": "山野厨房"})["card"]
    assert sorted(p.name for p in (videos / "山野厨房").iterdir()) == ["series.json", "山野厨房 第1集", "山野厨房 第2集"]
    assert "在剧集「山野厨房」里" in reg.query("videos")
    assert reg.undo(card["id"])                                        # 挪回原处，挪空的剧集文件夹删掉
    assert sorted(p.name for p in videos.iterdir()) == ["周末徒步", "山野厨房 第1集", "山野厨房 第2集"]


def _two_workflows(client):
    import yaml
    for platform, stem, name in (("qq", "family", "看家庭群"), ("qq", "notice", "发通知"), ("wechat", "notice", "发通知")):
        workflows = client.data / "platforms" / platform / "workflows"
        workflows.mkdir(parents=True, exist_ok=True)
        (workflows / f"{stem}.yaml").write_text(yaml.safe_dump({
            "name": name, "window": {"app": platform, "width": 400, "height": 600},
            "steps": [{"id": "s01", "action": "click", "x": 10, "y": 10}]}, allow_unicode=True))


def test_assistant_renames_describes_and_deletes_workflows_with_undo(client):
    reg = client.app.state.studio.actions
    _two_workflows(client)
    listed = reg.query("apps")
    assert "「看家庭群」（workflow=family）1 步" in listed and "没跑过" in listed
    with pytest.raises(ValueError, match="好几个对得上"):   # 两个应用里都有「发通知」：要先问是哪一个
        reg.run("workflow.rename", {"name": "发通知", "title": "群发通知"})
    with pytest.raises(ValueError, match="workflow=notice"):   # 分不出来时列出各自的区别和 workflow
        reg.run("workflow.rename", {"name": "发通知", "title": "群发通知"})
    card = reg.run("workflow.rename", {"name": "发通知", "app": "wechat", "title": "群发通知"})["card"]
    assert card["rows"][0]["after"] == "群发通知" and "「群发通知」" in reg.query("apps")
    reg.undo(card["id"])
    assert "群发通知" not in reg.query("apps")
    said = reg.run("workflow.describe", {"name": "看家庭群", "text": "每天看一眼家庭群"})
    assert "说明：每天看一眼家庭群" in reg.query("apps")
    reg.undo(said["card"]["id"])
    assert "说明" not in reg.query("apps")
    gone = reg.run("workflow.delete", {"name": "看家庭群"})
    assert "看家庭群" not in reg.query("apps") and "回收站" in gone["say"]
    reg.undo(gone["card"]["id"])                                     # 撤销：从回收站原样搬回来
    assert "「看家庭群」（workflow=family）1 步" in reg.query("apps")
    assert (client.data / "platforms" / "qq" / "workflows" / "family.yaml").exists()
    gone = reg.run("workflow.delete", {"id": "qq/workflows/family.yaml"})     # 编辑器里点删除：按编号找
    assert "看家庭群" not in reg.query("apps")


def test_assistant_deletes_an_app_and_clears_a_day_of_runs(client):
    reg = client.app.state.studio.actions
    _two_workflows(client)
    card = reg.run("app.delete", {"app": "wechat"})["card"]
    assert not (client.data / "platforms" / "wechat").exists() and "wechat" not in reg.query("apps")
    reg.undo(card["id"])
    assert (client.data / "platforms" / "wechat" / "workflows" / "notice.yaml").exists()
    assert reg.query("audit") == "最近 3 天没有运行记录"
    got = reg.run("audit.clear", {"day": "今天"})
    assert "本来就没有运行记录" in got["say"] and got["card"]["undo"] is False   # 清了找不回来：卡片上没有撤销
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        reg.run("audit.clear", {"day": "上礼拜"})


def test_two_workflows_with_the_same_name_in_one_app_are_told_apart_by_workflow(client):
    import yaml
    workflows = client.data / "platforms" / "calc" / "workflows"
    workflows.mkdir(parents=True)
    for stem, steps in (("calc", 1), ("calc-2", 3)):
        (workflows / f"{stem}.yaml").write_text(yaml.safe_dump({
            "name": "算一下", "window": {"app": "Calculator", "width": 400, "height": 600},
            "steps": [{"id": f"s0{i}", "action": "click", "x": 10, "y": 10} for i in range(1, steps + 1)]}, allow_unicode=True))
    reg = client.app.state.studio.actions
    assert "workflow=calc-2" in reg.query("apps")
    with pytest.raises(ValueError, match="3 步"):
        reg.run("workflow.rename", {"name": "算一下", "title": "算数"})
    reg.run("workflow.rename", {"name": "算一下", "workflow": "calc-2", "title": "算数"})
    assert "「算数」（workflow=calc-2）3 步" in reg.query("apps")


def test_buttons_run_server_commands_and_the_catalog_lists_them(client):
    got = client.get("/api/commands").json()["commands"]
    assert {"live.view", "stream.stop", "schedule.add"} <= {c["id"] for c in got}
    assert client.post("/api/commands/run", json={"id": "stream.stop"}).json() == {"say": "现在没在直播"}
    assert client.post("/api/commands/run", json={"id": "live.take"}).status_code == 409  # 没在干活：不能用，说为什么
    client.app.state.studio.actions.bridge._wait = 0.05
    got = client.post("/api/commands/run", json={"id": "live.view", "args": {"size": "full"}})
    assert got.status_code == 409 and "页面没开着" in got.json()["detail"]
    assert client.post("/api/commands/run", json={"id": "nope"}).status_code == 404
    assert client.post("/api/commands/ack", json={"key": "x"}).json() == {"ok": False}


def test_form_preview_create_change_whole_rule_and_undo_delete(client):
    bad = client.post("/api/schedule/preview", json={"every_minutes": 2})
    assert bad.status_code == 400 and "5 分钟" in bad.json()["detail"]
    ok = client.post("/api/schedule/preview", json={"at": "09:30", "days": [1, 3, 5]}).json()
    assert ok["rule"] and ok["next_at"][11:16] == "09:30"
    run = lambda i, **a: client.post("/api/commands/run", json={"id": i, "args": a})  # noqa: E731
    assert run("schedule.add", say="看一下家庭群", at="09:30", days=[1, 3, 5]).status_code == 200
    job = client.get("/api/schedule").json()["jobs"][0]
    assert job["days"] == "1,3,5"
    run("schedule.change", id=job["id"], say="看一下家庭群", at="08:00", whole=True)  # 每周 → 每天：周几清掉
    job = client.get("/api/schedule").json()["jobs"][0]
    assert (job["at"], job["days"]) == ("08:00", "")
    got = run("schedule.delete", id=job["id"]).json()
    assert got["undo"] and client.get("/api/schedule").json()["jobs"] == []
    run("action.undo", id=got["undo"])
    assert client.get("/api/schedule").json()["jobs"][0]["say"] == "看一下家庭群"


def test_a_post_preview_can_be_edited_given_pictures_and_only_its_own_files_are_served(client, tmp_path):
    pic = tmp_path / "sea.jpg"
    pic.write_bytes(b"\xff\xd8 not really a jpeg")
    review = client.app.state.studio.review
    i = review.add(app="微信", to="我", draft="海风吹了一下午",
                   meta={"occasion": "moments", "media": [{"kind": "image", "path": str(pic)}]})
    assert client.get(f"/api/review/{i}/file?of=media&n=0").content == pic.read_bytes()
    assert client.get(f"/api/review/{i}/file?of=media&n=1").status_code == 404
    assert client.get(f"/api/review/{i}/file?of=post&n=0").status_code == 404
    got = client.post(f"/api/review/{i}/media", content=b"video-bytes",
                      headers={"X-Name": "clip.mp4", "Content-Type": "application/octet-stream"}).json()
    assert [m["kind"] for m in got["meta"]["media"]] == ["image", "video"]
    assert client.post(f"/api/review/{i}/media", content=b"x", headers={"X-Name": "a.exe"}).status_code == 400
    client.post(f"/api/review/{i}/edit", json={"text": "就是想吹风"})
    reg = client.app.state.studio.actions
    reg.run("review.edit", {"id": i, "drop": 0}, clicked=True)
    item = review.queue.get(i)
    assert item.final == "就是想吹风" and json.loads(item.meta)["media"][0]["kind"] == "video"


def test_saying_send_right_after_the_preview_sends_the_post_just_written(client):
    review = client.app.state.studio.review
    old = review.add(app="QQ", to="张三", draft="好")
    i = review.add(app="微信", to="我", draft="周末快乐", meta={"occasion": "moments"})
    reg = client.app.state.studio.actions
    with pytest.raises(ValueError):
        reg.run("review.send", {"id": old}, said="帮我发个朋友圈；现在发")  # 不是刚写的那条：要点名
    reg.run("review.send", {"id": i, "at": "23:59"}, said="帮我发个朋友圈；晚上 23:59 发")
    assert review.queue.get(i).send_after.endswith("23:59:00")


def test_posts_written_together_can_all_be_sent_but_not_the_ones_left_out(client):
    review = client.app.state.studio.review
    ids = [review.add(app="", to="我", draft="过关", meta={"occasion": "post", "platform": p, "batch": "r1"})
           for p in ("抖音", "小红书", "B站")]
    review.put_off(ids[1])
    reg = client.app.state.studio.actions
    with pytest.raises(ValueError):
        reg.run("review.send", {"id": ids[1]}, said="发到抖音、小红书、B站；只发抖音和B站")
    for i in (ids[0], ids[2]):
        reg.run("review.send", {"id": i, "at": "23:59"}, said="发到抖音、小红书、B站；只发抖音和B站")
        assert review.queue.get(i).send_after


def test_the_pictures_of_a_post_can_be_put_in_another_order_and_back(client):
    review = client.app.state.studio.review
    media = [{"kind": "image", "path": f"/p/{n}.jpg"} for n in "abc"]
    i = review.add(app="微信", to="我", draft="海边", meta={"occasion": "moments", "media": media})
    reg = client.app.state.studio.actions
    reg.run("review.edit", {"id": i, "move": {"from": 2, "to": 0}}, clicked=True)
    assert [m["path"] for m in json.loads(review.queue.get(i).meta)["media"]] == ["/p/c.jpg", "/p/a.jpg", "/p/b.jpg"]
    assert "/p/c.jpg、/p/a.jpg、/p/b.jpg" in instruction_of(review, i)
    with pytest.raises(ValueError):
        reg.run("review.edit", {"id": i, "move": {"from": 5, "to": 0}}, clicked=True)


def instruction_of(review, i):
    from cyber_worker.engine.review import instruction
    return instruction(review.queue.get(i))


def test_a_media_click_knows_which_column_of_the_video_page_the_file_is_in(client):
    studio = client.app.state.studio
    folder = studio.user_data / "edits" / "海边一日"
    folder.mkdir(parents=True)
    (folder / "海边一日.mp4").write_bytes(b"x")
    own = studio.user_data / "review_media" / "abc.mp4"
    own.parent.mkdir(parents=True)
    own.write_bytes(b"x")
    i = studio.review.add(app="微信", to="我", draft="海边", meta={"occasion": "moments", "media": [
        {"kind": "video", "path": str(folder / "海边一日.mp4")}, {"kind": "video", "path": str(own)}]})
    where = client.post("/api/commands/run", json={"id": "review.media_where", "args": {"id": i, "n": 0}}).json()["data"]
    assert (where["kind"], where["tab"], where["id"]) == ("video", "cut", "海边一日")
    where = client.post("/api/commands/run", json={"id": "review.media_where", "args": {"id": i, "n": 1}}).json()["data"]
    assert where["tab"] == ""
