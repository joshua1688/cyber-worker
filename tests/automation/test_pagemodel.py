"""页面模型：画面（结构）+ 抓包（数据）对齐，再出积木。"""

from __future__ import annotations

from cyber_worker.automation.pagemodel import align, present
from cyber_worker.engine.planner import blocks

RECORDS = [
    {"kind": "comment", "id": "1", "who": "张三", "text": "这一段讲得很清楚，第二遍才看懂后面那个例子",
     "at": "2026-12-01T10:00:00", "likes": 120, "replies": 1, "avatar": "https://img.example.com/a.jpg",
     "path": "$.data.replies"},
    {"kind": "comment", "id": "2", "parent": "1", "who": "李四", "text": "同感，后面那个例子确实要多看一遍", "likes": 3,
     "path": "$.data.replies[0].replies"},
    {"kind": "comment", "id": "3", "who": "王五", "text": "周末徒步群里有人推荐的，果然不错", "likes": 9,
     "path": "$.data.replies"},
    {"kind": "comment", "id": "4", "who": "赵六", "text": "还没滚到的一条，接口里先拿到了", "likes": 1,
     "path": "$.data.replies"},
]
SCREEN = [
    {"who": "张三", "text": "这一段讲得很清楚，第二遍才看懂…展开", "time": "3小时前"},
    {"who": "", "text": "同感，后面那个例子确实要多看一遍", "depth": 1},
    {"who": "王五", "text": "周末徒步群里有人推荐的，果然不错", "time": "昨天"},
    {"who": "路人", "text": "画面上有、接口里没有的一条（写死在网页里）"},
]


def test_build_takes_values_from_data_and_order_from_screen():
    m = align.build(SCREEN, RECORDS, url="https://www.example.com/v/1", site="example.com")
    first, reply, _third, extra, hidden = m.nodes
    assert first.get("text").endswith("例子") and first.data["text"].source == "both" and first.get("likes") == 120
    assert first.get("time") == "3小时前" and first.data["at"].path == "$.data.replies"
    assert reply.get("who") == "李四" and reply.data["who"].source == "data" and reply.parent == 0 and reply.depth == 1
    assert extra.id == "" and extra.data["text"].source == "screen" and extra.seen
    assert not hidden.seen and hidden.get("who") == "赵六"
    assert m.kind == "comment" and m.bound == {"$.data.replies": "comment"}
    assert align.coverage(m) == {"screen": 4, "both": 3, "screen_only": 1, "data_only": 1}
    assert m.schema_org()[1]["@type"] == "Comment" and m.schema_org()[1]["parentItem"] == {"@id": "#0"}


def test_views_make_valid_blocks():
    m = align.build(SCREEN, RECORDS)
    thread = present.to_blocks(m)
    assert thread[1]["quote"].startswith("张三：") and "赞 120" in thread[0]["note"]
    top = present.to_blocks(m, sort="likes", top=2, seen_only=True)
    assert [b["who"] for b in top] == ["张三", "王五"]
    table = present.to_blocks(m, view="table")
    assert table[0]["columns"][0] == "谁" and len(table[0]["rows"]) == 5
    for got in (thread, top, table, present.to_blocks(m, view="article")):
        blocks.check(got)  # 出的积木过得了 show 的检查


def _model(records, screen=()):
    return align.build(list(screen), records)


def test_choose_by_structure():
    comments = _model(RECORDS, SCREEN)
    assert present.choose(comments)[0] == "thread"
    goods = _model([{"kind": "product", "id": str(i), "title": f"登山鞋 {i} 号", "text": "防水透气", "price": f"{199 + i}"}
                    for i in range(5)])
    assert present.choose(goods)[0] == "table" and present.to_blocks(goods)[0]["type"] == "table"
    article = _model([{"kind": "article", "id": "a", "title": "周末徒步指南", "text": "第一段。" * 200}])
    got = present.to_blocks(article)
    assert got[0] == {"type": "heading", "text": "周末徒步指南"} and got[1]["type"] == "text"
    pics = align.build([{"who": "", "text": f"图 {i}", "pics": [f"20261213/{i:016x}"]} for i in range(4)], [])
    assert present.choose(pics)[0] == "images" and len(present.to_blocks(pics)[0]["images"]) == 4


def test_wide_table_falls_back_to_thread():
    long = _model([{"kind": "comment", "id": str(i), "who": "张三", "text": "很长的一段话" * 60, "likes": 5} for i in range(3)])
    assert present.to_blocks(long, view="table")[0]["type"] == "message"


def test_page_block_expands_from_read():
    from cyber_worker.automation.agent.tools.feed_pics import expand_read, read_count

    tree = expand_read([{"type": "callout", "text": "大家主要在说例子"}, {"type": "page", "sort": "likes", "top": 2}],
                       [], _model(RECORDS, SCREEN))
    assert [b["type"] for b in tree] == ["callout", "message", "message"] and read_count(tree) == 2
    assert blocks.check(blocks.check([{"type": "page", "view": "table", "top": "3"}]) and tree, extra=2)


def test_unseen_records_of_another_kind_are_left_out():
    from cyber_worker.automation.pagemodel import align
    screen = [{"who": "甲", "text": "第一条评论说的话很长", "time": "1小时前"}]
    records = [{"kind": "comment", "id": "1", "who": "甲", "text": "第一条评论说的话很长"},
               {"kind": "comment", "id": "2", "who": "乙", "text": "画面上没读到的评论"},
               {"kind": "video", "id": "9", "who": "PANews", "text": "旁边推荐的视频标题", "duration": "02:44"}]
    model = align.build(screen, records)
    assert [n.get("who") for n in model.nodes] == ["甲", "乙"]
