"""移动设备组件：按这台电脑挑 scrcpy 官方包、按发布页的 SHA-256 校验、装好后最先被找到。不联网。"""

import io
import os
import tarfile
import time

import pytest

from cyber_worker.infra import mobile


def test_the_package_follows_this_computer():
    assert mobile.asset_name("v5.1", "darwin", "arm64") == "scrcpy-macos-aarch64-v5.1.tar.gz"
    assert mobile.asset_name("v5.1", "darwin", "x86_64") == "scrcpy-macos-x86_64-v5.1.tar.gz"
    assert mobile.asset_name("v5.1", "win32", "AMD64") == "scrcpy-win64-v5.1.zip"


def fake_tar(path):
    with tarfile.open(path, "w:gz") as t:
        for name, mode in (("scrcpy-macos-aarch64-v5.1/scrcpy", 0o755), ("scrcpy-macos-aarch64-v5.1/adb", 0o755),
                           ("scrcpy-macos-aarch64-v5.1/scrcpy-server", 0o644)):
            data = b"x"
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), mode
            t.addfile(info, io.BytesIO(data))


@pytest.mark.skipif(os.name == "nt", reason="Mac 包")
def test_install_checks_the_digest_unpacks_and_is_found_first(tmp_path, monkeypatch):
    monkeypatch.setattr(mobile.sys, "platform", "darwin")
    monkeypatch.setattr(mobile.platform, "machine", lambda: "arm64")
    seen = {}
    rel = {"tag_name": "v5.1", "assets": [{"name": mobile.asset_name("v5.1", "darwin", "arm64"), "size": 3,
                                           "browser_download_url": "https://x/scrcpy-macos-aarch64-v5.1.tar.gz",
                                           "digest": "sha256:abc"}]}

    def download(url, dst, progress, stop, sha256=""):
        seen["sha256"] = sha256
        dst.parent.mkdir(parents=True, exist_ok=True)
        fake_tar(dst)
        return dst
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.delenv("SCRCPY_SERVER_PATH", raising=False)
    kit = mobile.MobileKit(tmp_path / "mobile", get_json=lambda url: rel, download=download)
    monkeypatch.setattr(mobile, "asset_name", lambda tag: rel["assets"][0]["name"])
    assert kit.status()["state"] == "no"
    kit.start()
    for _ in range(100):
        if kit.status()["state"] == "ok":
            break
        time.sleep(0.02)
    assert kit.status()["state"] == "ok" and seen["sha256"] == "abc"
    assert os.access(tmp_path / "mobile" / "scrcpy", os.X_OK)
    assert os.environ["PATH"].split(os.pathsep)[0] == str(tmp_path / "mobile")
    assert os.environ["SCRCPY_SERVER_PATH"] == str(tmp_path / "mobile" / "scrcpy-server")
    kit.remove()
    assert not (tmp_path / "mobile").exists() and str(tmp_path / "mobile") not in os.environ["PATH"]


def test_a_release_without_this_computers_package_says_so(tmp_path):
    kit = mobile.MobileKit(tmp_path / "m", get_json=lambda url: {"tag_name": "v5.1", "assets": []})
    with pytest.raises(mobile.KitUnavailable, match="没有这台电脑能用的包"):
        kit._release()


def test_unpack_refuses_paths_that_leave_the_folder(tmp_path):
    from cyber_worker.infra import fetch
    bad = tmp_path / "bad.tar.gz"
    with tarfile.open(bad, "w:gz") as t:
        info = tarfile.TarInfo("../evil")
        info.size = 1
        t.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(OSError):
        fetch.unpack(bad, tmp_path / "out")
