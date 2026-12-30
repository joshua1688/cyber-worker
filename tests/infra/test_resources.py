import json
import zipfile

import pytest

from cyber_worker.infra import resources
from cyber_worker.infra.resources import Packs, PackUnavailable, merge


def _zip(path, key, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(f"{key}/{name}", data)
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _packs(tmp_path, index):
    served = tmp_path / "served"

    def download(url, dst, progress, stop, sha256=""):
        src = served / url.rsplit("/", 1)[-1]
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        progress(dst.stat().st_size)
        return dst
    return Packs(tmp_path / "user_data", base="http://x/", get_json=lambda url: index, download=download)


def test_ensure_downloads_unpacks_marks_and_then_skips(tmp_path):
    (tmp_path / "served").mkdir()
    sha = _zip(tmp_path / "served" / "stickers-a.zip", "stickers", {"index.json": "{}", "emo/1.png": "x"})
    p = _packs(tmp_path, {"stickers": {"version": "v1", "file": "stickers-a.zip", "size": 10, "sha256": sha}})
    assert p.status(["stickers"])["state"] == "no"
    got = p.ensure("stickers")
    assert (got / "index.json").read_text() == "{}" and (got / "emo/1.png").is_file()
    assert json.loads((got / resources.PACK_MARK).read_text())["version"] == "v1"
    assert p.status(["stickers"])["state"] == "ok"
    p._download = lambda *a, **k: pytest.fail("装好了不再下")
    assert p.ensure("stickers") == got


def test_missing_pack_says_so(tmp_path):
    p = _packs(tmp_path, {})
    with pytest.raises(PackUnavailable, match="还没有"):
        p.ensure("stickers")


def test_merge_needs_both():
    assert merge({"state": "ok", "size": 5}, {"state": "ok", "size": 7}) == {"state": "ok", "size": 12}
    assert merge({"state": "ok", "size": 5}, {"state": "no", "size": 7})["state"] == "no"
    go = merge({"state": "ok", "size": 5}, {"state": "go", "size": 7, "got": 2, "eta": 3})
    assert go["state"] == "go" and go["got"] == 7 and go["eta"] == 3
    assert merge({"state": "bad", "error": "没网"}, {"state": "no"})["error"] == "没网"


def test_status_never_waits_for_the_network(tmp_path):
    import threading
    gate = threading.Event()
    p = Packs(tmp_path, get_json=lambda url: gate.wait(5) and {"stickers": {"file": "a.zip", "sha256": "x", "unpacked": 9}})
    assert p.status(["stickers"]) == {"state": "no", "size": 0}  # 清单还没读到：先回 0，不等
    gate.set()
    import time
    end = time.time() + 2
    while p.status(["stickers"])["size"] != 9 and time.time() < end:
        time.sleep(0.02)
    assert p.status(["stickers"])["size"] == 9


def _bundled(tmp_path):
    src = tmp_path / "bundled"
    for name in resources.BUNDLED:
        (src / name).mkdir(parents=True)
        (src / name / "a.txt").write_text(name)
    return src


def test_bundled_resources_are_placed_once_and_stay_removed(tmp_path):
    src, data = _bundled(tmp_path), tmp_path / "user_data"
    assert resources.install_bundled(data, str(src)) == list(resources.BUNDLED)
    assert (data / "models/bge/a.txt").read_text() == "models/bge"
    import shutil
    shutil.rmtree(data / "stickers")  # 用户在设置里删掉
    assert resources.install_bundled(data, str(src)) == [] and not (data / "stickers").exists()


def test_bundled_resources_never_replace_what_the_user_has(tmp_path, monkeypatch):
    src, data = _bundled(tmp_path), tmp_path / "user_data"
    (data / "stickers").mkdir(parents=True)
    (data / "stickers/mine.txt").write_text("mine")
    assert resources.install_bundled(data, str(src)) == ["models/bge"]
    assert not (data / "stickers/a.txt").exists()
    monkeypatch.delenv(resources.BUNDLED_ENV, raising=False)
    assert resources.install_bundled(tmp_path / "other") == []  # 从源码跑的：什么都不做
