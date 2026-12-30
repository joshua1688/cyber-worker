"""手机上输账号密码（局域网链接）：只为这一件事开的一个小网页，和工作室本身分开。

工作室只认本机；这里单独开一个只认家里局域网的小服务器，只有一页：哪个网站要登录、要填哪几样、交给助手。
- 链接带一次性口令（随机 128 位），LINK_TTL 内有效，交过一次就作废；没有在用的链接时服务器自己关掉；
- 只接局域网地址发来的请求（私有地址）；
- 默认 http（家里的 Wi-Fi 本身有密码）；设置里打开加密连接时用自己生成的证书（手机会先提示一次）。
交上来的内容直接交给助手（live.give_secrets：密码模型只拿到代号），不写盘、不进日志。
"""
from __future__ import annotations

import base64
import html
import ipaddress
import secrets
import shutil
import socket
import ssl
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

PORTS = {"http": 80, "https": 443}  # 网页的默认端口：用它时链接里不写端口号
FALLBACK = 8443      # 默认端口被别的程序占着时用这个，再占着就让系统挑一个
LINK_TTL = 600.0     # 链接多久内有效（秒）
FORM_MAX = 4096      # 交上来的表单最多这么大
REAP_EVERY = 30.0    # 隔多久看一眼还有没有在用的链接，没有就关掉服务器
PATH = "/l/"


@dataclass
class Ticket:
    worker: str
    run_id: str
    kinds: list[str]
    site: str
    until: float
    used: bool = False
    extra: dict = field(default_factory=dict)


