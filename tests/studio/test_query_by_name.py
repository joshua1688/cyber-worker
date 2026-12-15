"""app_query 的 name：清单里只留下带这些字的条目（连同它下面的缩进行）。"""
from cyber_worker.studio.actions import only_named

LIST = ("- 牧神记 第112集（316 MB）文件：/v/牧神记 第112集.mp4\n  总结：叶秋上山\n"
        "- 海贼王 第1集（200 MB）文件：/v/海贼王.mp4\n"
        "- 牧神记 第111集（301 MB）文件：/v/牧神记 第111集.mp4")


def test_keeps_only_matching_items_with_their_lines():
    got = only_named(LIST, "牧神记")
    assert "第112集" in got and "叶秋上山" in got and "第111集" in got and "海贼王" not in got
    assert "2 条（一共 3 条）" in got


def test_says_when_nothing_matches_and_leaves_plain_text_alone():
    assert "没有带「斗罗」的" in only_named(LIST, "斗罗")
    assert only_named("还没有下载的视频", "牧神记") == "还没有下载的视频"
