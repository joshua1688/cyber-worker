"""Studio API: flows, drafts, saving, settings, pages and startup."""

import pytest
from studio_fakes import (
    WS,
    FakeOcr,
    new_flow,
)

from cyber_worker.config import Config
from cyber_worker.flow.vision.ocr import TextBox


def test_new_flow_is_a_draft_until_saved(client, tmp_path):
    d = new_flow(client)
    assert d["id"] == "_draft/demo/flows/comment.yaml" and d["draft"] is True
    assert d["frames"]["reference"]["main"]["url"].startswith("/api/file?path=drafts/demo/flows/comment.png")
    assert client.get(d["frames"]["reference"]["main"]["url"]).status_code == 200
    assert client.get("/api/flows").json() == [
        {"id": d["id"], "platform": "demo", "platform_title": "demo", "name": "comment", "draft": True}]
    assert not (tmp_path / "user_data/platforms").exists()  # 流程库里还没有
    # 重名不报错，自动加序号
    again = new_flow(client)
    assert again["id"] == "_draft/demo/flows/comment-2.yaml"
    assert again["flow"]["name"] == "comment-2"  # 显示名也带序号，列表里分得清


def test_delete_removes_flow_and_its_own_files(client, tmp_path):
    d = new_flow(client)
    sid = d["id"]
    client.post(f"/api/flows/{sid}/capture")
    client.post(f"/api/flows/{sid}/anchors", json={"page": "页面1", "x": 50, "y": 40, "w": 40, "h": 30})
    assert client.delete(f"/api/flows/{sid}/detail").status_code == 200
    assert not list((tmp_path / "user_data/drafts").rglob("*.*"))
    assert client.get("/api/flows").json() == []


def test_chinese_name_and_auto_platform(client):
    r = client.post("/api/flows", json={"name": "朋友圈 评论", "app": "WeChat.exe",
                                          "width": 400, "height": 300})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["id"] == "_draft/wechat/flows/朋友圈_评论.yaml"
    assert d["flow"]["name"] == "朋友圈 评论"
    assert client.get(d["frames"]["reference"]["main"]["url"]).status_code == 200
    saved = client.post(f"/api/flows/{d['id']}/commit").json()
    assert saved["id"] == "wechat/flows/朋友圈_评论.yaml"
    assert client.get("/api/flows").json() == [
        {"id": saved["id"], "platform": "wechat", "platform_title": "WeChat.exe", "name": "朋友圈 评论", "draft": False}]
    again = client.post("/api/flows", json={"name": "朋友圈 评论", "app": "WeChat.exe",
                                              "width": 400, "height": 300}).json()
    assert again["flow"]["name"] == "朋友圈 评论-2"


def test_rejects_path_traversal(client):
    new_flow(client)
    assert client.get("/api/flows/../../state.db/detail").status_code in (400, 404)
    assert client.get("/api/file", params={"path": "../secret.png"}).status_code == 400
    assert client.post("/api/flows", json={"platform": "../x", "name": "a", "app": "A",
                                             "width": 1, "height": 1}).status_code == 400


def test_save_validates_and_reports_problems(client):
    d = new_flow(client)
    url = f"/api/flows/{d['id']}/detail"
    flow = d["flow"]
    flow["steps"] = [{"id": "s01", "action": "type", "text": "{draft}"}]
    r = client.put(url, json=flow)
    assert r.status_code == 200
    msgs = [p["message"] for p in r.json()["problems"]]
    assert any("在哪个画面执行" in m for m in msgs)
    assert any("{draft}" in m for m in msgs)

    flow["steps"] = [{"id": "s01", "action": "teleport"}]
    assert client.put(url, json=flow).status_code == 422


def test_text_target_survives_save(client):
    """按文字找的步骤（现在只能手写 YAML）在 studio 里打开、自动保存后，locate / text_target 不能丢。"""
    d = new_flow(client)
    url = f"/api/flows/{d['id']}/detail"
    flow = d["flow"]
    flow["variables"] = ["好友"]
    flow["steps"] = [{"id": "s01", "action": "click", "x": 50, "y": 40, "locate": "text",
                      "text_target": {"text": "{好友}", "match": "contains", "region": {"x": 0, "y": 0, "w": 200, "h": 300}}}]
    saved = client.put(url, json=flow).json()
    assert client.put(url, json=saved["flow"]).status_code == 200  # 编辑器拿到什么就原样写回什么
    step = client.get(url).json()["flow"]["steps"][0]
    assert step["locate"] == "text"
    assert step["text_target"]["text"] == "{好友}" and step["text_target"]["match"] == "contains"
    assert step["text_target"]["region"] == {"x": 0, "y": 0, "w": 200, "h": 300}


