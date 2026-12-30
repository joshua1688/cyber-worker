"""一个网页列着很多集：按集数挑，不拿第一个顶替（test_video_fetch 的小网站）。"""

import pytest
from test_video_fetch import _write, server  # noqa: F401

from cyber_worker.automation.media import episodes
from cyber_worker.automation.media import video_fetch as vf


def _fetch(tmp_path, url, episode=0, title=""):
    f = vf.Fetcher(tmp_path / "out", say=lambda **kw: None)
    f.episode, f.title = episode, title
    return f, f.fetch(url)


@pytest.fixture(autouse=True)
def no_background_page(monkeypatch):
    monkeypatch.setattr(vf.sniff, "available", lambda: False)


def test_reads_both_ways_of_listing_episodes():
    listed = '<a href="x">第01集$https://a.b/1.m3u8</a><a>第150集$https://a.b/150.m3u8</a><a>第150集$https://c.d/150.m3u8</a>'
    assert episodes.episodes_of(listed, "https://a.b/") == {1: "https://a.b/1.m3u8", 150: "https://a.b/150.m3u8"}
    links = '<a href="/play/1.html"><span>第1集</span></a><a href="/play/2.html">第 2 集 完结</a><a href="/n">看第3集的人说</a>'
    assert episodes.episodes_of(links, "https://a.b/v/") == {1: "https://a.b/play/1.html", 2: "https://a.b/play/2.html"}


def test_the_wanted_episode_is_taken_not_the_first(tmp_path, server):  # noqa: F811
    _write(tmp_path / "a.mp4")
    want = _write(tmp_path / "b.mp4")
    want.write_bytes(want.read_bytes() + b"\0\0\0\x08free")  # 和第 1 集分得开
    (tmp_path / "show.html").write_text(
        f"<title>某剧剧情介绍</title><a>第01集${server}/a.mp4</a><a>第02集${server}/b.mp4</a>")
    f, got = _fetch(tmp_path, f"{server}/show.html", 2, "某剧 第02集")
    assert got.read_bytes() == want.read_bytes()
    assert got.stem == "某剧 第02集"              # 定好的名字不被网页标题盖掉
    assert f.source == f"{server}/b.mp4"          # 记那一集自己的地址
    with pytest.raises(ValueError, match="没有第 9 集，只有第 1–2 集"):
        _fetch(tmp_path, f"{server}/show.html", 9)
    with pytest.raises(ValueError, match="没说要下哪一集"):
        _fetch(tmp_path, f"{server}/show.html")


def test_an_episode_link_to_its_own_page_is_followed(tmp_path, server):  # noqa: F811
    _write(tmp_path / "b.mp4")
    (tmp_path / "p2.html").write_text('<video src="b.mp4"></video><a href="p1.html">第1集</a><a href="p2.html">第2集</a>')
    (tmp_path / "list.html").write_text('<a href="p1.html">第1集</a><a href="p2.html">第2集</a>')
    assert _fetch(tmp_path, f"{server}/list.html", 2)[0].source == f"{server}/b.mp4"
    assert _fetch(tmp_path, f"{server}/p2.html")[1].exists()  # 播放页旁边的选集栏不碍事


def test_a_403_does_not_claim_a_login_is_needed(tmp_path, server):  # noqa: F811
    with pytest.raises(vf.Blocked, match="地址不完整"):
        _fetch(tmp_path, f"{server}/members/i")


def test_episode_numbers_come_from_titles_or_else_from_download_order():
    from cyber_worker.automation.media.episodes import numbers_of
    assert numbers_of([("牧神记 第103集", "5"), ("牧神记 第2集", "9"), ("牧神记 第30集", "7")]) == [103, 2, 30]
    assert numbers_of([("处男以为的", "2"), ("社恐博士", "1"), ("iPhone 15 怎么选", "3")]) == [2, 1, 3]
    assert numbers_of([("剧 第1集", "1"), ("剧 第2集", "2"), ("剧 第2集 重传", "3"), ("花絮", "4")]) == [1, 2, 3, 4]
    assert numbers_of([("某剧 EP03", "1"), ("某剧 ep1", "2")]) == [3, 1]
