"""手机访问：配过对的手机在家里 Wi-Fi 下打开助手小窗（/m）。

工作室本身照旧只认本机（guard.LocalOnly）。这里另开一个局域网入口（HTTPS），同一个应用外面套一层 PhoneGate：
- 配对：电脑上出一个二维码（地址 + 一次性口令 + 证书指纹），PAIR_TTL 内有效、用一次就作废；手机拿口令换一把长期钥匙，
  放在 HttpOnly 的 cookie 里，电脑上只存它的 SHA-256；
- 准入：只接局域网地址、Host 就是这台电脑的局域网地址、带 Origin 的必须同源；没有钥匙只能打开配对页；
- 默认拒绝（allowlist）：配过对的手机也只能用助手小窗要用的接口和命令，设置、密钥、推送、工作流编辑都不开放；
- 移除一台手机：钥匙马上失效，连着的推送和画面也断开。
没有配过对的手机、也没有在等扫码时，这个入口是关着的。
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import ipaddress
import json
import os
import platform
import re
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import urlsplit

from cyber_worker.studio.lan_advert import LanAdvert
from cyber_worker.studio.lan_login import from_lan, lan_ip, make_cert

PORT = 9443             # 第一次用这个；被占着就让系统挑一个，挑中的记下来以后一直用（手机记着它）
PAIR_TTL = 300.0        # 二维码多久内有效（秒）
COOKIE = "cw_phone"
PHONE_HEADER = "x-cw-phone"  # 交给里面的请求带上它：是从手机来的（哪一台）
COOKIE_DAYS = 400       # 浏览器允许的上限
BODY_MAX = 64 * 1024    # 配对、执行命令这两种请求的正文上限
NAME_MAX = 40
SEEN_EVERY = 60.0       # 「上次连上」最多这么久写一次盘

# 没配对也能打开的：配对页和它用的静态文件
PUBLIC = frozenset({"/pair", "/favicon.ico"})
GET_PATHS = frozenset({"/m", "/pair", "/favicon.ico", "/api/build", "/api/persona", "/api/videos", "/api/assistant/state",
                       "/api/assistant/transcript", "/api/assistant/transcript/days", "/api/assistant/cursor",
                       "/api/assistant/watermark",
                       "/api/phone/notices", "/api/phone/look", "/api/share/platforms"})
GET_UNDER = ("/static/", "/api/stickers/made/", "/api/images/file/", "/api/videos/file/", "/api/videos/thumb/",
             "/api/videos/brief/", "/api/videos/card/", "/api/videos/sniff/", "/api/edits/file/", "/api/edits/thumb/",
             "/api/agents/changes/", "/api/files/", "/api/app-icon/", "/api/brand-icon/", "/api/phone/image/", "/api/share/card/")
POST_CARD_FILE = re.compile(r"/api/review/\d+/file")  # 聊天里发帖卡片的封面、图、视频
POST_CARD_EDIT = re.compile(r"/api/review/\d+/edit")  # 卡片上改标题、正文、话题；待审队列别的接口不开
POST_PATHS = frozenset({"/api/assistant/run", "/api/assistant/attach", "/api/assistant/stop", "/api/assistant/focus",
                        "/api/assistant/secrets", "/api/videos/pick", "/api/phone/reply", "/api/phone/speech",
                        "/api/watching", "/api/watching/positions"})
SOCKETS = frozenset({"/ws", "/api/assistant/live", "/api/assistant/audio", "/api/voice/talk"})
RUN = "/api/commands/run"
COMMANDS = frozenset({"action.undo", "chat.clear", "chat.clear_undo", "chat.export", "file.stop", "file.retry",
                      "live.take", "live.give_back", "agent.revert", "share.write", "share.publish", "share.send",
                      "video.play", "video.delete", "review.send", "review.skip", "review.edit", "review.now",
                      "review.withdraw", "voice.device"})
SETTINGS = frozenset({"theme"})  # 设置里手机能改的：手机和电脑共用的外观


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _hostname(value: str) -> str | None:
    try:
        return urlsplit(value if "//" in value else "//" + value).hostname
    except ValueError:
        return None


def is_lan_host(host: str | None) -> bool:
    """Host 是一个局域网 IP（不是域名：挡住 DNS 重绑定）。"""
    try:
        return ipaddress.ip_address(_hostname(host or "") or "").is_private
    except ValueError:
        return False


def phone_name(said: str, agent: str) -> str:
    """手机叫什么：App 自己报的；没报就从浏览器标识里认型号。"""
    if name := " ".join(said.split())[:NAME_MAX]:
        return name
    if "iPhone" in agent:
        return "iPhone"
    if "iPad" in agent:
        return "iPad"
    if m := re.search(r"Android [\d.]+; ([^;)]+?)(?: Build|[;)])", agent):
        model = m.group(1).strip()
        return model[:NAME_MAX] if model != "K" else "安卓手机"  # Chrome 把型号统一写成 K
    return "手机"


def computer_name() -> str:
    """这台电脑叫什么（手机上「连上了」那一屏写着）。"""
    if sys.platform == "darwin":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            got = subprocess.run(["/usr/sbin/scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=3)
            if got.stdout.strip():
                return got.stdout.strip()
    return platform.node().removesuffix(".local") or "电脑"


@dataclass
class Phone:
    id: str
    name: str
    key: str  # 钥匙的 SHA-256，原文只在手机上
    paired_at: float
    seen_at: float


class PhoneBook:
    """配过对的手机（user_data/lan/phones.json，只有本人能读）。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.port = 0
        self._phones: dict[str, Phone] = {}
        self._lock = threading.Lock()
        with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
            got = json.loads(path.read_text(encoding="utf-8"))
            self.port = int(got.get("port") or 0)
            self._phones = {p["id"]: Phone(**p) for p in got["phones"]}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        body = json.dumps({"port": self.port, "phones": [asdict(p) for p in self._phones.values()]}, ensure_ascii=False)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(body)
        tmp.replace(self.path)

    def keep_port(self, port: int) -> None:
        with self._lock:
            if port != self.port:
                self.port = port
                self._save()

    def add(self, name: str) -> tuple[Phone, str]:
        token, now = secrets.token_urlsafe(32), time.time()
        phone = Phone(secrets.token_hex(6), name, _digest(token), now, now)
        self.put_back(phone)
        return phone, token

    def put_back(self, phone: Phone) -> None:
        with self._lock:
            self._phones[phone.id] = phone
            self._save()

    def remove(self, phone_id: str) -> Phone | None:
        with self._lock:
            if (phone := self._phones.pop(phone_id, None)) is not None:
                self._save()
            return phone

    def of(self, token: str) -> Phone | None:
        """这把钥匙是哪台手机的。"""
        if not token:
            return None
        key = _digest(token)
        with self._lock:
            phone = next((p for p in self._phones.values() if secrets.compare_digest(p.key, key)), None)
            if phone is not None and time.time() - phone.seen_at > SEEN_EVERY:
                phone.seen_at = time.time()
                self._save()
            return phone

    def __contains__(self, phone_id: str) -> bool:
        return phone_id in self._phones

    def all(self) -> list[Phone]:
        with self._lock:
            return sorted(self._phones.values(), key=lambda p: -p.paired_at)


