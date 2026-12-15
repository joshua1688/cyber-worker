

def test_bare_link_asks_first_unless_habit():
    from dataclasses import replace

    from cyber_worker.engine.planner.checks import bare_link
    from cyber_worker.engine.planner.situation import Situation
    s = Situation(task="https://avbebe.example/archives/1")
    assert bare_link(s)
    assert not bare_link(replace(s, habit="只下载"))
    assert not bare_link(replace(s, task="https://avbebe.example/archives/1 下一下"))
    assert not bare_link(replace(s, task="/Users/demo/Movies/a.mp4"))  # 本机文件不在这条里
