"""模型请求日志：只记数字，不记说了什么。"""
import json

from cyber_worker.infra.llm import request_log


def test_a_line_has_numbers_but_not_the_words(tmp_path):
    path = tmp_path / "logs" / "llm_requests.jsonl"
    body = {"messages": [{"role": "system", "content": "规矩"}, {"role": "user", "content": "悄悄话"}], "max_tokens": 1}
    request_log.write_to(path)
    try:
        request_log.record(body, {"prompt": 10, "cached": 90, "model_text": "悄悄话"}, 1.234)
    finally:
        request_log.write_to(None)
    request_log.record(body, {}, 1.0)
    text = path.read_text(encoding="utf-8")
    row = json.loads(text)
    assert "悄悄话" not in text and "规矩" not in text and row["cached"] == 90 and row["sec"] == 1.2


def test_a_long_system_prompt_gets_a_fingerprint_even_without_tools(tmp_path):
    path = tmp_path / "log.jsonl"
    request_log.write_to(path)
    try:
        for system in ("短", "长" * 9000, "长" * 9000, "变了" + "长" * 9000):
            request_log.record({"messages": [{"role": "system", "content": system}]}, {}, 1.0)
    finally:
        request_log.write_to(None)
    marks = [json.loads(line).get("fixed") for line in path.read_text(encoding="utf-8").splitlines()]
    assert marks[0] is None and marks[1] == marks[2] and marks[3] not in (None, marks[1])

