"""代理连网站那一头的 TLS：和浏览器一样对付两种常见的不规范网站，证书照样校验。

- 没发中间证书（「unable to get local issuer certificate」）：浏览器会按网站证书里写的「颁发者证书地址」
  （AIA caIssuers）把中间证书下回来补上。这里也这么做，补上的只当链条中间一环，根证书仍要在信任列表里。
- 只会老式加密套件（握手直接被拒）：换一个放开老套件的设置再握一次。

补过的按网站记住，下次直接用对的设置。"""

from __future__ import annotations

import asyncio
import socket
import ssl
import urllib.request
from collections.abc import Callable

import certifi
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.x509.oid import AuthorityInformationAccessOID

FETCH_TIMEOUT = 5.0
ISSUER_MAX = 64 * 1024        # 一张证书没这么大，再大就不是证书
LEGACY_CIPHERS = "DEFAULT:@SECLEVEL=0"
_MISSING_ISSUER = ("unable to get local issuer certificate", "unable to get issuer certificate")
_REFUSED = ("HANDSHAKE_FAILURE", "NO_SHARED_CIPHER", "UNSUPPORTED_PROTOCOL", "WRONG_VERSION_NUMBER",
            "NO_CIPHERS_AVAILABLE", "INSUFFICIENT_SECURITY")


def base_context(cafile: str | None = None, *, legacy: bool = False, alpn: bool = True) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=cafile or certifi.where())
    if legacy:
        ctx.set_ciphers(LEGACY_CIPHERS)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
    if alpn:
        ctx.set_alpn_protocols(["http/1.1"])
    return ctx


def issuer_url(der: bytes) -> str | None:
    """网站证书里写的颁发者证书地址（只认 http / https）。"""
    try:
        aia = x509.load_der_x509_certificate(der).extensions.get_extension_for_class(
            x509.AuthorityInformationAccess).value
    except (ValueError, x509.ExtensionNotFound):
        return None
    for d in aia:
        if d.access_method == AuthorityInformationAccessOID.CA_ISSUERS:
            url = getattr(d.access_location, "value", "")
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                return url
    return None


def as_pem(data: bytes) -> str | None:
    """下回来的颁发者证书（DER 或 PEM）→ PEM；不是证书交回 None。"""
    try:
        cert = x509.load_pem_x509_certificate(data) if data.lstrip().startswith(b"-----") \
            else x509.load_der_x509_certificate(data)
    except ValueError:
        return None
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT) as r:
        return r.read(ISSUER_MAX + 1)


def _leaf(host: str, port: int) -> bytes | None:
    """不校验地握一次手，只为拿到网站自己的证书（读里面写的颁发者地址），不传任何数据。"""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), FETCH_TIMEOUT) as s, ctx.wrap_socket(s, server_hostname=host) as t:
            return t.getpeercert(binary_form=True)
    except OSError:
        return None


class Upstream:
    """按网站挑 TLS 设置连过去。base：平常用的设置（测试时换成自己的信任列表）。"""

    def __init__(self, base: ssl.SSLContext | None = None, cafile: str | None = None,
                 fetch: Callable[[str], bytes] = _fetch, leaf: Callable[[str, int], bytes | None] = _leaf):
        self.base = base or base_context(cafile)
        self.bare = base or base_context(cafile, alpn=False)  # 不是网页请求的连接（MQTT 之类）：不报 http/1.1
        self.cafile = cafile
        self._fetch, self._leaf = fetch, leaf
        self._by_host: dict[str, ssl.SSLContext] = {}
        self._issuers: dict[str, str | None] = {}   # 颁发者地址 → PEM（下不到记 None，不反复下）

    def context(self, host: str, alpn: bool = True) -> ssl.SSLContext:
        return self._by_host.get(host) or (self.base if alpn else self.bare)

    async def open(self, host: str, port: int, *, tls: bool, timeout: float, limit: int = 2 ** 16, alpn: bool = True):
        if not tls:
            return await asyncio.wait_for(asyncio.open_connection(host, port, limit=limit), timeout)
        try:
            return await self._open_tls(host, port, self.context(host, alpn), timeout, limit)
        except ssl.SSLCertVerificationError as e:
            if not any(w in str(e) for w in _MISSING_ISSUER) or host in self._by_host:
                raise
            fixed = await asyncio.get_running_loop().run_in_executor(None, self._with_issuer, host, port)
            if fixed is None:
                raise
            ctx = fixed
        except ssl.SSLError as e:
            if not any(w in str(e) for w in _REFUSED) or host in self._by_host:
                raise
            ctx = base_context(self.cafile, legacy=True)
        got = await self._open_tls(host, port, ctx, timeout, limit)
        self._by_host[host] = ctx
        return got

    @staticmethod
    async def _open_tls(host, port, ctx, timeout, limit):
        return await asyncio.wait_for(asyncio.open_connection(
            host, port, ssl=ctx, server_hostname=host, limit=limit), timeout)

    def _with_issuer(self, host: str, port: int) -> ssl.SSLContext | None:
        der = self._leaf(host, port)
        url = issuer_url(der) if der else None
        if not url:
            return None
        if url not in self._issuers:
            try:
                data = self._fetch(url)
            except OSError:
                data = b""
            self._issuers[url] = as_pem(data) if 0 < len(data) <= ISSUER_MAX else None
        pem = self._issuers[url]
        if pem is None:
            return None
        ctx = base_context(self.cafile)
        ctx.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN  # 补上的只算链条中间一环：根仍须在信任列表里
        ctx.load_verify_locations(cadata=pem)
        return ctx
