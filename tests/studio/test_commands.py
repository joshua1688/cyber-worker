"""命令（docs/commands.md）：登记、参数检查、页面命令的回执、按钮调后台命令。"""
import threading

import pytest

from cyber_worker.studio import commands
from cyber_worker.studio.commands.bridge import PageBridge


def test_every_command_is_registered_once_with_a_known_risk_and_scope():
    got = commands.load()
    assert {"live.take", "live.give_back", "live.view", "stream.start", "stream.stop", "page.open"} <= set(got)
    for spec in got.values():
        assert spec.risk in commands.RISK and spec.scope in commands.SCOPES and spec.title
    with pytest.raises(ValueError, match="两次"):
        commands.command("live.view", "又一个")(lambda ctx, a: None)


def test_arguments_follow_the_schema_and_unknown_ones_are_dropped():
    schema = commands.load()["live.view"].params
    assert commands.check_args(schema, {"size": "full", "x": 1}) == {"size": "full"}
    with pytest.raises(ValueError, match="只能是"):
        commands.check_args(schema, {"size": "huge"})
    with pytest.raises(ValueError, match="缺参数"):
        commands.check_args(schema, {})
    assert commands.check_args({"properties": {"n": {"type": "integer"}}}, {"n": "3"}) == {"n": 3}
    assert "size（" in commands.describe(schema) and "全屏" in commands.describe(schema)


def test_a_page_command_waits_for_the_first_ack_and_says_when_no_page_answers():
    sent = []
    bridge = PageBridge(sent.append, wait=2)

    def page():
        while not sent:
            pass
        key = sent[0]["key"]
        assert bridge.ack(key, True, say="好了")
        assert not bridge.ack(key, True, say="第二个标签页")  # 只认第一个回执

    threading.Thread(target=page).start()
    assert bridge.send("live.view", {"size": "full"}) == "好了"
    assert sent[0]["type"] == "command" and sent[0]["id"] == "live.view"
    with pytest.raises(ValueError, match="页面没开着"):
        PageBridge(lambda e: None, wait=0.05).send("page.open", {"page": "videos"})
    failing = PageBridge(lambda e: failing.ack(e["key"], False, error="这一页打不开设置"), wait=1)
    with pytest.raises(ValueError, match="打不开设置"):
        failing.send("page.open", {"page": "settings"})


def test_a_page_that_moves_first_gets_longer_to_answer():
    bridge = PageBridge(lambda e: threading.Thread(target=page, args=(e,)).start(), wait=0.2)

    def page(e):
        assert e["home"] == "videos"
        bridge.moving(e["key"])
        threading.Event().wait(0.5)  # 新页面加载完才回
        bridge.ack(e["key"], True, say="在放")

    assert bridge.send("video.play", {"name": "a"}, home="videos") == "在放"


def test_show_commands_follow_the_user_and_player_controls_stay_with_the_player():
    from cyber_worker.studio.actions import Registry
    from cyber_worker.studio.commands.bridge import NoPage

    class Bridge:
        def send(self, cid, args, home=""):
            if cid == "video.control":
                assert home == ""
                raise NoPage("没有页面")
            return home

    reg = object.__new__(Registry)
    reg.actions = {k: commands.bind(v, reg) for k, v in commands.load().items()}
    reg.bridge = Bridge()
    assert reg.page("video.play", {}) == "videos" and reg.page("audit.view", {}) == "audit"
    assert reg.page("live.view", {}) == ""
    with pytest.raises(ValueError, match="没有在放的视频"):
        reg.page("video.control", {"do": "pause"})
