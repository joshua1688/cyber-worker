"""手机发来的图片、文件：图片进图片库拿编号，别的存成文件拿路径，空的和太大的不留半截。"""
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from cyber_worker.automation.agent.loop import tasky
from cyber_worker.studio.phone_access import POST_PATHS
from cyber_worker.studio.routes import phone_upload

URL = "/api/assistant/attach"


def _left(root: Path) -> list[str]:
    return sorted(p.name for p in root.rglob("*") if p.is_file() and phone_upload.FOLDER in p.parts)


def test_picture_goes_to_the_library(client, tmp_path):
    got = client.post(URL, params={"name": "a.JPG"}, content=b"jpeg-bytes").json()
    assert got["image"].startswith("chat/") or got["image"].endswith(".jpg")
    assert not _left(tmp_path)


def test_file_keeps_its_name_and_never_overwrites(client):
    a, b = (client.post(URL, params={"name": "../../合同.pdf"}, content=x).json()["file"] for x in (b"1", b"2"))
    assert (Path(a).name, Path(b).name) == ("合同.pdf", "合同-2.pdf")
    assert Path(a).read_bytes() == b"1" and phone_upload.FOLDER in Path(a).parts


def test_empty_or_too_big_leaves_nothing(client, tmp_path, monkeypatch):
    monkeypatch.setattr(phone_upload, "FILE_MAX", 3)
    assert client.post(URL, params={"name": "a.txt"}, content=b"").status_code == 400
    assert client.post(URL, params={"name": "a.txt"}, content=b"1234").status_code == 413
    assert not _left(tmp_path)


def test_phone_may_upload_and_a_file_means_work():
    assert URL in POST_PATHS
    assert tasky("看看这个文件（附件：/Users/x/a.pdf）", ())


@pytest.mark.skipif(sys.platform != "darwin", reason="用系统自带的 sips 转")
def test_iphone_photo_becomes_a_jpeg(client, tmp_path):
    png, heic = tmp_path / "x.png", tmp_path / "x.heic"
    cv2.imwrite(str(png), np.full((64, 64, 3), 128, np.uint8))
    subprocess.run(["sips", "-s", "format", "heic", str(png), "--out", str(heic)], check=True, capture_output=True)
    got = client.post(URL, params={"name": "IMG_1.HEIC"}, content=heic.read_bytes())
    assert got.status_code == 200 and got.json()["image"].endswith(".jpg")
    assert client.post(URL, params={"name": "a.heic"}, content=b"nope").status_code == 415
    assert not _left(tmp_path)
