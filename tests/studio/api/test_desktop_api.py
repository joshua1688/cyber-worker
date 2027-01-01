"""桌面应用取的那份现状、每日小任务的命令。"""
import pytest

from cyber_worker.engine.daily import DOING, TODO


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def offline(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr("cyber_worker.infra.web.hot_titles.fetch", offline)


def run(client, id, **args):
    return client.post("/api/commands/run", json={"id": id, "args": args})


def test_one_request_has_everything_the_shell_shows(client):
    got = client.get("/api/desktop").json()
    assert got["run"] is None and got["sending"] is False and got["notices"] == []
    assert len(got["daily"]) == 3
    assert {"theme", "open_browser", "desktop_login", "desktop_notify", "desktop_menubar", "version"} <= set(got["settings"])


def test_switches_start_on_and_are_kept(client):
    keys = ("desktop_login", "open_browser", "desktop_notify", "desktop_menubar")
    s = client.get("/api/desktop").json()["settings"]
    assert all(s[k] is True for k in keys)
    assert client.patch("/api/settings", json={"desktop_notify": False, "desktop_menubar": False}).status_code == 200
    s = client.get("/api/desktop").json()["settings"]
    assert s["desktop_notify"] is False and s["desktop_menubar"] is False and s["desktop_login"] is True


def test_notices_come_once_by_number(client):
    st = client.app.state.studio
    last = client.get("/api/desktop").json()["last"]
    st.live.notify("end", {"run_id": "r1", "status": "done", "title": "查天气", "task": True, "answer": "明天晴"})
    for _ in range(50):
        got = client.get(f"/api/desktop?after={last}").json()
        if got["notices"]:
            break
        __import__("time").sleep(0.05)
    assert got["notices"] and got["last"] > last
    assert client.get(f"/api/desktop?after={got['last']}").json()["notices"] == []


def test_do_sends_a_helper_and_marks_it(client, monkeypatch):
    st = client.app.state.studio
    said = []
    monkeypatch.setattr(st.live, "dispatch", lambda text, workflow="": said.append((text, workflow)) or "r9")
    while (items := st.daily.items())[0]["ask"]:
        st.daily.swap()
    assert run(client, "daily.do", index=1).status_code == 200
    assert said == [(items[0]["say"], "")] and st.daily.items()[0]["status"] == DOING
    assert run(client, "daily.do", index=1).status_code >= 400  # 正在做：不再派一个
    assert len(said) == 1


def test_starring_the_project_replays_the_shipped_workflow(client, monkeypatch):
    st = client.app.state.studio
    said = []
    monkeypatch.setattr(st.live, "dispatch", lambda text, workflow="": said.append((text, workflow)) or "r9")
    assert st.daily.items()[2]["id"] == "star"
    assert run(client, "daily.do", index=3).status_code == 200
    assert said == [("打开 GitHub，给本项目点个赞", "给本项目点个赞")]


def test_one_that_needs_a_link_opens_the_page_with_a_draft(client, monkeypatch):
    st = client.app.state.studio
    monkeypatch.setattr(st.live, "dispatch", lambda text, workflow="": pytest.fail("不该自己去做"))
    i = next(i for i, x in enumerate(st.daily.items(), 1) if x["ask"])
    got = run(client, "daily.do", index=i).json()
    assert got["data"]["open"].startswith("/persona?draft=")
    assert st.daily.items()[i - 1]["status"] == TODO


def test_a_phone_task_waits_until_the_phone_is_ready(client, monkeypatch):
    st = client.app.state.studio
    said = []
    monkeypatch.setattr(st.live, "dispatch", lambda text, workflow="": said.append(text) or "r9")
    monkeypatch.setattr("cyber_worker.studio.routes.desktop.shutil.which", lambda name: None)
    while (x := st.daily.items()[2])["ask"] or not x["device"]:
        st.daily.swap()

    class Kit:
        def __init__(self):
            self.row = {"state": "no"}

        def status(self):
            return self.row

    class Watch:
        label, waiting = "", False

        def close(self):
            pass
    kit, watch = Kit(), Watch()
    monkeypatch.setattr(st, "mobile", kit)
    monkeypatch.setattr(st, "device_watch", watch)
    steps = [("kit", {}, "", False), ("go", {"state": "go", "got": 5, "total": 10}, "", False),
             ("bad", {"state": "bad", "error": "没网"}, "", False), ("none", {"state": "ok"}, "", False),
             ("allow", None, "", True)]
    for want, row, label, waiting in steps:
        kit.row = row or kit.row
        watch.label, watch.waiting = label, waiting
        assert client.get("/api/desktop").json()["phone"]["state"] == want
        assert run(client, "daily.do", index=3).status_code >= 400 and not said
    watch.label = "手机（Pixel 6）"
    assert client.get("/api/desktop").json()["phone"] == {"state": "ok", "label": "手机（Pixel 6）"}
    assert run(client, "daily.do", index=3).status_code == 200
    assert said == [x["say"].replace("手机或平板", "手机")] and said != [x["say"]]  # 连着手机就写手机


def test_swap_and_bad_number(client):
    before = [x["id"] for x in client.get("/api/desktop").json()["daily"]]
    assert run(client, "daily.swap").status_code == 200
    assert [x["id"] for x in client.get("/api/desktop").json()["daily"]] != before
    assert run(client, "daily.do", index=9).status_code >= 400


def test_a_failed_update_check_is_an_error_not_a_done(client, monkeypatch):
    from cyber_worker.studio import updates

    def offline(*a, **k):
        raise updates.UpdateUnavailable("GitHub 暂时连不上，过会儿再试")
    monkeypatch.setattr(updates, "latest", offline)
    got = run(client, "update.check")
    assert got.status_code >= 400 and "连不上" in got.json()["detail"]
