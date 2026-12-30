"""浏览器里读的列表 → 标题 + 链接的清单：链接按页面上的写法推，推不出就不算清单。"""
from cyber_worker.automation.agent.tools.title_list import entries, with_urls

VIDEOS = [{"kind": "video", "id": f"BV{n}abc", "title": f"第 {n} 个视频", "text": "简介"} for n in range(5)]
LINKS = ["https://ex.com/", *(f"https://www.ex.com/video/BV{n}abc/?from=space" for n in range(2))]


def test_links_follow_the_form_seen_on_the_page():
    got = entries(VIDEOS, LINKS)
    assert [(x.title, x.url) for x in got][4] == ("第 4 个视频", "https://www.ex.com/video/BV4abc/") and len(got) == 5


def test_ids_in_the_query_work_too():
    got = with_urls([{"id": "1001"}, {"id": "1002"}], ["https://ex.com/item?id=1001", "https://ex.com/item?id=1002"])
    assert [x["url"] for x in got] == ["https://ex.com/item?id=1001", "https://ex.com/item?id=1002"]


def test_one_link_is_not_a_form_and_own_urls_stay():
    assert entries(VIDEOS, LINKS[:2]) == []
    own = [{**v, "url": "https://ex.com/own"} for v in VIDEOS]
    assert {x.url for x in entries(own, LINKS)} == {"https://ex.com/own"}


def test_comments_are_not_a_title_list():
    assert entries([{**v, "kind": "comment"} for v in VIDEOS], LINKS) == []
