"""抓包用的证书：本机生成一张根证书（CA），访问哪个网站现签一张那个网站的证书（叶子证书），按网站缓存。

根证书不装进系统：只有我们自己的网页窗口在证书检查时额外信它（见 docs/network-capture.md「免装证书」）。
私钥只在本机（0600），不随项目分发。"""

from __future__ import annotations

import datetime as dt
import ipaddress
import os
import ssl
import threading
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_NAME = "Cyber Worker Capture CA"
CA_YEARS = 10
LEAF_DAYS = 397      # 苹果要求网站证书有效期不超过 398 天
KEY_BITS = 2048
ALPN = ["http/1.1"]  # 网页到代理这一段只谈 HTTP/1.1：一个连接一问一答，好拆
CACHE_MAX = 512      # 最多缓存多少个网站的证书


def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=KEY_BITS)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


class Authority:
    """根证书 + 现签网站证书。`folder` 里放 ca.pem（证书，给网页窗口信任用）、ca.key（私钥）、leaf/（签好的网站证书）。"""

    def __init__(self, folder: Path):
        self.folder = folder
        self.cert_path = folder / "ca.pem"
        self.key_path = folder / "ca.key"
        self._lock = threading.Lock()
        self._contexts: dict[str, ssl.SSLContext] = {}
        self.ca_cert, self.ca_key = self._load_or_make()
        self._leaf_key = _key()  # 所有网站证书共用一把私钥（常见做法，签得快）
        self._leaf_key_pem = self._leaf_key.private_bytes(serialization.Encoding.PEM,
                                                          serialization.PrivateFormat.TraditionalOpenSSL,
                                                          serialization.NoEncryption())

    def _load_or_make(self) -> tuple[x509.Certificate, rsa.RSAPrivateKey]:
        try:
            cert = x509.load_pem_x509_certificate(self.cert_path.read_bytes())
            key = serialization.load_pem_private_key(self.key_path.read_bytes(), password=None)
            if isinstance(key, rsa.RSAPrivateKey) and cert.not_valid_after_utc > _now() + dt.timedelta(days=30):
                return cert, key
        except (OSError, ValueError):
            pass
        key = _key()
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, CA_NAME),
                          x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Cyber Worker")])
        ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(_now() - dt.timedelta(days=1))
                .not_valid_after(_now() + dt.timedelta(days=365 * CA_YEARS))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                             content_commitment=False, key_encipherment=False, data_encipherment=False,
                                             key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
                .add_extension(ski, critical=False)
                .sign(key, hashes.SHA256()))
        _write_private(self.key_path, key.private_bytes(serialization.Encoding.PEM,
                                                        serialization.PrivateFormat.TraditionalOpenSSL,
                                                        serialization.NoEncryption()))
        self.cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        return cert, key

    def leaf(self, host: str) -> x509.Certificate:
        """给这个网站（域名或 IP）签一张证书。"""
        try:
            alt: x509.GeneralName = x509.IPAddress(ipaddress.ip_address(host))
        except ValueError:
            alt = x509.DNSName(host)
        cn = host[:64]
        return (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
                .issuer_name(self.ca_cert.subject).public_key(self._leaf_key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(_now() - dt.timedelta(days=1))
                .not_valid_after(_now() + dt.timedelta(days=LEAF_DAYS))
                .add_extension(x509.SubjectAlternativeName([alt]), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self.ca_key.public_key()), critical=False)
                .sign(self.ca_key, hashes.SHA256()))

    def context_for(self, host: str) -> ssl.SSLContext:
        """对网页窗口扮演这个网站用的 TLS 设定（缓存）；握手时网页报的名字（SNI）不同就换成那个网站的。"""
        host = host.lower().strip("[]")
        with self._lock:
            ctx = self._contexts.get(host)
            if ctx is not None:
                return ctx
        leaf = self.leaf(host)
        pem = self.folder / "leaf" / f"{_safe(host)}.pem"
        _write_private(pem, leaf.public_bytes(serialization.Encoding.PEM)
                       + self.ca_cert.public_bytes(serialization.Encoding.PEM) + self._leaf_key_pem)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(pem)
        ctx.set_alpn_protocols(ALPN)
        ctx.sni_callback = self._sni
        with self._lock:
            if len(self._contexts) >= CACHE_MAX:
                self._contexts.pop(next(iter(self._contexts)))
            self._contexts[host] = ctx
        return ctx

    def _sni(self, sock: ssl.SSLObject, name: str | None, ctx: ssl.SSLContext) -> None:
        if name:
            sock.context = self.context_for(name)


def _safe(host: str) -> str:
    return "".join(c if c.isalnum() or c in ".-" else "_" for c in host)[:120] or "host"


def android_name(cert: x509.Certificate) -> str:
    """安卓系统证书目录里这张证书的文件名：证书主题的旧式哈希（OpenSSL subject_hash_old，主题 DER 的 MD5 前 4 字节、
    小端）+ 「.0」。"""
    import hashlib
    digest = hashlib.md5(cert.subject.public_bytes(), usedforsecurity=False).digest()
    return f"{int.from_bytes(digest[:4], 'little'):08x}.0"
