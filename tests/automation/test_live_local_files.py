"""list_files / read_file：看本机文件夹、读文件（只读，只在主文件夹里看得见的地方）。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from cyber_worker.automation.agent.tools import local_files
from cyber_worker.automation.live import LiveRunner
from cyber_worker.engine.planner import Rejected, Situation, check


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(local_files.Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def _runner(see=None):
    r = LiveRunner(None)
    r.see = see
    r._begin = lambda *a, **k: None
    return r


def _d(**args):
    return SimpleNamespace(args=args, think="")


def test_reads_a_json_file_with_line_numbers(home):
    folder = home / "videos" / "第1-3集"
    folder.mkdir(parents=True)
    (folder / "info.json").write_text(json.dumps({"title": "第1-3集", "url": "https://example.com/a/1"}),
                                      encoding="utf-8")
    got = _runner()._read_local(None, _d(path=str(folder / "info.json")))
    assert "https://example.com/a/1" in got and "3\t" in got and "共 4 行" in got


def test_pages_through_a_long_file(home):
    (home / "log.txt").write_text("\n".join(f"第{i}行" for i in range(1, 1001)), encoding="utf-8")
    r = _runner()
    first = r._read_local(None, _d(path=str(home / "log.txt")))
    assert "from: 401" in first and "第400行" in first and "第401行" not in first
    later = r._read_local(None, _d(path=str(home / "log.txt"), **{"from": 990}))
    assert "第1000行" in later and "还有" not in later


def test_reads_gbk_text(home):
    (home / "说明.txt").write_bytes("中文说明".encode("gb18030"))
    assert "中文说明" in _runner()._read_local(None, _d(path=str(home / "说明.txt")))


def test_refuses_hidden_secret_and_outside(home, tmp_path_factory):
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id").write_text("x")
    (home / "config.toml").write_text("x")
    outside = tmp_path_factory.mktemp("other") / "a.txt"
    outside.write_text("x")
    r = _runner()
    assert "隐藏" in r._read_local(None, _d(path=str(home / ".ssh" / "id")))
    assert "密钥" in r._read_local(None, _d(path=str(home / "config.toml")))
    assert "不在你的主文件夹" in r._read_local(None, _d(path=str(outside)))
    assert "不存在" in r._read_local(None, _d(path=str(home / "nope.txt")))


def test_binary_and_image_files(home):
    (home / "a.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 100)
    (home / "b.png").write_bytes(b"\x89PNGfake")
    asked = []
    r = _runner(lambda data, ask: asked.append((data, ask)) or "一张车票")
    assert "不是文本文件" in r._read_local(None, _d(path=str(home / "a.mp4")))
    assert "一张车票" in r._read_local(None, _d(path=str(home / "b.png"), ask="几点"))
    assert asked == [(b"\x89PNGfake", "几点")]


def test_lists_a_folder(home):
    (home / "v" / "sub").mkdir(parents=True)
    (home / "v" / "info.json").write_text("{}")
    (home / "v" / "sub" / "a.srt").write_text("1")
    (home / "v" / ".hidden").write_text("x")
    r = _runner()
    got = r._list_folder(None, _d(path=str(home / "v")))
    assert "sub/" in got and "info.json" in got and ".hidden" not in got
    deep = r._list_folder(None, _d(path=str(home / "v"), pattern="**/*.srt"))
    assert "sub/a.srt" in deep and "info.json" not in deep
    assert "是文件不是文件夹" in r._list_folder(None, _d(path=str(home / "v" / "info.json")))


def test_path_is_required():
    with pytest.raises(Rejected):
        check({"think": "读", "tool": "read_file", "args": {}}, Situation(task="读一下"))
    d = check({"think": "看", "tool": "list_files", "args": {"path": "/Users/x/videos"}}, Situation(task="看看"))
    assert d.args["path"] == "/Users/x/videos"
