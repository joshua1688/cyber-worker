from cyber_worker.engine.item_links import lacking, shared

ASK = "找 5 个便宜又像的，列出价格、链接"
ANSWER = """## 3. 腰精裤 4.0
- **价格**：¥331 起
- **链接**：https://wiki.example.com/p/g8m0z3n/

## 4. 云感裤
- **链接**：https://www.example.com/p/1/

## 5. 薄云感九分
- **价格**：暂无报价
- **链接**：https://wiki.example.com/p/g8m0z3n
"""


def test_two_items_with_one_link_are_named():
    got = shared(ASK, ANSWER)
    assert len(got) == 1 and "第 3 条「腰精裤 4.0」、第 5 条「薄云感九分」" in got[0]


def test_only_when_links_were_asked_for_and_not_for_sources():
    assert shared("找 5 个便宜又像的", ANSWER) == []
    cited = "1. 甲\n出处：https://a.example.com/x\n2. 乙\n出处：https://a.example.com/x"
    assert shared(ASK, cited) == []
    summary = "1. 甲\n链接：https://a.example.com/x\n## 总结\n最值的是甲，链接 https://a.example.com/x"
    assert shared(ASK, summary) == []


def test_links_written_as_markdown_in_a_plain_list():
    got = shared("每个给网址", "1. 甲 [购买链接](https://a.example.com/x)\n2. 乙 [购买链接](https://a.example.com/x)")
    assert len(got) == 1


def test_every_item_must_have_what_was_asked_of_each():
    answer = ("**1. 迪卡侬紧身裤**\n- 价格：79.9元\n- 链接：https://a.example.com/p/1/\n\n**2. 萝莉瑜伽裤**\n- 价格：119 元\n\n"
              "**3. 鲨鱼裤**\n- 价格没查到\n- 链接：没查到\n\n---\n**总结**：第 2 件 119 元，链接 https://a.example.com/p/2")
    got = lacking(ASK, answer)
    assert len(got) == 1 and "第 2 条「萝莉瑜伽裤」没给链接" in got[0]
    assert lacking("找 5 个便宜又像的", answer) == [] and lacking("把这个链接里的 5 个讲讲", answer) == []


def test_a_price_asked_of_other_things_is_not_asked_of_the_items():
    said = "帮我选医院，上网查查各家大概的价格，医保怎么报，要提前多久预约、带什么材料，最后列 5 个该问医院的问题"
    assert lacking(said, "1. 总费用多少？\n2. 能不能陪产？\n3. 住几天？") == []
    said = "各挑 2 家，比一比大概多少钱，再列出一定要问的话"
    assert lacking(said, "1. 甲院 5000 元\n2. 乙院 6000 元\n## 要问的\n1. 住几天\n2. 能不能陪\n3. 怎么报") == []


def test_a_link_to_buy_from_is_the_page_of_that_item():
    from cyber_worker.engine.item_links import is_item_page
    good = ("https://www.taobao.com/list/item/902616553126.htm", "https://item.jd.com/100012.html",
            "https://wiki.example.com/p/g8m0z3n/",
            "https://detail.tmall.com/item.htm?id=6123", "https://www.apple.com.cn/iphone-17/")
    bad = ("https://www.uniqlo.com/cn/", "https://www.taobao.com", "https://s.taobao.com/search?q=1", "https://x.example.com/brand/42.html",
           "https://www.taobao.com/list/product/%E7%B1%B3.htm", "https://www.bilibili.com/video/BV1/", "https://post.example.com/p/a03/")
    assert all(map(is_item_page, good)) and not any(map(is_item_page, bad))
    answer = "1. 甲 79 元\n链接：https://www.uniqlo.com/cn/\n2. 乙 80 元\n没查到商品链接，品牌页 https://x.example.com/brand/42.html"
    got = lacking(ASK, answer)
    assert len(got) == 1 and "第 1 条「甲 79 元」的链接不是它自己的商品页" in got[0]
    videos = "1. 甲\nhttps://www.bilibili.com/video/BV1/\n2. 乙\nhttps://www.bilibili.com/video/BV2/"
    assert lacking("挑 5 个视频，每个带上链接", videos) == []


def test_the_title_seen_for_a_link_must_be_about_that_item():
    answer = ("1. 小熊空气炸锅 Q5，199 元\n链接：https://shop.example.com/x/1981\n"
              "2. 山本空气炸锅，259 元\n链接：https://shop.example.com/x/1982")
    titles = {"https://shop.example.com/x/1981": "厨房小家电 价格_图片_品牌",
              "https://shop.example.com/x/1982": "山本空气炸锅 5L 官方旗舰店"}
    got = lacking(ASK, answer, titles)
    assert len(got) == 1 and "第 1 条" in got[0]
    assert lacking(ASK, answer) == []  # 没见过的网址看不出来，不冤枉
