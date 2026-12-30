"""给桌面应用签名用的本机证书。

系统按签名认程序：临时签名（ad-hoc）每次重编都变，开过的辅助功能、屏幕录制就不算数了。用同一张自签证书签，
认的是「证书 + 程序编号」，重编多少次都是同一个程序。

证书放在自己的钥匙串文件里（user_data/signing，只有本人读得到），不进登录钥匙串，也不让系统信任它：
它只管「还是同一个程序」，不用来证明给别人看。删了这个文件夹会重新建一张，那时权限要重开一次。
"""

from __future__ import annotations

import os
import secrets
import subprocess
import tempfile
from pathlib import Path

NAME = "Cyber Worker Local Signing"
OPENSSL = "/usr/bin/openssl"  # 系统自带的：新版 OpenSSL 打的 p12 包钥匙串读不了
CONF = f"""[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = {NAME}
[ext]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
"""
DAYS = 7300


def _run(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=True).stdout


def _make(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    password = secrets.token_urlsafe(24)
    chain = folder / "signing.keychain-db"
    chain.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        t = Path(tmp)
        (t / "c.cnf").write_text(CONF, encoding="utf-8")
        key, cert, pack = str(t / "k.pem"), str(t / "c.pem"), str(t / "i.p12")
        _run(OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", str(DAYS), "-keyout", key, "-out", cert,
             "-config", str(t / "c.cnf"))
        _run(OPENSSL, "pkcs12", "-export", "-inkey", key, "-in", cert, "-out", pack, "-passout", f"pass:{password}",
             "-name", NAME)
        fingerprint = _run(OPENSSL, "x509", "-in", cert, "-noout", "-fingerprint", "-sha1")
        _run("security", "create-keychain", "-p", password, str(chain))
        _run("security", "set-keychain-settings", str(chain))  # 不自动锁
        _run("security", "import", pack, "-k", str(chain), "-P", password, "-T", "/usr/bin/codesign")
        _run("security", "set-key-partition-list", "-S", "apple-tool:,apple:", "-s", "-k", password, str(chain))
    secret = folder / "password"
    fd = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(password)
    # 最后写：有它才算建好
    (folder / "identity").write_text(fingerprint.split("=", 1)[1].strip().replace(":", ""), encoding="utf-8")


def args(user_data: Path) -> list[str]:
    """codesign 的签名参数；第一次用时建证书。"""
    folder = user_data / "signing"
    identity, chain = folder / "identity", folder / "signing.keychain-db"
    if not (identity.is_file() and chain.is_file()):
        _make(folder)
    _run("security", "unlock-keychain", "-p", (folder / "password").read_text(encoding="utf-8"), str(chain))
    return ["--sign", identity.read_text(encoding="utf-8"), "--keychain", str(chain)]
