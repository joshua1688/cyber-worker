"""手机访问：没配对进不来、口令一次性会过期、配过对的只能用助手小窗要用的、移除马上失效。"""
import asyncio
import json
import re
import stat
from pathlib import Path

import pytest
from fastapi import FastAPI, Request, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.protocol import State

from cyber_worker.studio import phone_access
from cyber_worker.studio.guard import LocalOnly
from cyber_worker.studio.phone_access import COOKIE, PhoneAccess, PhoneBook, phone_name

HOST = "192.168.1.5:9443"
BASE = f"https://{HOST}"


def _app() -> FastAPI:
    api = FastAPI()

    @api.get("/m")
    @api.get("/pair")
    @api.get("/static/a.js")
    @api.get("/api/settings")
    def page(request: Request):
        return {"cookie": request.headers.get("cookie"), "host": request.headers["host"]}

    @api.post("/api/commands/run")
    async def run(request: Request):
        return await request.json()

    @api.websocket("/ws")
    async def ws(socket: WebSocket):
        await socket.accept()
        while True:
            await socket.send_text(await socket.receive_text())

    api.add_middleware(LocalOnly)
    return api


@pytest.fixture
def access(tmp_path, monkeypatch):
    got = PhoneAccess(_app(), tmp_path, computer=lambda: "书房的电脑")
    monkeypatch.setattr(got, "open", lambda: True)
    monkeypatch.setattr(got, "fingerprint", lambda: "ab" * 20)
    monkeypatch.setattr(phone_access, "lan_ip", lambda: "192.168.1.5")
    return got


def _client(access, ip="192.168.1.8", base=BASE) -> TestClient:
    return TestClient(access.gate, base_url=base, client=(ip, 5000), follow_redirects=False)


def _code(access) -> str:
    return access.invite().split("#c=")[1].split("&")[0]


def _paired(access) -> TestClient:
    c = _client(access)
    assert c.post("/pair", json={"code": _code(access), "name": "Pixel 6"}).status_code == 200
    return c


def test_unpaired_phone_only_gets_the_pairing_page(access):
    c = _client(access)
    assert c.get("/pair").status_code == 200
    assert c.get("/static/a.js").status_code == 200
    assert c.get("/m").headers["location"] == "/pair"
    assert c.get("/api/settings").status_code == 401
    assert c.post("/api/commands/run", json={"id": "chat.clear"}).status_code == 401
    with pytest.raises(WebSocketDisconnect), c.websocket_connect(f"wss://{HOST}/ws"):
        pass


def test_pairing_gives_the_phone_its_own_key_and_stores_only_the_hash(access, tmp_path):
    c = _client(access)
    got = c.post("/pair", json={"code": _code(access), "name": "Pixel 6"})
    assert got.json() == {"computer": "书房的电脑"}
    cookie = got.headers["set-cookie"]
    assert all(x in cookie for x in ("HttpOnly", "Secure", "SameSite=Lax"))
    saved = tmp_path / "phones.json"
    assert c.cookies[COOKIE] not in saved.read_text(encoding="utf-8")
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert c.get("/").headers["location"] == "/m"
    assert c.get("/m").json() == {"cookie": None, "host": "127.0.0.1"}  # 钥匙不往里带
    assert PhoneBook(saved).of(c.cookies[COOKIE]).name == "Pixel 6"


def test_code_works_once_expires_and_is_replaced_by_a_newer_one(access, monkeypatch):
    c = _client(access)
    old, new = _code(access), _code(access)
    assert c.post("/pair", json={"code": old}).status_code == 410
    assert c.post("/pair", json={"code": new}).status_code == 200
    assert _client(access).post("/pair", json={"code": new}).status_code == 410
    late = _code(access)
    now = phone_access.time.monotonic()
    monkeypatch.setattr(phone_access.time, "monotonic", lambda: now + phone_access.PAIR_TTL + 1)
    assert _client(access).post("/pair", json={"code": late}).status_code == 410


@pytest.mark.parametrize("body", [b"", b"[]", b"{}", b"x" * (phone_access.BODY_MAX + 1)])
def test_broken_pairing_requests_are_refused(access, body):
    _code(access)
    assert _client(access).post("/pair", content=body).status_code == 400


