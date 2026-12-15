"""QQ 官方机器人：被动回复带用户那条的编号、次数用完就不再带；字合成一条；网址被拒去掉再发；收消息分私聊 / 群。"""
import json

import pytest

from cyber_worker.engine.ports.notify import Button, Notice, NotifyError
from cyber_worker.infra.notify import platforms, qq


@pytest.fixture
def bot(monkeypatch):
    calls = []

    def fake(method, url, body=None, **kw):
        calls.append((method, url, body))
        if url == qq.TOKEN_URL:
            return {"access_token": "tok", "expires_in": "7200"}
        if url.endswith("/files"):
            return {"file_info": "info-1"}
        return {"id": f"m{len(calls)}"}
    monkeypatch.setattr(qq, "call", fake)
    b = qq.QQBot("1020", "sec", "c2c:u1")
    b.calls = calls
    return b


def sent(b):
    return [(url.removeprefix(qq.API), body) for m, url, body in b.calls if m == "POST" and url != qq.TOKEN_URL]


def test_platform_is_offered_and_builds_a_qq_bot():
    assert "qq" in [p.id for p in platforms.PLATFORMS]
    assert isinstance(platforms.build("qq", {"app_id": "1", "app_secret": "s"}), qq.QQBot)


def test_a_reply_carries_the_users_message_id_and_bubbles_go_in_one_message(bot):
    bot._dispatch("C2C_MESSAGE_CREATE", {"id": "in1", "author": {"user_openid": "u1"}, "content": " 你好 "})
    bot.send(Notice("done", "", bubbles=("第一句", "第二句"), buttons=(Button("下载", "1"), Button("算了", "2"))))
    (path, body), = sent(bot)
    assert path == "/v2/users/u1/messages"
    assert body["msg_id"] == "in1" and body["msg_seq"] == 1
    assert "第一句" in body["content"] and "第二句" in body["content"] and "「1」「2」" in body["content"]


def test_after_five_replies_it_stops_using_the_message_id(bot):
    bot._last["c2c:u1"] = ["in1", __import__("time").time(), 0]
    for i in range(6):
        bot.send(Notice("done", "", text=f"第{i}条"))
    bodies = [b for _, b in sent(bot)]
    assert [("msg_id" in b) for b in bodies] == [True] * 5 + [False]


def test_a_rejected_link_is_sent_again_without_it(bot, monkeypatch):
    real = bot._post
    tries = []

    def post(target, body, label):
        tries.append(body["content"])
        if "https://" in body["content"]:
            raise NotifyError(qq.NO_LINKS)
        real(target, body, label)
    monkeypatch.setattr(bot, "_post", post)
    bot.send(Notice("done", "", text="看这里 https://example.com/a 好了"))
    assert len(tries) == 2 and "https://" not in tries[1] and "好了" in tries[1]


def test_group_at_messages_bind_the_group_and_images_are_uploaded_then_sent(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(qq, "call", lambda m, url, body=None, **kw: calls.append((url, body)) or (
        {"access_token": "t", "expires_in": 7200} if url == qq.TOKEN_URL else {"file_info": "fi"} if url.endswith("/files")
        else {"id": "x"}))
    bound, heard = [], []
    b = qq.QQBot("1", "s", on_bind=bound.append)
    b._on_message = heard.append
    b._dispatch("GROUP_AT_MESSAGE_CREATE", {"id": "g1", "group_openid": "G", "content": " 帮我查天气"})
    assert bound == ["group:G"] and heard[0].text == "帮我查天气" and heard[0].msg_id == "g1"
    pic = tmp_path / "a.jpg"
    pic.write_bytes(b"\xff\xd8 picture")
    b.send(Notice("done", "", text="看图", images=(str(pic),)))
    urls = [u.removeprefix(qq.API) for u, _ in calls if u != qq.TOKEN_URL]
    assert urls[-2:] == ["/v2/groups/G/files", "/v2/groups/G/messages"]
    assert calls[-1][1]["media"] == {"file_info": "fi"} and calls[-1][1]["msg_type"] == 7


def test_an_api_error_body_becomes_one_plain_sentence(monkeypatch):
    def fail(m, url, body=None, **kw):
        if url == qq.TOKEN_URL:
            return {"access_token": "t", "expires_in": 7200}
        raise NotifyError("平台返回错误 400：" + json.dumps({"code": 22009, "message": "消息中包含url"}))
    monkeypatch.setattr(qq, "call", fail)
    with pytest.raises(NotifyError, match=qq.NO_LINKS):
        qq.QQBot("1", "s", "c2c:u")._api("POST", "/v2/users/u/messages", {})


class FakeSocket:
    def __init__(self, frames):
        self.frames, self.out = list(frames), []

    def recv(self, timeout=None):
        if not self.frames:
            raise TimeoutError
        f = self.frames.pop(0)
        if f is TimeoutError:
            raise TimeoutError
        return json.dumps(f)

    def send(self, text):
        self.out.append(json.loads(text))


def test_gateway_logs_in_beats_hears_and_resumes_after_a_reconnect(bot):
    heard = []
    bot._on_message = heard.append
    ws = FakeSocket([{"op": 10, "d": {"heartbeat_interval": 10}}, TimeoutError,
                     {"op": 0, "s": 1, "t": "READY", "d": {"session_id": "S"}},
                     {"op": 0, "s": 2, "t": "C2C_MESSAGE_CREATE", "d": {"id": "in", "author": {"user_openid": "u1"},
                                                                         "content": "在吗"}},
                     {"op": 7}])
    bot._session_loop(ws)
    assert ws.out[0]["op"] == 2 and ws.out[0]["d"]["intents"] == qq.INTENTS
    assert ws.out[1] == {"op": 1, "d": None}
    assert heard[0].text == "在吗" and bot._session == "S" and bot._seq == 2
    again = FakeSocket([{"op": 10, "d": {"heartbeat_interval": 10}}, {"op": 7}])
    bot._session_loop(again)
    assert again.out[0] == {"op": 6, "d": {"token": "QQBot tok", "session_id": "S", "seq": 2}}
