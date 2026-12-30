"""安装包里带着编好的辅助程序：直接拷出来用，不在用户电脑上编。"""
import plistlib

import pytest

from cyber_worker.studio import cover


@pytest.fixture
def packaged(tmp_path, monkeypatch):
    app = tmp_path / "helpers" / cover.COVER.app_name / "Contents"
    (app / "MacOS").mkdir(parents=True)
    (app / "MacOS" / cover.COVER.exe).write_bytes(b"new")
    (app / "Info.plist").write_bytes(cover.info_plist(cover.COVER))
    monkeypatch.setenv(cover.HELPERS_ENV, str(tmp_path / "helpers"))
    monkeypatch.setattr(cover.sys, "platform", "darwin")

    def no_compiler(*a, **k):
        raise AssertionError("不该在用户电脑上编")
    monkeypatch.setattr(cover.subprocess, "run", no_compiler)
    return tmp_path / "user_data"


def test_the_prebuilt_helper_is_copied_and_replaces_an_old_one(packaged):
    old = cover.app_path(packaged, cover.COVER) / "Contents"
    (old / "MacOS").mkdir(parents=True)
    (old / "MacOS" / cover.COVER.exe).write_bytes(b"old")
    (old / "Info.plist").write_bytes(plistlib.dumps({"CWSourceHash": "old"}))
    assert cover.install(packaged, cover.COVER) is True
    assert (old / "MacOS" / cover.COVER.exe).read_bytes() == b"new"
    assert cover.ready(packaged, cover.COVER)


def test_a_helper_missing_from_the_package_is_not_compiled(packaged):
    assert cover.install(packaged, cover.SCENE) is False


def test_a_packaged_app_does_not_rebuild_the_desktop_app(packaged, monkeypatch):
    monkeypatch.setattr(cover, "app_path", lambda *a: packaged.parent)
    monkeypatch.setattr(cover, "install", lambda *a: pytest.fail("安装包里的应用不重编自己"))
    cover.update_desktop(packaged)
