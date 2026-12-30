"""剧集进度：从视频网站搜索页的字里截出片名和集数。"""
from cyber_worker.engine import episodes
from cyber_worker.engine.ports.web import SearchResult


def test_the_count_next_to_the_title_is_cut_out():
    page = "首页\n国创\n某某记\n玄幻/热血 · 2024-10-27 · 更新至第114话\n配音\n115预告"
    found, same = episodes.excerpts("某某记", page)
    assert same and found == ["国创 / 某某记 / 玄幻/热血 · 2024-10-27 · 更新至第114话 / 配音 / 115预告"]


def test_a_count_before_the_title_and_far_ones_of_other_shows():
    far = "\n".join(f"第{i}行" for i in range(12))
    found, same = episodes.excerpts("某某图", f"更新至108话\n某某图\n独播\n{far}\n更新至774话\n别的漫画")
    assert same and len(found) == 1 and "108" in found[0] and "774" not in found[0]


def test_an_alias_is_handed_over_as_uncertain_and_no_count_is_nothing():
    found, same = episodes.excerpts("甲王", "乙王\n1999更新至1180集\n动画\n甲王的一百个冷知识")
    assert found and not same
    assert episodes.excerpts("甲王", "甲王\n电影") == ([], False)


def test_a_count_beside_a_video_about_the_show_is_not_its_count():
    for line in ("与某某记年番1相关", "某某记手办", "某某记原著解读"):
        assert not episodes.excerpts("某某记", f"{line}\n更新至172集\n别的动画")[1]
    assert episodes.excerpts("某某记", "某某记 动画版\n更新至172集")[1]

    def read(url):
        return url, "", "某某记\n更新至第9集" if "bilibili" in url else "别的动画\n更新至172集"
    assert ["哔哩哔哩" in r.title for r in episodes.look_up(["某某记"], read)] == [True]  # 有对得上的，对不上的不要


def test_sites_that_fail_are_left_out():
    def read(url):
        if "bilibili" in url:
            return url, "", "某某记\n更新至第9集"
        if "iqiyi" in url:
            raise OSError("断了")
        return None
    got = episodes.look_up(["某某记"], read)
    assert len(got) == 1 and isinstance(got[0], SearchResult) and "哔哩哔哩" in got[0].title and "第9集" in got[0].snippet


def test_a_shelf_heading_split_by_highlighting_is_not_the_show():
    page = "\u200b与 \u200b\n\u200b某某记\u200b\n\u200b 年番1 相关\u200b\n2023\n独播\n更新至172集\n\u200b别的动画\u200b"
    assert not episodes.excerpts("某某记", page)[1]
    assert not episodes.excerpts("某某记", "喜欢\n某某记\n的人还看过\n更新至172集\n别的动画")[1]
