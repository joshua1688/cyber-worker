"""抓包里的文件下载：认得出来，地址写完整。"""
from types import SimpleNamespace as NS

import pytest

from cyber_worker.automation.agent.tools.network import _link
from cyber_worker.automation.netcap.classify import kind_of

APK = "application/vnd.android.package-archive"


@pytest.mark.parametrize(("url", "headers", "want"), [
    ("https://cdn.example.com/a?id=1", [("Content-Type", APK)], "file"),
    ("https://cdn.example.com/app.apk?sign=x", [("Content-Type", "application/octet-stream")], "file"),
    ("https://example.com/export", [("Content-Type", "text/plain"), ("Content-Disposition", "attachment")], "api"),
    ("https://example.com/get", [("Content-Type", "application/octet-stream"), ("Content-Disposition", "attachment")], "file"),
    ("https://example.com/feed", [("Content-Type", "application/json"), ("Content-Disposition", "attachment")], "api"),
    ("https://example.com/feed.bin", [("Content-Type", "application/octet-stream")], "other"),
    ("https://example.com/a.mp4", [("Content-Type", "video/mp4")], "media"),
    ("https://example.com/a.pdf", [("Content-Type", "application/pdf")], "file"),
])
def test_downloads_are_their_own_kind(url, headers, want):
    assert kind_of(url, [], headers) == want


def test_file_links_keep_their_signature_and_others_are_masked():
    signed = "https://cdn.example.com/app.apk?token=abc123"
    assert _link(NS(kind="file", url=signed)) == signed
    assert "abc123" not in _link(NS(kind="api", url="https://example.com/api?token=abc123"))
