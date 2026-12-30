"""商品清单页里每样东西自己的链接。"""
from cyber_worker.infra.web.lookup import HttpWebLookup
from cyber_worker.infra.web.priced_links import priced_links

BASE = "https://shop.example/coats"


def card(name: str, price: str, n: int) -> str:
    return (f'<li><a href="/item/p{n}.html"><img src="x.jpg"></a><span>NEW</span>'
            f'<h2><a href="/item/p{n}.html">{name}</a></h2><div>{price}</div><div>米色</div></li>')


CARDS = "".join(card(f"长款风衣第{c}款", f"¥ {400 + n}.00", n) for n, c in enumerate("甲乙丙丁"))


def test_every_item_gets_its_own_name_price_and_link():
    got = priced_links(f"<ul>{CARDS}</ul>", BASE)
    assert [(x.title, x.text, x.url) for x in got][:2] == [
        ("长款风衣第甲款", "¥ 400.00", "https://shop.example/item/p0.html"),
        ("长款风衣第乙款", "¥ 401.00", "https://shop.example/item/p1.html")]
    assert len(got) == 4


def test_a_whole_card_in_one_link_and_a_name_without_a_link():
    cards = "".join(f'<a href="/p/{n}"><div>羊毛大衣外套{c}</div><div>{n}99 元</div></a>' for n, c in enumerate("甲乙丙", 1))
    assert [x.url[-2:] for x in priced_links(cards, BASE)] == ["/1", "/2", "/3"]
    assert priced_links("".join(f"<p>羊毛大衣外套{n}</p><p>¥{n}99</p>" for n in range(1, 5)), BASE) == ()


def test_filters_and_reviews_are_left_out_and_articles_are_no_list():
    filters = '<a href="/list_1.html">2000 元以下的手机</a>'
    review = '<a href="/r/review.shtml">45 人点评过这一款</a><p>¥400</p>'
    got = priced_links(filters + CARDS + review, BASE)
    assert len(got) == 4 and all("/item/p" in x.url for x in got)
    assert priced_links('<p>去年花了 300 元，<a href="/a">详细经过在这里</a></p>', BASE) == ()
    assert priced_links("<p>没有价格</p>", BASE) == ()


def test_both_ways_of_reading_a_page_bring_the_links():
    page = f"<html><body><ul>{CARDS}</ul><p>{'店里的说明。' * 30}</p></body></html>"
    direct = HttpWebLookup(get=lambda url: (url, "text/html", page.encode()))
    assert len(direct.fetch(BASE).items) == 4
    empty = HttpWebLookup(get=lambda url: (url, "text/html", b"<html></html>"),
                          render=lambda url: (url, "大衣", "店里的说明。" * 30, page))
    assert len(empty.fetch(BASE).items) == 4