class Revoked(Exception):
    """这台手机刚被移除：断开它还连着的请求。"""


class PhoneGate:
    """ASGI 外层：认手机、只放行助手小窗要用的，再交给工作室本身。"""

    def __init__(self, app, access: PhoneAccess) -> None:
        self.app, self.access = app, access

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host, origin = headers.get("host"), headers.get("origin")
        if not from_lan((scope.get("client") or ("",))[0]) or not is_lan_host(host) \
                or (origin is not None and origin != f"https://{host}"):
            return await self._refuse(scope, receive, send, 403)
        path, method = scope["path"], scope.get("method", "")
        if path == "/pair" and method == "POST":
            return await self._pair(receive, send, headers)
        phone = self.access.book.of(_token(headers))
        if phone is None:
            if method == "GET" and (path in PUBLIC or path.startswith("/static/")):
                return await self.app(_as_local(scope), receive, send)
            if method == "GET" and path in ("/", "/m"):
                return await _reply(send, 303, b"", [(b"location", b"/pair")])
            return await self._refuse(scope, receive, send, 401)
        if method == "GET" and path == "/":
            return await _reply(send, 303, b"", [(b"location", b"/m")])
        if scope["type"] == "http" and method == "POST" and path == RUN:
            body = await _read(receive)
            if body is None or not _may_run(body):
                return await self._refuse(scope, receive, send, 403)
            receive = _replay(body, receive)
        elif not _open_to_phones(scope["type"], method, path):
            return await self._refuse(scope, receive, send, 403)

        async def guarded(message) -> None:
            if phone.id not in self.access.book:
                raise Revoked
            await send(message)

        with contextlib.suppress(Revoked):
            await self.app(_as_local(scope, phone.id), receive, guarded)
            return
        if scope["type"] == "websocket":
            with contextlib.suppress(Exception):  # 还没握手或已经断开
                await send({"type": "websocket.close", "code": 1008})

    async def _pair(self, receive, send, headers: dict[str, str]) -> None:
        try:
            got = json.loads(await _read(receive) or b"")
            code, said = str(got["code"]), str(got.get("name") or "")
        except (ValueError, KeyError, TypeError, AttributeError):
            return await _reply(send, 400, b"{}")
        token = self.access.redeem(code, phone_name(said, headers.get("user-agent", "")))
        if token is None:
            return await _reply(send, 410, b"{}")
        cookie = f"{COOKIE}={token}; Path=/; Max-Age={COOKIE_DAYS * 86400}; Secure; HttpOnly; SameSite=Lax"
        await _reply(send, 200, json.dumps({"computer": self.access.computer()}, ensure_ascii=False).encode(),
                     [(b"set-cookie", cookie.encode())])

    @staticmethod
    async def _refuse(scope, receive, send, status: int) -> None:
        if scope["type"] == "websocket":
            await receive()  # websocket.connect
            await send({"type": "websocket.close", "code": 1008})
            return
        await _reply(send, status, "{\"detail\":\"这台手机用不了这个\"}".encode())


