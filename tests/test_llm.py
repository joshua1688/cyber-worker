

def test_a_complete_answer_followed_by_repetition_is_kept():
    from cyber_worker.engine.llm import parse_json
    from cyber_worker.infra.llm.client import _answered_then_more
    one = '{"think": "往左推 6", "tool": "click", "args": {"ref": "e3"}}'
    assert parse_json(one + "\n}\n}\n}") == {"think": "往左推 6", "tool": "click", "args": {"ref": "e3"}}
    assert parse_json(one + "\n" + one)["tool"] == "click"  # 复读了一遍
    assert _answered_then_more(one + "\n}")  # 写完还在写：可以收手了
    assert not _answered_then_more(one)  # 刚写完：等它自己结束
    assert not _answered_then_more('{"think": "写到一半 }', )  # 引号里的 } 不算
    assert not _answered_then_more("<think>{\"a\": 1} 想想</think>")  # 还没想完
