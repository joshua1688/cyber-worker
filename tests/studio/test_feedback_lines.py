"""贴截图时认是不是这一份反馈：用填进正文的内容，每份都有的小标题和占位行不算。"""
from cyber_worker.engine import issue_report
from cyber_worker.studio import feedback


def test_the_lines_that_tell_this_report_from_another():
    url = issue_report.link("a/b", "打不开", {"goal": "看日落 & 拍照", "result": "打不开"}, "", True, True)
    lines = feedback.filled_lines(url)
    assert any("看日落 & 拍照" in x for x in lines) and issue_report.WAITING not in lines
    assert not any(x.startswith("#") for x in lines)
    assert feedback.filled_lines("https://github.com/a/b/issues/new?template=problem.yml") == []