def _token(headers: dict[str, str]) -> str:
    try:
        got = SimpleCookie(headers.get("cookie", "")).get(COOKIE)
    except CookieError:
        return ""
    return got.value if got else ""


def _open_to_phones(kind: str, method: str, path: str) -> bool:
    if kind == "websocket":
        return path in SOCKETS
    if method in ("GET", "HEAD"):
        return path in GET_PATHS or path.startswith(GET_UNDER) or bool(POST_CARD_FILE.fullmatch(path))
    return method == "POST" and (path in POST_PATHS or bool(POST_CARD_EDIT.fullmatch(path)))


def _may_run(body: bytes) -> bool:
    try:
        said = json.loads(body)
        return said["id"] in COMMANDS or (said["id"] == "setting.set" and said["args"]["key"] in SETTINGS)
    except (ValueError, KeyError, TypeError):
        return False


def _as_local(scope, phone_id: str = "") -> dict:
    """已经在这一层核对过来源：交给里面时换成本机的 Host，钥匙不往里带，只说是哪台手机。"""
    drop = (b"host", b"origin", b"cookie", PHONE_HEADER.encode())
    kept = [(k, v) for k, v in scope["headers"] if k.lower() not in drop]
    mark = [(PHONE_HEADER.encode(), phone_id.encode())] if phone_id else []
    return {**scope, "headers": [*kept, (b"host", b"127.0.0.1"), *mark]}


async def _read(receive) -> bytes | None:
    body = b""
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return None
        body += message.get("body", b"")
        if len(body) > BODY_MAX:
            return None
        if not message.get("more_body"):
            return body


def _replay(body: bytes, receive):
    sent = False

    async def again():
        nonlocal sent
        if sent:
            return await receive()
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}
    return again


async def _reply(send, status: int, body: bytes, headers: list[tuple[bytes, bytes]] | None = None) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json; charset=utf-8"), (b"cache-control", b"no-store"),
                            (b"content-length", str(len(body)).encode()), *(headers or [])]})
    await send({"type": "http.response.body", "body": body})


