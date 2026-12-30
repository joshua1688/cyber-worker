"""连着抓几页：每页都一样的那组是菜单，不当正文。"""
from cyber_worker.engine.page_lists import content_groups
from cyber_worker.engine.ports.web import ListItem, WebList

MENU = tuple(ListItem(f"https://ex.com/cat/{c}", f"很长的分类名字{c}", "") for c in range(9))


def _page(n, menu_first):
    body = tuple(ListItem(f"https://ex.com/book/{n}-{i}", "书", "") for i in range(4))
    return WebList(f"https://ex.com/{n}", "书店", (MENU, body) if menu_first else (body, MENU))


def test_a_menu_repeated_on_every_page_is_never_the_list():
    got = content_groups([_page(1, True), _page(2, False), _page(3, True)])
    assert [g[0].url for g in got] == ["https://ex.com/book/1-0", "https://ex.com/book/2-0", "https://ex.com/book/3-0"]


def test_one_page_or_nothing_new_keeps_the_first_group():
    assert content_groups([_page(1, False)])[0][0].title == "书"
    assert content_groups([_page(1, True), _page(1, True)])[0] == MENU
    assert content_groups([WebList("https://ex.com", "空", ())]) == [()]
