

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


def test_stream_timings_are_read_from_llama_cpp_and_openai_usage():
    from cyber_worker.infra.llm.client import _timings
    llama = b'{"choices":[],"timings":{"prompt_n":812,"cache_n":24000,"prompt_ms":1503.2,"predicted_n":40}}'
    assert _timings(llama) == {"prompt": 812, "cached": 24000, "prompt_ms": 1503, "out": 40}
    openai = b'{"choices":[],"usage":{"prompt_tokens":900,"completion_tokens":12,"prompt_tokens_details":{"cached_tokens":800}}}'
    assert _timings(openai) == {"prompt": 900, "cached": 800, "out": 12}
    assert _timings(b"not json") == {}


def test_a_reply_stuck_repeating_one_bit_is_spotted():
    from cyber_worker.infra.llm.client import looping
    assert looping("好的，" + "</br>\n" * 100)                      # 卡在复读：马上停，不等满时限
    assert looping("想一想" + "}" * 500)
    assert not looping("</br>\n" * 10)                              # 还短：不下结论
    normal = "".join(f"第 {i} 段：周末去徒步，带水和面包。\n" for i in range(40))
    assert not looping(normal)                                      # 正常的长回答
    assert not looping(" " * 500)                                   # 空白不算
