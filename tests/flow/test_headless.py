"""后台网页（headless）：Python 这边只认外壳的命令行和按行输出，用一个假外壳测，哪个平台都能跑。"""
from __future__ import annotations

import json
import sys

from cyber_worker.flow.media import headless, page_title, sniff


def _shell(tmp_path, rows, pause=0.0):
    """假外壳：照命令行（链接 等几秒 脚本路径）把要说的行打出来，说完等 pause 秒。"""
    path = tmp_path / "shell"
    body = "\n".join(f"print({json.dumps(json.dumps(r, ensure_ascii=False))}, flush=True)" for r in rows)
    path.write_text(f"#!{sys.executable}\nimport sys, time\nassert len(sys.argv) == 4 and sys.argv[3].endswith('.js')\n"
                    f"{body}\ntime.sleep({pause})\n")
    path.chmod(0o755)
    return str(path)


def test_no_shell_on_this_platform_gives_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv(headless.ENV, raising=False)
    assert not headless.available()
    assert sniff.collect("https://example.com/v") == ([], "")
    assert page_title.read("https://example.com/v") == ""


def test_video_addresses_and_title_come_back_from_the_shell(tmp_path):
    shell = _shell(tmp_path, [{"title": "徒步记录"}, {"url": "https://cdn.example.com/a.m3u8", "how": "page", "page": "p"},
                              {"url": "https://cdn.example.com/a.m3u8", "how": "net"}, {"oops": 1}])
    found, title = sniff.collect("https://example.com/v", path=shell, wait=3, settle=0.3)
    assert [(f.url, f.how, f.page) for f in found] == [("https://cdn.example.com/a.m3u8", "page", "p")] and title == "徒步记录"


def test_title_prefers_og_title(tmp_path):
    shell = _shell(tmp_path, [{"title": "加载中"}, {"title": "家庭聚会 - 某视频网", "og": "家庭聚会", "site": "某视频网"}])
    assert page_title.read("https://example.com/v", path=shell, wait=3) == "家庭聚会"


def test_a_shell_that_hangs_is_stopped_at_the_deadline(tmp_path):
    import time
    shell = _shell(tmp_path, [], pause=30)
    t = time.monotonic()
    assert [r for r in headless.run("https://example.com/v", sniff.SCRIPT, 0.5, shell) if r] == []
    assert time.monotonic() - t < 0.5 + headless.SPARE + 1