class PhoneAccess:
    """配对和局域网入口的开关。入口和工作室跑在同一个事件循环里（推送、直播画面共用一份状态）。"""

    def __init__(self, app, folder: Path, *, computer: Callable[[], str] = lambda: computer_name(),
                 changed: Callable[[dict], None] = lambda _e: None) -> None:
        self.book = PhoneBook(folder / "phones.json")
        self.gate = PhoneGate(app, self)
        self.cert_dir = folder / "phone"
        self.computer, self.changed = computer, changed
        self._code: tuple[str, float] | None = None  # （口令, 有效到什么时候）
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server = None
        self._task: asyncio.Task | None = None
        self._advert: LanAdvert | None = None
        self._lock = threading.Lock()

    async def start(self) -> None:
        """工作室起来了：有配过对的手机就打开入口。"""
        self._loop = asyncio.get_running_loop()
        if self.book.all():
            await self._open()

    async def _open(self) -> bool:
        if self._server is not None:
            return True
        import uvicorn

        made = await asyncio.to_thread(make_cert, self.cert_dir)
        if made is None:
            return False
        for port in dict.fromkeys((self.book.port or PORT, PORT, 0)):
            config = uvicorn.Config(self.gate, host="0.0.0.0", port=port, lifespan="off", log_level="warning",
                                    access_log=False, proxy_headers=False, server_header=False, ws=_websocket_protocol(),
                                    ssl_certfile=str(made[0]), ssl_keyfile=str(made[1]))
            try:
                sock = config.bind_socket()
            except (OSError, SystemExit):  # uvicorn 绑不上端口时直接 sys.exit
                continue
            server = _embedded(config)
            self.book.keep_port(sock.getsockname()[1])
            self._server = server
            self._task = asyncio.create_task(server.serve(sockets=[sock]))
            self._advert = LanAdvert(lan_ip, self.book.port, self.fingerprint())
            self._advert.start()
            return True
        return False

    def open(self) -> bool:
        """从命令线程打开入口，等它真的开好。"""
        if self._loop is None:
            return False
        return asyncio.run_coroutine_threadsafe(self._open(), self._loop).result(timeout=20)

    async def stop(self) -> None:
        advert, self._advert = self._advert, None
        if advert is not None:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(advert.stop(), timeout=3)
        server, self._server = self._server, None
        if server is not None:
            server.should_exit = server.force_exit = True
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(self._task, timeout=3)

    def fingerprint(self) -> str:
        """证书的 SHA-256（前 128 位）：手机 App 只认这一张，别的电脑冒充不了。"""
        import ssl
        pem = (self.cert_dir / "cert.pem").read_text(encoding="ascii")
        digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).digest()
        return base64.urlsafe_b64encode(digest[:16]).rstrip(b"=").decode()  # 取前 128 位：够防冒充，二维码格子少、好扫

    def invite(self) -> str | None:
        """出一个新的配对地址（上一个作废）；没连局域网、入口开不了回 None。口令放在 # 后面：不会发给服务器、不进日志。"""
        ip = lan_ip()
        if ip is None or not self.open():
            return None
        code = secrets.token_urlsafe(12)
        with self._lock:
            self._code = (_digest(code), time.monotonic() + PAIR_TTL)
        return f"https://{ip}:{self.book.port}/pair#c={code}&f={self.fingerprint()}"

    def redeem(self, code: str, name: str) -> str | None:
        """口令换钥匙；口令不对、过期、用过回 None。"""
        with self._lock:
            if self._code is None or self._code[1] < time.monotonic() \
                    or not secrets.compare_digest(self._code[0], _digest(code)):
                return None
            self._code = None
        phone, token = self.book.add(name)
        self.changed({"type": "phone", "paired": phone.name})
        return token

    def remove(self, phone_id: str) -> Phone | None:
        phone = self.book.remove(phone_id)
        if phone is not None:
            self.changed({"type": "phone"})
        return phone

    def put_back(self, phone: Phone) -> None:
        self.book.put_back(phone)
        self.changed({"type": "phone"})


def _websocket_protocol():
    """连接开始关就不再推的 WebSocket 协议。

    手机先停止接收再断开时，没发完的数据让 TLS 最多等 30 秒才关完；这期间 uvicorn 不告诉应用对方走了，
    直播画面照推，每次写入 uvloop 都打一行「SSL connection is closed」。"""
    from uvicorn.protocols.utils import ClientDisconnected
    from uvicorn.protocols.websockets.websockets_sansio_impl import WebSocketsSansIOProtocol

    class ClosingAwareProtocol(WebSocketsSansIOProtocol):
        async def send(self, message) -> None:
            await self.writable.wait()
            if message["type"] == "websocket.send" and self.transport.is_closing():
                raise ClientDisconnected
            await super().send(message)

    return ClosingAwareProtocol


def _embedded(config):
    """嵌在工作室里的第二个入口：退出信号归主服务管。"""
    import uvicorn

    class Embedded(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):
            yield

    return Embedded(config)
