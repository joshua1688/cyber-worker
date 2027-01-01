import json

from cyber_worker.automation.media import page_title as pt

BILI = "https://www.bilibili.com/video/BV1/"


def test_clean_drops_the_site_name_and_trailing_topics():
    assert pt.clean("AI对就业市场的冲击_哔哩哔哩_bilibili", BILI) == "AI对就业市场的冲击"
    assert pt.clean("奇怪话？#Ai #智能体 #token工厂_哔哩哔哩_bilibili", BILI, "哔哩哔哩") == "奇怪话？"
    assert pt.clean("Never Gonna Give You Up (Official Video) - YouTube", "https://www.youtube.com/watch?v=x") \
        == "Never Gonna Give You Up (Official Video)"
    assert pt.clean("一首歌 - 抖音", "https://www.douyin.com/video/1", "抖音") == "一首歌"
    assert pt.clean("2026-11-17 周末徒步 vlog", "https://example.com/v") == "2026-11-17 周末徒步 vlog"


def test_clean_rejects_pages_that_are_not_the_video():
    for t in ("安全验证", "Just a moment...", "登录 - 某网站", "404 Not Found", "抖音", "bilibili"):
        assert pt.clean(t, "https://www.douyin.com/" if t == "抖音" else BILI, "抖音") == ""


def _helper(tmp_path, rows, delay=0.0):
    lines = "".join(f"echo '{json.dumps(r, ensure_ascii=False)}'; sleep {delay}\n" for r in rows)
    path = tmp_path / "helper.sh"
    path.write_text("#!/bin/sh\n" + lines + "sleep 5\n", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def test_read_waits_past_a_site_name_for_the_real_title(tmp_path):
    rows = [{"title": "抖音-记录美好生活", "site": "抖音"}, {"title": "徒步攻略 - 抖音", "site": "抖音"}]
    got = pt.read("https://www.douyin.com/video/1", _helper(tmp_path, rows, 0.2), wait=15, grace=2)  # 电脑忙时起一个脚本就要几秒
    assert got == "徒步攻略"


def test_read_prefers_og_title_and_gives_up_quietly(tmp_path):
    rows = [{"title": "x_哔哩哔哩_bilibili", "og": "周末徒步_哔哩哔哩_bilibili"}]
    assert pt.read(BILI, _helper(tmp_path, rows), wait=15, grace=0.2) == "周末徒步"
    assert pt.read(BILI, str(tmp_path / "missing"), wait=1) == ""
    assert pt.read(BILI, _helper(tmp_path, []), wait=0.5) == ""
