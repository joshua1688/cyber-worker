"""接口 / 网页记录抽取的几条通用规则（离线考题里真网站暴露出来的，这里用造的数据守住）。"""

import json

from cyber_worker.automation.netcap import records


def _items(data, url="https://x.test/api/comment/list"):
    return records.items_of(json.dumps(data).encode(), url=url)[1]


def test_own_id_beats_the_owner_id_whatever_the_key_order():
    rows = [{"note_id": "n1", "id": f"c{i}", "content": f"第{i}条", "user_info": {"nickname": f"人{i}"}}
            for i in range(3)]
    rows[1] = {"id": "c1", "note_id": "n1", "content": "第1条", "user_info": {"nickname": "人1"}}
    got = _items({"data": {"comments": rows}})
    assert [g["id"] for g in got] == ["c0", "c1", "c2"]


def test_quoted_reply_is_not_the_items_own_text():
    rows = [{"reply_id": f"r{i}", "reply_info": {"reply_id": f"r{i}", "reply_content": f"短{i}"},
             "user_info": {"user_name": f"人{i}"},
             "parent_reply": {"reply_content": "被回复的那条话要长得多得多得多得多得多"}} for i in range(2)]
    assert [g["text"] for g in _items({"data": rows})] == ["短0", "短1"]


def test_name_keys_ending_in_uname_and_title_keys():
    rows = [{"pid": f"p{i}", "content": f"回帖{i}", "author": {"puname": f"人{i}"}} for i in range(2)]
    assert [g["who"] for g in _items({"list": rows})] == ["人0", "人1"]
    cards = [{"id": f"n{i}", "note_card": {"display_title": f"标题{i}", "user": {"nickname": "某人"}}} for i in range(2)]
    assert [g["title"] for g in _items({"items": cards}, url="https://x.test/feed")] == ["标题0", "标题1"]


def _page(rows: str) -> list[dict]:
    return records.items_of(f"<!doctype html><html><body>{rows}</body></html>".encode(), page=True)[1]


def test_flat_tree_by_indent_gets_parents():
    row = ('<tr class="row" id="{id}"><td class="ind" indent="{d}"></td><td><a href="user?id={w}">{w}</a> '
           '<span class="age" title="2026-12-14T11:50:42">1 hour ago</span><div class="commtext">说了{id}</div></td></tr>')
    html = "<table>" + "".join(row.format(id=i, d=d, w=f"u{i}") for i, d in [(1, 0), (2, 1), (3, 2), (4, 1), (5, 0)]) \
        + "</table>"
    got = {g["id"]: g.get("parent") for g in _page(html)}
    assert got == {"1": None, "2": "1", "3": "2", "4": "1", "5": None}


def test_naive_machine_time_is_utc():
    html = ('<div class="c" id="1"><a href="/user/a">a</a><span class="age" title="2026-12-14T11:50:42"></span>'
            '<p class="content">第一条</p></div><div class="c" id="2"><a href="/user/b">b</a>'
            '<span class="age" title="2026-12-14T11:50:42"></span><p class="content">第二条</p></div>')
    assert _page(html)[0]["at"] == "2026-12-14T11:50:42+00:00"


def test_quote_block_does_not_lend_its_author_or_words():
    item = ('<li class="comment-item" data-cid="{i}"><h4><a href="/people/{w}/">{w}</a>'
            '<span class="pubtime">2026-12-12 19:46:49 浙江</span></h4>'
            '<div class="reply-quote"><div class="reply-quote-content"><span>被引用的那句话写得长长长长长长长长</span>'
            '<a href="/people/zz/">别人</a></div></div><div class="reply-content"><p>{t}</p></div></li>')
    html = "<ul>" + item.format(i=1, w="甲", t="我说的") + item.format(i=2, w="乙", t="我也说") + "</ul>"
    got = [(g["who"], g["text"]) for g in _page(html)]
    assert got == [("甲", "我说的"), ("乙", "我也说")]
    assert all(g["at"].startswith("2026-12-12T19:46:49") for g in _page(html))


def test_nested_same_kind_elements_are_replies_and_template_content_counts():
    one = ('<x-comment author="{w}" thingid="{i}" depth="{d}"><div slot="comment" class="md">{t}</div>{kids}</x-comment>')
    html = "<template for='s1'><div>" + one.format(
        w="a", i="t1", d=0, t="外面那条", kids=one.format(w="b", i="t2", d=1, t="里面回复", kids="")) + \
        one.format(w="c", i="t3", d=0, t="另一条", kids="") + "</div></template>"
    got = {(g["who"], g["text"], g.get("parent")) for g in _page(html)}
    assert ("a", "外面那条", None) in got and ("b", "里面回复", "t1") in got and ("c", "另一条", None) in got
