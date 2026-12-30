"""代理连网站那头：网站没发中间证书时按证书里的颁发者地址补上（根仍要可信），只会老套件时换设置再握。"""

import asyncio
import datetime as dt
import ssl

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import AuthorityInformationAccessOID, NameOID

from cyber_worker.automation.netcap import upstream
from cyber_worker.automation.netcap.upstream import Upstream

ISSUER_AT = "http://ca.example.test/inter.der"


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _cert(subject, key, issuer, issuer_key, *, ca: bool, san: str | None = None, aia: str | None = None):
    now = dt.datetime.now(dt.UTC)
    b = (x509.CertificateBuilder().subject_name(_name(subject)).issuer_name(_name(issuer))
         .public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=30))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if san:
        b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(san)]), critical=False)
    if aia:
        b = b.add_extension(x509.AuthorityInformationAccess([x509.AccessDescription(
            AuthorityInformationAccessOID.CA_ISSUERS, x509.UniformResourceIdentifier(aia))]), critical=False)
    return b.sign(issuer_key, hashes.SHA256())


@pytest.fixture
def chain(tmp_path):
    keys = [ec.generate_private_key(ec.SECP256R1()) for _ in range(3)]
    root = _cert("测试根", keys[0], "测试根", keys[0], ca=True)
    inter = _cert("测试中间", keys[1], "测试根", keys[0], ca=True)
    leaf = _cert("localhost", keys[2], "测试中间", keys[1], ca=False, san="localhost", aia=ISSUER_AT)
    pem = lambda c: c.public_bytes(serialization.Encoding.PEM)  # noqa: E731
    (tmp_path / "root.pem").write_bytes(pem(root))
    (tmp_path / "leaf.pem").write_bytes(pem(leaf))   # 只发网站自己的证书，不带中间证书
    (tmp_path / "leaf.key").write_bytes(keys[2].private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return tmp_path, inter.public_bytes(serialization.Encoding.DER)


async def _connect(folder, fetch):
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(folder / "leaf.pem", folder / "leaf.key")
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0, ssl=server_ctx)
    port = server.sockets[0].getsockname()[1]
    leaf = (folder / "leaf.pem").read_bytes()
    der = x509.load_pem_x509_certificate(leaf).public_bytes(serialization.Encoding.DER)
    up = Upstream(cafile=str(folder / "root.pem"), fetch=fetch, leaf=lambda h, p: der)
    try:
        async with server:
            _r, w = await up.open("localhost", port, tls=True, timeout=5)
            w.close()
            return up
    finally:
        server.close()


def test_missing_intermediate_is_fetched_from_the_certificate(chain):
    folder, inter = chain
    asked: list[str] = []
    up = asyncio.run(_connect(folder, lambda url: asked.append(url) or inter))
    assert asked == [ISSUER_AT] and "localhost" in up._by_host


def test_wrong_issuer_download_still_fails(chain):
    folder, _inter = chain
    with pytest.raises(ssl.SSLCertVerificationError):
        asyncio.run(_connect(folder, lambda url: b"not a certificate"))


def test_issuer_url_and_pem():
    key = ec.generate_private_key(ec.SECP256R1())
    c = _cert("a", key, "a", key, ca=False, aia="http://x.test/ca.crt")
    der = c.public_bytes(serialization.Encoding.DER)
    assert upstream.issuer_url(der) == "http://x.test/ca.crt"
    assert upstream.as_pem(der).startswith("-----BEGIN CERTIFICATE-----")
    assert upstream.as_pem(b"<html>") is None
