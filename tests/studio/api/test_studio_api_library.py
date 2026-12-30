"""Apps, packs, audit and recordings."""

import shutil

import pytest
from studio_fakes import (
    WS,
    _record_two_windows,
    new_workflow,
    saved_with_anchor,
)


def test_save_renames_when_library_already_has_same_name(client):
    first = client.post(f"/api/workflows/{new_workflow(client)['id']}/commit").json()
    second = client.post(f"/api/workflows/{new_workflow(client)['id']}/commit").json()
    assert first["id"] == "demo/workflows/comment.yaml"
    assert second["id"] == "demo/workflows/comment-2.yaml"
    assert [first["workflow"]["name"], second["workflow"]["name"]] == ["comment", "comment-2"]


def test_pack_export_then_import_renames_same_name_workflows(client, tmp_path):
    saved = saved_with_anchor(client)
    new_workflow(client, "草稿")  # 草稿不进包
    r = client.get("/api/packs/demo")
    assert r.status_code == 200
    assert "demo.cwpack" in r.headers["content-disposition"]

    # 本机已经有同名工作流：导入的自动加 -2，原来的不动
    imported = client.post("/api/packs", content=r.content).json()
    assert imported == {"platform": "demo", "title": "Demo", "ids": ["demo/workflows/comment-2.yaml"]}
    lib = tmp_path / "user_data/platforms/demo/workflows"
    assert sorted(p.name for p in lib.iterdir()) == [
        "comment-2.anchors", "comment-2.pages.yaml", "comment-2.png", "comment-2.yaml",  # 参考截图跟着导出、改名
        "comment.anchors", "comment.pages.yaml", "comment.png", "comment.yaml"]
    d = client.get(f"/api/workflows/{imported['ids'][0]}/detail").json()
    assert client.get(d["pages"]["页面1"][0]["url"]).status_code == 200  # 锚点图跟着改了名
    assert client.get(d["frames"]["reference"]["main"]["url"]).status_code == 200
    assert d["workflow"]["name"] == "comment-2"
    assert not list((tmp_path / "user_data").glob(".import-*"))  # 临时目录清掉了
    assert saved["id"] in [s["id"] for s in client.get("/api/workflows").json()]


def test_pack_import_into_fresh_platform(client, tmp_path):
    saved_with_anchor(client)
    data = client.get("/api/packs/demo").content
    shutil.rmtree(tmp_path / "user_data/platforms/demo")
    assert client.post("/api/packs", content=data).json()["ids"] == ["demo/workflows/comment.yaml"]


def test_pack_errors(client, tmp_path):
    assert client.get("/api/packs/demo").status_code == 404  # 还没有保存的工作流
    assert client.get("/api/packs/..").status_code in (400, 404)
    r = client.post("/api/packs", content=b"garbage")
    assert r.status_code == 400 and "cwpack" in r.json()["detail"]
    assert client.post("/api/packs", content=b"").status_code == 400
    assert not list((tmp_path / "user_data").glob(".import-*"))


def test_old_unused_images_are_cleaned_up_after_a_few_days(client, tmp_path):
    """没人引用、而且放了好几天的旧图（重新录制留下的 s01-2.png 之类、清出去很久的页面）启动时删掉；
    还在用的、刚产生的（撤销还要用）不动。"""
    import time as _time

    from cyber_worker.studio.state import GARBAGE_AGE, collect_garbage

    r = _record_two_windows(client)
    sid = r["id"]
    st = client.app.state.studio
    path = st.workflow_path(sid)
    stale = path.parent / "comment.shots/s01-9.png"
    stale.write_bytes((path.parent / r["workflow"]["steps"][0]["shot"]).read_bytes())
    assert collect_garbage(path) == 0  # 刚产生的：撤销可能还要用
    later = _time.time() + GARBAGE_AGE + 60
    assert collect_garbage(path, now=later) == 1 and not stale.exists()
    d = client.get(f"/api/workflows/{sid}/detail").json()
    assert all(client.get(s["url"]).status_code == 200 for s in d["shots"].values())  # 在用的都还在
    assert client.get(d["frames"]["reference"]["main"]["url"]).status_code == 200