def test_texts_on_the_canvas(client):
    """画布上认字：框出每段字（点），给了要找的字就标出对得上的那几段（「试找」）。"""
    d = new_flow(client)
    url = f"/api/flows/{d['id']}/texts"
    r = client.get(url, params={"frame": "reference"})
    assert r.status_code == 503 and r.json()["detail"] == "没有配置文字识别"

    client.app.state.studio.app.runner.ocr = FakeOcr(TextBox("张三", 10, 20, 40, 16, 0.99),
                                                     TextBox("张三丰", 10, 60, 50, 16, 0.98))
    r = client.get(url, params={"frame": "reference", "text": "张三"}).json()
    assert r["win"] == "main" and [b["text"] for b in r["boxes"]] == ["张三", "张三丰"] and r["hits"] == [0]
    assert r["boxes"][0] == {"text": "张三", "x": 10, "y": 20, "w": 40, "h": 16, "usable": True}
    assert client.get(url, params={"frame": "reference", "text": "张三", "match": "contains"}).json()["hits"] == [0, 1]
    assert client.get(url, params={"frame": "latest"}).status_code == 400  # 还没截过当前画面


def test_pages_served(client):
    assert "<canvas" in client.get("/").text
    assert client.get("/audit").status_code == 200
    videos = client.get("/videos")
    assert videos.status_code == 200 and "/static/videos.js" in videos.text
    old = client.get("/recordings?play=1", follow_redirects=False)  # 旧地址跳到新地址，参数保留
    assert old.status_code == 301 and old.headers["location"] == "/videos?play=1"
    fav = client.get("/favicon.ico")  # 浏览器默认会请求它，不能 404
    assert fav.status_code == 200 and "🤖" in fav.text


def test_settings_apply_immediately_and_persist(client, tmp_path):
    """设置：默认深色；改了立即生效（执行器、点执行后的等待），写进 config.toml，并推给其他标签页。"""
    s = client.get("/api/settings").json()
    assert s["theme"] == "dark" and s["record_delays"] is True and "language" not in s
    assert s["config_path"].endswith("config.toml") and s["version"]

    with client.websocket_connect(WS) as ws:
        r = client.patch("/api/settings", json={"theme": "light", "record_delays": False, "run_idle_sec": 5,
                                                "pause_on_user_input": False, "resume_after_idle_sec": 30})
        assert r.status_code == 200
        ev = ws.receive_json()
        assert ev["type"] == "settings" and ev["theme"] == "light"
    st = client.app.state.studio
    assert st.run_idle_sec == 5 and st.record_delays is False
    assert st.app.executor.pause_on_user_input is False and st.app.executor.resume_after_idle_sec == 30

    saved = Config.load(tmp_path / "config.toml")
    assert saved.studio.theme == "light" and saved.studio.run_idle_sec == 5
    assert saved.studio.record_delays is False and saved.executor.resume_after_idle_sec == 30

    assert client.patch("/api/settings", json={"theme": "pink"}).status_code == 422
    assert client.patch("/api/settings", json={"run_idle_sec": -1}).status_code == 422


def test_only_local_pages_can_talk_to_studio(client):
    """别的网页（带别的 Origin）、DNS 重绑定（Host 是别的域名）都被拒绝；本机页面照常。"""
    from starlette.websockets import WebSocketDisconnect

    assert client.get("/api/status").status_code == 200
    assert client.post("/api/panic", headers={"Origin": "http://127.0.0.1:9999"}).status_code == 200
    assert client.post("/api/panic", headers={"Origin": "http://localhost:9999"}).status_code == 200
    assert client.post("/api/panic", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/panic", headers={"Origin": "null"}).status_code == 403
    assert client.get("/api/flows", headers={"Host": "evil.example:9999"}).status_code == 403
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(WS, headers={"Origin": "https://evil.example"}):
        pass
    with client.websocket_connect(WS, headers={"Origin": "http://127.0.0.1:9999"}):
        pass


def test_build_id_changes_when_frontend_files_change(tmp_path):
    """页面靠它认出自己是旧的：前端文件改了指纹就变，没改不变。"""
    from cyber_worker.studio.server import build_id

    (tmp_path / "app.js").write_text("a", encoding="utf-8")
    first = build_id(tmp_path)
    assert build_id(tmp_path) == first
    (tmp_path / "app.js").write_text("ab", encoding="utf-8")
    assert build_id(tmp_path) != first
