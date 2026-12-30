"""封面标题：挑最勾人的，编的、别扭的、放不下的不用；模型用不了退回原标题。"""
from cyber_worker.engine import cover_frame, cover_title


def asker(titles, scores):
    replies = [{"titles": titles}, {"scores": scores}]
    return lambda system, user: replies.pop(0)


def test_the_strongest_true_title_wins():
    rows = [{"l1": "15人团队", "l2": "只剩1人", "key": "1人"}, {"l1": "老板跑路", "l2": "没人管", "key": "跑路"},
            {"l1": "人类完蛋", "l2": "是错觉", "key": "完蛋"}]
    got = cover_title.write("AI 接手工作", "15人团队现在1个人搞定", asker(rows, [
        {"n": 1, "pull": 8, "natural": 9, "true": True}, {"n": 2, "pull": 10, "natural": 9, "true": False},
        {"n": 3, "pull": 6, "natural": 9, "true": True}]))
    assert [t.lines for t in got] == [("15人团队", "只剩1人"), ("人类完蛋", "是错觉")]


def test_numbers_must_come_from_the_video_and_lines_must_fit():
    source = "合同450亿"
    ok = cover_title.CoverTitle(("450亿合同", "要黄了？"))
    assert cover_title.usable(ok, source)
    assert not cover_title.usable(cover_title.CoverTitle(("900亿合同", "要黄了？")), source)
    assert not cover_title.usable(cover_title.CoverTitle(("这一行实在是写得太长了",)), source)
    assert not cover_title.usable(cover_title.CoverTitle(("震惊", "快看")), source)


def test_without_a_model_the_own_title_is_used():
    assert cover_title.write("从养老院出来后，我决定放弃婚姻了", "", None)[0].lines
    assert cover_title.write("徒步", "", lambda s, u: None)[0].lines == ("徒步",)
    long = cover_title.fallback("一二三四五六七八九十一二三四五六").lines
    assert len(long) == 2 and all(cover_title.width(x) <= cover_title.LINE_MAX for x in long)


def test_frame_choice_reads_numbers_written_as_text_and_keeps_every_frame():
    got = cover_frame.choose([b"a", b"b", b"c"], "x", lambda s, u, i: {
        "order": ["2", 9],
        "subjects": [{"n": "2", "box": ["100", "200", "300", "400"]}, {"n": 1, "box": [0, 0, 1000, 1000]}, None]})
    assert got.order == (1, 0, 2)
    assert set(got.subjects) == {1}
    assert cover_frame.choose([b"a"], "x", None).order == (0,)