def test_audit_screenshots_are_served_as_webp(client):
    """执行后的截图是 .webp：审计页能直接打开；别的类型照样拒绝。"""
    d = new_workflow(client)
    client.post("/api/record/start", json={"workflow_id": d["id"], "record_delays": False})
    client.post("/api/record/stop")
    with client.websocket_connect(WS) as ws:
        client.post(f"/api/workflows/{d['id']}/run", json={"dry_run": True})
        while ws.receive_json().get("state") != "done":
            pass
    day = client.get("/api/tasks/days").json()[0]["day"]
    one = client.get("/api/tasks", params={"day": day}).json()["tasks"][0]
    steps = client.get(f"/api/tasks/{one['id']}").json()["steps"]
    r = client.get(f"/api/tasks/{one['id']}/shot", params={"step": next(i for i, s in enumerate(steps) if s["pic"])})
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert client.get("/api/file?path=state.db").status_code == 400


@pytest.mark.parametrize("before", ["flows", "templates"])
def test_dirs_with_an_old_name_become_workflows(client, tmp_path, before):
    """改名以前，工作流放在 flows/（更早是 templates/）下：启动时挪成 workflows/；已经有了就一个个挪，同名的不覆盖。
    以前的链接（qq/flows/x.yaml）照样能打开。"""
    sid = client.post(f"/api/workflows/{new_workflow(client)['id']}/commit").json()["id"]
    lib = tmp_path / "user_data/platforms/demo"
    (lib / "workflows").rename(lib / before)  # 装成改名以前的样子
    other = tmp_path / "user_data/platforms/wx"
    (other / before).mkdir(parents=True)
    (other / "workflows").mkdir()
    (other / before / "a.yaml").write_text("x")
    (other / before / "b.yaml").write_text("old")
    (other / "workflows" / "b.yaml").write_text("new")

    assert client.app.state.studio.migrate_layout() == 2
    assert (lib / "workflows" / "comment.yaml").exists() and not (lib / before).exists()
    assert (other / "workflows" / "a.yaml").exists() and (other / "workflows" / "b.yaml").read_text() == "new"
    assert (other / before / "b.yaml").read_text() == "old"  # 同名的留着，不覆盖
    assert client.get(f"/api/workflows/{sid.replace('/workflows/', f'/{before}/')}/detail").status_code == 200


def test_delete_app_goes_to_trash_and_can_be_undone(client, tmp_path):
    """删除整个应用：挪进回收站（不在应用列表里了），撤销就原样放回来；工作流库里又有同名应用时不覆盖；
    回收站里放了 7 天以上的，studio 启动时清掉。"""
    from datetime import datetime, timedelta

    sid = client.post(f"/api/workflows/{new_workflow(client)['id']}/commit").json()["id"]
    r = client.delete("/api/apps/demo").json()
    assert r["platform"] == "demo" and r["workflows"] == 1
    trash = tmp_path / "user_data/.trash" / r["trash"]
    assert trash.is_dir() and not (tmp_path / "user_data/platforms/demo").exists()
    assert client.get("/api/apps").json() == []

    assert client.post("/api/apps/restore", json={"trash": r["trash"]}).json() == {"platform": "demo"}
    assert [m["id"] for m in client.get("/api/apps").json()[0]["workflows"]] == [sid]

    # 删了以后又建了个同名应用：撤销不覆盖它
    r2 = client.delete("/api/apps/demo").json()
    client.post(f"/api/workflows/{new_workflow(client)['id']}/commit")
    assert client.post("/api/apps/restore", json={"trash": r2["trash"]}).status_code == 409
    assert client.post("/api/apps/restore", json={"trash": "../platforms"}).status_code == 404
    assert client.delete("/api/apps/nope").status_code == 404

    # 过期清理
    st = client.app.state.studio
    st.collect_garbage(now=(datetime.now() + timedelta(days=8)).timestamp())
    assert not (tmp_path / "user_data/.trash" / r2["trash"]).exists()
