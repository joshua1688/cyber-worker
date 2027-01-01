"""短标题里的引号：只去掉整句外面多套的一层，句子里的书名不动，不留半边。"""
import pytest

from cyber_worker.engine.issue_report import heading
from cyber_worker.engine.planner.checks import TITLE_MAX, task_title
from cyber_worker.engine.quote_marks import unquoted


@pytest.mark.parametrize(("raw", "want"), [
    ("找张译张颂文主演的电视剧《狂飙》", "找张译张颂文主演的电视剧《狂飙》"), ("《狂飙》第一集下载", "《狂飙》第一集下载"),
    ("《甲》和《乙》", "《甲》和《乙》"), ("「发下载的视频」", "发下载的视频"), ("「找《狂飙》」。", "找《狂飙》"),
    ("“查「家庭群」的消息”", "查「家庭群」的消息"), ('"搜狂飙"', "搜狂飙"), ("给「甲」和「乙」发", "给「甲」和「乙」发"),
    ("找《狂飙", "找《狂飙》"), ("找狂飙》", "找狂飙"), ("找电影《", "找电影"), ("「」", ""), ("", "")])
def test_only_the_outer_quotes_go(raw, want):
    assert unquoted(raw) == want
    assert task_title({"task_title": raw}) == (want if len(want) <= TITLE_MAX else "")


def test_a_cut_heading_keeps_its_quotes_paired():
    got = heading("下载《很长很长的名字，还带着逗号》第一集")
    assert got.startswith("下载《") and got.count("《") == got.count("》")
