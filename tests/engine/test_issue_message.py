"""发到交流群的那几行：短、没有小标题、说清卡在哪一步，隐私照样抹。"""
from __future__ import annotations

from cyber_worker.engine.issue_report import PICTURE, WAITING, as_message, link


def test_message_reads_like_a_chat_line_not_a_form():
    said = as_message({"goal": "给[群名]发[消息内容]", "result": "没找到输入框，消息没发出去。", "log": "Traceback 很长",
                       "steps": "打开微信 → 点输入框（没成） → 没做成，停下来说了原因（没成）", "times": "这一天 2 次",
                       "version": "赛博打工人 1.0.0", "note": "昨天还好好的，证件 11010519491231002X"})
    assert said.splitlines() == ["遇到个问题：没找到输入框，消息没发出去", "我想让它：给[群名]发[消息内容]",
                                 "卡在「点输入框」这一步，同一天出现了 2 次", "昨天还好好的，证件 [证件号]", "赛博打工人 1.0.0"]


def test_message_leaves_out_what_is_not_known_and_cuts_long_lines():
    assert as_message({"times": "这一天 1 次"}) == "遇到个问题"
    said = as_message({"goal": "字" * 300, "result": "没成", "steps": "打开网页"})
    assert "卡在" not in said and "###" not in said and max(map(len, said.splitlines())) < 90


def test_a_picture_on_its_way_leaves_a_placeholder_where_it_will_go():
    from urllib.parse import parse_qs, urlsplit
    fields = {"goal": "查票", "note": "补充一句"}
    body = parse_qs(urlsplit(link("a/b", "t", fields, "", True, True)).query)["body"][0]
    assert body.endswith(f"{PICTURE}\n\n{WAITING}")
    form = parse_qs(urlsplit(link("a/b", "t", fields, "problem.yml", True, True)).query)
    assert form["note"] == [f"补充一句\n\n{WAITING}"]
    assert "WAITING" not in body and WAITING not in parse_qs(urlsplit(link("a/b", "t", fields, "", True)).query)["body"][0]
