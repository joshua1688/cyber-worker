"""贴截图时认是不是这一份反馈：用填进正文的内容，每份都有的占位行不算。"""
from cyber_worker.engine import issue_report
from cyber_worker.studio import feedback


def test_the_lines_that_tell_this_report_from_another():
    url = issue_report.link("a/b", "打不开", {"goal": "查票", "note": "看日落 & 拍照\n昨天还好好的"}, "problem.md", True, True)
    lines = feedback.filled_lines(url)
    assert lines == ["查票", "看日落 & 拍照", "昨天还好好的"]
    assert feedback.filled_lines("https://github.com/a/b/issues/new?template=problem.md") == []
