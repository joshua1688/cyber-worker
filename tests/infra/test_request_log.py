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