def test_only_lan_addresses_and_same_origin(access):
    assert _client(access, ip="8.8.8.8").get("/pair").status_code == 403
    assert _client(access, base="https://evil.example").get("/pair").status_code == 403  # DNS 重绑定
    c = _paired(access)
    assert c.get("/m", headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.get("/m", headers={"Origin": BASE}).status_code == 200


def test_paired_phone_gets_only_what_the_assistant_window_needs(access):
    c = _paired(access)
    assert c.get("/api/settings").status_code == 403
    assert c.post("/m").status_code == 403
    assert c.post("/api/commands/run", json={"id": "chat.clear", "args": {}}).json() == {"id": "chat.clear", "args": {}}
    for body in ({"id": "app.delete"}, {"id": "phone.remove"}, {}):
        assert c.post("/api/commands/run", json=body).status_code == 403
    assert c.get("/api/review/5/file?of=cover&n=0").status_code != 403  # 发帖卡片的封面
    for path in ("/api/review", "/api/review/5", "/api/review/5/media", "/api/review/5/file/more"):
        assert c.get(path).status_code == 403
    assert c.post("/api/review/5/edit", json={"text": "改过的"}).status_code != 403  # 卡片上改字
    for path in ("/api/review/5/media", "/api/review/5/send", "/api/review/5/edit/more"):
        assert c.post(path, json={}).status_code == 403
    # 同一个字段写两遍：检查的和执行的必须是同一个
    twice = b'{"id": "chat.clear", "id": "app.delete"}'
    assert c.post("/api/commands/run", content=twice).status_code == 403
    theme = {"id": "setting.set", "args": {"key": "theme", "value": "light"}}
    assert c.post("/api/commands/run", json=theme).status_code == 200
    for args in ({"key": "debug_mode", "value": True}, {}, None, "theme"):  # 设置里只有外观能从手机改
        assert c.post("/api/commands/run", json={"id": "setting.set", "args": args}).status_code == 403


def test_exporting_the_chat_asks_only_for_what_a_phone_may_have():
    """导出聊天截图手机和电脑是同一套页面：它要取的数据都得在名单里，不然手机上按日期选不了。"""
    page = Path(phone_access.__file__).with_name("static") / "assistant" / "chat-share.js"
    wanted = set(re.findall(r"""["'`](/api/[\w/-]+)""", page.read_text(encoding="utf-8")))
    assert "/api/assistant/transcript/days" in wanted
    assert [p for p in wanted if not phone_access._open_to_phones("http", "GET", p)] == []


@pytest.mark.parametrize("command", ["agent.revert", "live.take", "live.give_back"])
def test_the_chat_cards_buttons_work_on_a_phone(access, command):
    c = _paired(access)
    assert c.post("/api/commands/run", json={"id": command, "args": {}}).status_code == 200


def test_a_phone_can_ask_how_a_card_is_doing_but_not_touch_the_files(access):
    c = _paired(access)
    for path in ("/api/agents/changes/abc", "/api/files/f1"):  # 退回了没有、下到哪了
        assert c.get(path).status_code != 403
    for path in ("/api/files/f1/open", "/api/files/f1/reveal", "/api/files/folder"):
        assert c.post(path).status_code == 403
    for path in ("/api/agents", "/api/agents/terminal/abc"):
        assert c.get(path).status_code == 403


def test_paired_phone_can_open_the_linked_page(access):
    """App 配好以后打开 /pair#done=…，显示「连上了」。"""
    assert _paired(access).get("/pair").status_code == 200


def test_the_advert_follows_the_address_and_stops(monkeypatch):
    import asyncio
    import sys
    from types import ModuleType, SimpleNamespace

    from cyber_worker.studio import lan_advert

    log: list[tuple] = []

    class Zeroconf:
        def __init__(self, interfaces, ip_version):
            self.ip = interfaces[0]

        async def async_register_service(self, info, allow_name_change):
            log.append(("on", self.ip, info.port, info.properties["f"]))

        async def async_unregister_all_services(self):
            log.append(("off", self.ip))

        async def async_close(self):
            pass

    top, aio = ModuleType("zeroconf"), ModuleType("zeroconf.asyncio")
    top.IPVersion = SimpleNamespace(V4Only=4)
    top.ServiceInfo = lambda *_a, **k: SimpleNamespace(**k)
    aio.AsyncZeroconf = Zeroconf
    monkeypatch.setitem(sys.modules, "zeroconf", top)
    monkeypatch.setitem(sys.modules, "zeroconf.asyncio", aio)
    monkeypatch.setattr(lan_advert.sys, "platform", "win32")
    monkeypatch.setattr(lan_advert, "CHECK_EVERY", .001)
    at = ["192.168.1.5"]

    async def go():
        advert = lan_advert.LanAdvert(lambda: at[0], 9443, "abc")
        advert.start()
        await asyncio.sleep(.1)
        at[0] = "192.168.1.9"
        await asyncio.sleep(.1)
        await advert.stop()

    asyncio.run(go())
    assert log == [("on", "192.168.1.5", 9443, "abc"), ("off", "192.168.1.5"),
                   ("on", "192.168.1.9", 9443, "abc"), ("off", "192.168.1.9")]


def test_websocket_works_and_stops_once_the_phone_is_removed(access):
    c = _paired(access)
    with c.websocket_connect(f"wss://{HOST}/ws", headers={"Origin": BASE}) as ws:
        ws.send_text("hi")
        assert ws.receive_text() == "hi"
        phone = access.book.all()[0]
        assert access.remove(phone.id) is not None
        ws.send_text("again")
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()
    assert c.get("/m").headers["location"] == "/pair"
    access.put_back(phone)  # 撤销：同一把钥匙又能用
    assert c.get("/m").status_code == 200


@pytest.mark.parametrize("closing", [False, True])
def test_nothing_is_pushed_once_the_connection_is_closing(closing):
    """TLS 正在关（对方停止接收后断开）：推送当场算断开，不再往连接里写。"""
    from uvicorn import Config
    from uvicorn.protocols.utils import ClientDisconnected
    from uvicorn.server import ServerState

    written = []

    class Transport:
        is_closing = staticmethod(lambda: closing)
        write = staticmethod(written.append)

    async def push():
        config = Config(_app(), log_level="warning")
        protocol = phone_access._websocket_protocol()(config, ServerState(), {})
        protocol.transport, protocol.handshake_complete = Transport(), True
        protocol.conn.state = State.OPEN
        await protocol.send({"type": "websocket.send", "bytes": b"frame"})

    if closing:
        with pytest.raises(ClientDisconnected):
            asyncio.run(push())
    else:
        asyncio.run(push())
    assert bool(written) is not closing


def test_phone_name_from_the_app_or_the_browser():
    assert phone_name(" 我的 手机 ", "") == "我的 手机"
    assert phone_name("", "Mozilla/5.0 (Linux; Android 13; Pixel 6) Chrome/140") == "Pixel 6"
    assert phone_name("", "Mozilla/5.0 (Linux; Android 10; K) Chrome/140") == "安卓手机"
    assert phone_name("", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)") == "iPhone"


def test_damaged_phone_file_means_no_phones(tmp_path):
    (tmp_path / "phones.json").write_text(json.dumps({"phones": [{"id": "a"}]}), encoding="utf-8")
    assert PhoneBook(tmp_path / "phones.json").all() == []


def test_real_entrance_opens_over_https_and_closes(tmp_path, monkeypatch):
    import asyncio
    import ssl

    import httpx

    monkeypatch.setattr(phone_access, "PORT", 0)
    monkeypatch.setattr(phone_access.LanAdvert, "start", lambda self: None)  # 测试不往局域网里广播

    async def go():
        access = PhoneAccess(_app(), tmp_path, computer=lambda: "电脑")
        await access.start()
        assert access._server is None  # 没配过对：不开
        access.book.add("Pixel 6")
        await access.start()
        while not access._server.started:
            await asyncio.sleep(.02)
        url = f"https://127.0.0.1:{access.book.port}/pair"
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        async with httpx.AsyncClient(verify=ctx) as c:
            assert (await c.get(url)).status_code == 200
        await access.stop()
        async with httpx.AsyncClient(verify=ctx) as c:
            with pytest.raises(httpx.ConnectError):
                await c.get(url)

    asyncio.run(go())


def test_qr_code_can_be_read_back_with_the_icon_in_the_middle():
    import re

    import cv2
    import numpy as np

    from cyber_worker.studio.qr_svg import qr_svg

    url = f"{BASE}/pair#c=AbCdEfGhIjKlMnOp&f=AbCdEfGhIjKlMnOpQrStUv"
    svg, k = qr_svg(url), 12
    n = int(re.search(r'viewBox="0 0 (\d+)', svg).group(1))
    img = np.full((n * k, n * k, 3), 255, np.uint8)
    for x, y in re.findall(r"M([\d.]+) ([\d.]+)a", svg):
        cv2.circle(img, (round((float(x) + .47) * k), round(float(y) * k)), round(.47 * k), (0, 0, 0), -1)
    for x, y, w, kind in re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="(\d)"[^>]*?(stroke|fill="#)', svg):
        a, b = (round(float(v) * k) for v in (x, y))
        cv2.rectangle(img, (a, b), (a + int(w) * k, b + int(w) * k), (0, 0, 0), k if kind == "stroke" else -1)
    c, r = n * k // 2, round(n * k * .09)
    cv2.rectangle(img, (c - r, c - r), (c + r, c + r), (60, 60, 60), -1)  # 图标
    img = cv2.copyMakeBorder(img, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    assert cv2.QRCodeDetector().detectAndDecode(img)[0] == url
