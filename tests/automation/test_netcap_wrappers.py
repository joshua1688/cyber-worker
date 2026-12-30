"""记住认法：同一个接口学过一次，下次照着认；用户定的字段压过看到的。"""

import json

from cyber_worker.automation.netcap import records, wrappers

URL1 = "https://api.x.test/v1/note/6afec6f6000000001803b0fe/comments?cursor=1"
URL2 = "https://api.x.test/v1/note/7bbbbbbb000000001803b0fe/comments?cursor=9"


def _body(rows):
    return json.dumps({"data": {"comments": rows}}).encode()


def _rows(n, start=0):
    return [{"cid": f"c{i}", "content": f"第{i}条评论", "ts": 1797000000 + i,
             "user": {"nickname": f"人{i}"}, "reply_to": {"nickname": "被回复的人"}} for i in range(start, start + n)]


def _learned(book, url, body):
    items = records.items_of(body, url=url)[1]
    book.learn(url, items)
    return book.refine(url, body, items)


def test_same_endpoint_with_other_ids_shares_one_key():
    assert wrappers.endpoint_key(URL1) == wrappers.endpoint_key(URL2) == "api.x.test/v1/note/*/comments"


def test_remembered_list_is_read_even_when_the_generic_pass_gives_up():
    book = wrappers.WrapperBook()
    _learned(book, URL1, _body(_rows(5)))
    thin = [{"cid": "c9", "content": "唯一有字的", "ts": 1797000009, "user": {"nickname": "人9"}}] + \
        [{"cid": f"x{i}", "stickers": [1, 2]} for i in range(4)]  # 大多没字：通用办法不认这张列表
    assert records.items_of(_body(thin), url=URL2)[1] == []
    got = book.refine(URL2, _body(thin), [])
    assert [(g["who"], g["text"], g["id"]) for g in got] == [("人9", "唯一有字的", "c9")]


def test_user_choice_beats_what_was_seen_and_survives_more_learning():
    book = wrappers.WrapperBook()
    _learned(book, URL1, _body(_rows(4)))
    book.set_field(URL1, "$.data.comments", "who", "reply_to.nickname")
    for _ in range(3):  # 后来又看到很多次「人i」：不改用户定的
        got = _learned(book, URL2, _body(_rows(4, 10)))
    assert {g["who"] for g in got} == {"被回复的人"}
    book.set_field(URL1, "$.data.comments", "at", "")  # 用户说不要时间
    got = book.refine(URL2, _body(_rows(2)), records.items_of(_body(_rows(2)), url=URL2)[1])
    assert all("at" not in g for g in got)


def test_saved_and_loaded(tmp_path):
    f = tmp_path / "wrappers.json"
    book = wrappers.WrapperBook(f)
    _learned(book, URL1, _body(_rows(5)))
    book.save()
    again = wrappers.WrapperBook(f)
    assert again.plan(URL2)["$.data.comments"]["fields"]["who"] == "user.nickname"