def lan_ip() -> str | None:
    """这台电脑在局域网里的地址；没连局域网回 None。（UDP「连」一个私有地址只是让系统挑网卡，不发任何包）"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
    except OSError:
        return None
    return ip if ip and not ip.startswith("127.") and ipaddress.ip_address(ip).is_private else None


def from_lan(client: str) -> bool:
    try:
        ip = ipaddress.ip_address(client)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def make_cert(folder: Path) -> tuple[Path, Path] | None:
    """自己签的证书（第一次用加密连接时生成，之后一直用这一份）；没有 openssl 回 None。"""
    cert, key = folder / "cert.pem", folder / "key.pem"
    if cert.exists() and key.exists():
        return cert, key
    tool = shutil.which("openssl")
    if tool is None:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run([tool, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
                        "-subj", "/CN=cyber-worker", "-keyout", str(key), "-out", str(cert)],
                       check=True, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    key.chmod(0o600)
    return cert, key


# ---------- 页面（手机上看，自带样式：和工作室深色一样的颜色） ----------
CSS = """
:root{color-scheme:dark;
--bg:#0f1012;
--surface:#17181b;
--border:#2c3036;
--text:#ececf0;
--text2:#a4a8b3;
--text3:#7c818c;
--accent:#2fc98e;
--accent-fg:#06130e}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font:16px/1.55 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.m{max-width:480px;margin:0 auto;padding:22px 20px 28px;display:flex;flex-direction:column;gap:16px;min-height:100vh}
.brand{display:flex;align-items:center;gap:8px;font-size:14px;font-weight:700;color:var(--text2)}
.brand img{width:24px;height:24px}
.site{display:flex;align-items:center;gap:12px;padding:14px;border-radius:14px;background:var(--surface);
border:1px solid var(--border)}
.site .ic{width:40px;height:40px;border-radius:10px;display:grid;place-items:center;background:#3b82f6;color:#fff;
font-weight:800;font-size:18px;flex:none}
.site b{display:block;font-size:16px}
.site small{color:var(--text3);font-size:12.5px;word-break:break-all}
form{display:flex;flex-direction:column;gap:12px}
label{display:flex;flex-direction:column;gap:6px;font-size:13px;color:var(--text2)}
input{height:48px;border-radius:12px;border:1px solid #3a3f47;background:var(--surface);color:var(--text);
font-size:16px;padding:0 14px}
input:focus{outline:2px solid var(--accent);outline-offset:1px}
button{height:50px;border:0;border-radius:14px;background:var(--accent);color:var(--accent-fg);font-size:16px;
font-weight:800;margin-top:4px}
.note{font-size:12.5px;color:var(--text3);line-height:1.6;text-align:center}
.big{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;text-align:center}
.big i{font-style:normal;font-size:56px;line-height:1}
.big b{font-size:19px}
.big p{margin:0;color:var(--text2);font-size:14px;line-height:1.7}
"""
LOGO = base64.b64encode((Path(__file__).parent / "static/logo-small.svg").read_bytes()).decode()
BRAND = f'<div class="brand"><img src="data:image/svg+xml;base64,{LOGO}" alt="">赛博打工人 · 帮助手登录</div>'
TYPES = {"密码": "password", "验证码": "text"}
AUTOFILL = {"账号": "username", "密码": "current-password", "验证码": "one-time-code"}


def page(body: str) -> bytes:
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>帮助手登录</title>'
            f'<style>{CSS}</style></head><body><div class="m">{BRAND}{body}</div></body></html>').encode()


def form_page(t: Ticket, token: str) -> bytes:
    site = html.escape(t.site or "这个网站")
    first = html.escape((t.site or "网")[:1].upper())
    fields = "".join(
        f'<label>{html.escape(k)}<input name="{html.escape(k)}" type="{TYPES.get(k, "text")}" required '
        f'autocomplete="{AUTOFILL.get(k, "off")}" autocapitalize="off" spellcheck="false"></label>' for k in t.kinds)
    until = time.strftime("%H:%M", time.localtime(time.time() + max(0.0, t.until - time.monotonic())))
    return page(f'<div class="site"><div class="ic">{first}</div><div><b>{site} 要登录</b>'
                f'<small>填好交给助手，它替你填进登录页</small></div></div>'
                f'<form method="post" action="{PATH}{token}">{fields}<button type="submit">交给助手</button></form>'
                f'<div class="note">只用在 {site} 上，做完就忘<br>这个链接 {until} 前有效，用过一次就失效</div>')


DONE_PAGE = page('<div class="big"><i>✅</i><b>交给助手了</b><p>它正在登录，结果会发到聊天里<br>这页可以关掉了</p></div>')
GONE_PAGE = page('<div class="big"><i>⏱</i><b>这个链接过期了</b>'
                 '<p>回到聊天里再点一次「在手机上输密码」<br>会再发一个新的</p></div>')
FAIL_PAGE = '<div class="big"><i>⚠️</i><b>没交上</b><p>{}</p></div>'


class LanLogin:
    """局域网登录页：link 发一个链接，交上来的内容交给 give（worker, {账号: …, 密码: …}）。"""

    def __init__(self, give: Callable[[str, dict], object], https: Callable[[], bool], cert_dir: Path) -> None:
        self.give, self.https, self.cert_dir = give, https, cert_dir
        self.tickets: dict[str, Ticket] = {}
        self._server: ThreadingHTTPServer | None = None
        self._scheme = "http"
        self._lock = threading.Lock()

    def link(self, worker: str, run_id: str, kinds: list[str], site: str = "") -> str | None:
        """开一个链接；没连局域网、开不了服务器回 None。"""
        ip = lan_ip()
        if ip is None or not kinds:
            return None
        with self._lock:
            if not self._ensure():
                return None
            token = secrets.token_urlsafe(16)
            self.tickets[token] = Ticket(worker, run_id, list(kinds), site, time.monotonic() + LINK_TTL)
            port = self._server.server_address[1]  # type: ignore[union-attr]
        at = "" if PORTS[self._scheme] == port else f":{port}"
        return f"{self._scheme}://{ip}{at}{PATH}{token}"

    def _ensure(self) -> bool:
        want = "https" if self.https() else "http"
        if self._server is not None and self._scheme == want:
            return True
        self._close()
        handler = self._handler()
        for port in (PORTS[want], FALLBACK, 0):
            try:
                server = ThreadingHTTPServer(("0.0.0.0", port), handler)
                break
            except OSError:
                continue
        else:
            return False
        server.daemon_threads = True
        self._scheme = "http"
        if want == "https" and (got := make_cert(self.cert_dir)) is not None:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(*map(str, got))
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            self._scheme = "https"
        self._server = server
        threading.Thread(target=server.serve_forever, daemon=True, name="lan-login").start()
        threading.Thread(target=self._reap, daemon=True, name="lan-login-reap").start()
        return True

    def _reap(self) -> None:
        """链接都过期 / 用过了：关掉服务器（局域网里不留一个一直开着的口）。"""
        server = self._server
        while True:
            time.sleep(REAP_EVERY)
            with self._lock:
                if self._server is not server:
                    return
                now = time.monotonic()
                self.tickets = {k: t for k, t in self.tickets.items() if not t.used and t.until > now}
                if not self.tickets:
                    self._close()
                    return

    def _close(self) -> None:
        if self._server is not None:
            server, self._server = self._server, None
            def close() -> None:
                server.shutdown()
                server.server_close()
            threading.Thread(target=close, daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            self.tickets.clear()
            self._close()

    def drop_run(self, run_id: str) -> None:
        """那件事不再等账号密码了（答了、停了）：它的链接作废。"""
        with self._lock:
            for t in self.tickets.values():
                if t.run_id == run_id:
                    t.used = True

    def _take(self, token: str) -> Ticket | None:
        with self._lock:
            t = self.tickets.get(token)
            if t is None or t.used or t.until < time.monotonic():
                return None
            return t

    def submit(self, token: str, values: dict[str, str]) -> bytes:
        """交上来的表单：交给助手，回结果页。"""
        t = self._take(token)
        if t is None:
            return GONE_PAGE
        got = {k: values.get(k, "").strip() for k in t.kinds}
        if not all(got.values()):
            return form_page(t, token)
        try:
            self.give(t.worker, got)
        except Exception as e:  # noqa: BLE001 - 助手那边不收（这件事已经结束了）：照实说
            return page(FAIL_PAGE.format(html.escape(str(e) or "助手现在不在等这个")))
        with self._lock:
            t.used = True
        return DONE_PAGE

    def _handler(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:  # 不记请求（路径里有口令）
                pass

            def _send(self, code: int, body: bytes) -> None:
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _token(self) -> str | None:
                if not from_lan(self.client_address[0]) or not self.path.startswith(PATH):
                    return None
                return self.path[len(PATH):].split("?")[0]

            def do_GET(self) -> None:
                token = self._token()
                t = owner._take(token) if token else None
                if token is None:
                    return self._send(404, b"")
                self._send(200, form_page(t, token) if t else GONE_PAGE)

            def do_POST(self) -> None:
                token = self._token()
                if token is None:
                    return self._send(404, b"")
                n = int(self.headers.get("Content-Length") or 0)
                if n > FORM_MAX:
                    return self._send(413, b"")
                raw = self.rfile.read(n).decode("utf-8", "replace")
                values = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}
                self._send(200, owner.submit(token, values))

        return Handler
