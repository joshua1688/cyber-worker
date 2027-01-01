"""恢复出厂设置：只有能做的外壳开着才给点；助手点不了；点了以后外壳来取现状时才知道。"""
from cyber_worker.studio import commands
from cyber_worker.studio.factory_reset import LEAD, SHELL_GONE, FactoryReset, size


def run(client):
    return client.post("/api/commands/run", json={"id": "app.reset", "args": {}})


def test_needs_the_desktop_shell(client):
    client.get("/api/desktop")  # 别的页面来问的不算
    assert client.get("/api/settings").json()["can_reset"] is False
    got = run(client)
    assert got.status_code >= 400 and "打开「赛博打工人」" in got.json()["detail"]
    client.get("/api/desktop?can_reset=true")
    assert client.get("/api/desktop/reset").json() == {"state": "none"}
    assert client.get("/api/settings").json()["can_reset"] is True
    assert run(client).status_code == 200
    assert client.get("/api/desktop/reset").json() == {"state": "asked"}


def test_shell_hears_it_once_the_page_has_moved_on():
    now = [0.0]
    r = FactoryReset(clock=lambda: now[0])
    assert r.poll() is False
    r.ask()
    assert r.poll() is False
    now[0] = LEAD
    assert r.poll() is True
    now[0] += SHELL_GONE
    assert r.possible() is False


def test_the_assistant_can_only_open_the_window():
    catalog = commands.load()
    assert catalog["app.reset"].agent is False and catalog["app.reset_ask"].agent is True


def test_size_counts_every_file(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x").write_bytes(b"123")
    (tmp_path / "y").write_bytes(b"45")
    assert size(tmp_path) == 5
