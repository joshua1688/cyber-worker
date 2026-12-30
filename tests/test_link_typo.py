"""模型把见过的网址抄错一个字母：换回见过的原样；真是另一个网址的不动。"""
import pytest

from cyber_worker.engine import planner
from cyber_worker.engine.planner.situation import Situation
from cyber_worker.engine.planner.tools.web import check_link_copied

SEEN = "https://www.example.com/video/somelongseriesname-author/AnCCUXwFe9.html"


@pytest.mark.parametrize(("written", "same"), [
    ("https://www.example.com/video/somelongsariesname-author/AnCCUXwFe9.html", True),   # 单词抄错一个字母
    ("https://www.example.com/video/somelongseriesname-author/AnCCUXwFe8.html", False),  # 编号不同：另一页
    ("https://www.example.com/video/anotherseriesname-author/AnCCUXwFe9.html", False),   # 差太多
    ("https://www.example.org/video/somelongsariesname-author/AnCCUXwFe9.html", False),  # 别的网站
])
def test_a_mistyped_word_goes_back_to_the_seen_link(written, same):
    assert (planner.seen_link(written, f"打开 {SEEN} 看看") == SEEN) is same


def test_numbers_in_a_slug_are_never_corrected():
    seen = "https://x.com/v/somelongseries-episode-1/AnCCUXwFe9"
    assert planner.seen_link(seen.replace("-1/", "-2/"), seen) == ""


def test_a_link_on_screen_counts_as_seen():
    s = Situation(task="重新下载试一下", screen=(("e1", f"输入框：{SEEN}"),))
    got = check_link_copied("video_download", {"url": SEEN.replace("series", "saries")}, s)
    assert got["url"] == SEEN
