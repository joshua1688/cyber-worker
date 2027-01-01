"""读到的本来是一张表：按栏目放，翻页条、页码不算内容，光一个数不当赞。"""

from cyber_worker.automation.agent import feed_table
from cyber_worker.automation.agent.feed_record import record_of
from cyber_worker.automation.agent.tools.feed_pics import expand_read
from cyber_worker.engine.planner import blocks

ROWS = ["周末去哪儿 [更新第12集] | 综艺 | 日本 | 2026-09-28 09:42:17", "山里的夏天 [HD] | 剧情片 | 美国 | 2026-07-06 16:22:10",
        "旧城故事 | 动画片 | 日本 | 2023-08-31 00:25:25 | 共3条数据,当前1/1页 | 首页 | 上一页 | 1 | 尾页"]
HEAD = ["片名", "类别", "地区", "更新时间"]


def test_rows_under_a_header_stay_a_table():
    for head in ([" | ".join(HEAD)], HEAD):  # 表头读成一行，或者一格一行
        table = feed_table.table_of(["影视资源库", *head, *ROWS, "友情链接", "关于我们 | 联系方式 © 2026"])
        assert [list(r) for r in table] == [HEAD] * 3
        assert table[0]["片名"] == "周末去哪儿 [更新第12集]"
        assert table[2] == dict(zip(HEAD, ROWS[2].split(" | ")[:4], strict=True))


def test_the_site_menu_above_is_not_the_header():
    for head in ([" | ".join(HEAD)], HEAD):
        table = feed_table.table_of(["首页 | 电影 | 电视剧 | 综艺", "帮助 | 关于 | 留言 | 登录", *head, *ROWS])
        assert len(table) == 3 and list(table[0]) == HEAD
    jobs = ["张三 | 一组 | 搭帐篷", "李四 | 一组 | 做饭", "王五 | 二组 | 开车", "赵六 | 二组 | 拍照"]
    words = feed_table.table_of(["姓名 | 组别 | 分工", *jobs])
    assert len(words) == 4 and list(words[0]) == ["姓名", "组别", "分工"]  # 一个数都没有的：第一行就是表头


def test_the_card_shows_the_table_with_its_own_columns():
    feed = feed_table.to_feed(feed_table.table_of([" | ".join(HEAD), *ROWS]))
    got = blocks.check(expand_read([{"type": "read", "from": 2}], feed))
    assert got[0]["type"] == "table" and len(got[0]["rows"]) == 2 and "likes" not in str(got) and "尾页" not in str(got)
    many = expand_read([{"type": "read"}], feed * 20)
    assert [len(x["rows"]) for x in many] == [40, 20] and blocks.check(many, extra=2)


def test_icons_beside_the_like_button_are_not_text():
    rec = record_of("老陶 | 山顶的豆花好吃，十块一碗 | 3小时前 | 👍 点赞 | 1208 | 回复")
    assert rec["text"] == "山顶的豆花好吃，十块一碗" and rec["likes"] == "1208"
    assert record_of("老陶 | 👍 | 3小时前 | 回复")["text"] == "👍"  # 整条就是一个表情的是正文


def test_comments_are_not_a_table():
    said = [f"人{i} | 今天这条路真好走 | {i + 1}小时前 | {i + 3} | 回复" for i in range(6)]
    assert feed_table.table_of(["用户 | 内容 | 时间 | 点赞数 | 操作", *said]) == []
    assert feed_table.table_of([f"人{i} | 今天这条路真好走 | {i + 1}小时前" for i in range(6)]) == []  # 没有表头
    assert feed_table.table_of([" | ".join(HEAD), *ROWS[:2], "少一格 | 综艺 | 2026-07-06 16:22:10", ROWS[2]]) == []


def test_a_bare_number_is_not_likes_and_the_pager_is_not_text():
    rec = record_of(ROWS[2])
    assert rec["likes"] is None and "尾页" not in rec["text"] and "共3条" not in rec["text"]
    assert record_of("甲一 | 东西很好用 | 2天前 | 1")["likes"] is None
    assert record_of("甲一 | 东西很好用 | 2天前 | 赞 26")["likes"] == "26"
    assert record_of("甲一 | 东西很好用 | 2天前 | 26 | 回复")["likes"] == "26"
    assert feed_table.without_pager("甲一 | 首页 | 2天前") == "甲一 | 首页 | 2天前"  # 只提到一个词的不切
    assert feed_table.without_pager("甲一 | 好 | 5 | 上一页 | 1 | 2 | 下一页") == "甲一 | 好 | 5"
