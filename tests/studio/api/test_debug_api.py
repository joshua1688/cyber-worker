"""调试模式的检查：关着时没有这个入口；开着时重放出处核对，只回结果。"""


def test_the_source_check_can_be_replayed_in_debug_mode_only(client):
    body = {"answer": "一天 50 根[1]。", "sources": [{"url": "https://a.example/1", "text": "一天 50 根。"}]}
    config = client.app.state.studio.app.config.studio
    config.debug_mode = False
    assert client.post("/api/debug/attribution", json=body).status_code == 404
    config.debug_mode = True
    got = client.post("/api/debug/attribution", json=body).json()
    assert got["checked"] == ["一天 50 根。"] and got["found"] == [] and got["answer"] == body["answer"]
