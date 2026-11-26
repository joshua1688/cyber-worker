from cyber_worker.engine.links import site_of
from cyber_worker.engine.memory import InMemoryStore as MemoryStoreInMemory
from cyber_worker.engine.sites import merge_by_site


def test_web_addresses_are_remembered_by_site_and_programs_stay_as_they_are():
    assert site_of("https://www.baidu.com/s?wd=黄河全长多少公里") == "baidu.com"
    assert site_of("https://cn.bing.com/search?q=光速") == "cn.bing.com"
    assert site_of("http://127.0.0.1:8766/slider2.html?k=1&r=5") == "127.0.0.1:8766"
    assert site_of("www.bilibili.com/video/BV1") == "bilibili.com"
    assert site_of("计算器") == "计算器" and site_of("练习画布按钮") == "练习画布按钮"
    assert site_of("main.py") == "main.py"                          # 文件名不是网址


def test_old_records_by_full_address_merge_into_one_per_site():
    classes, lessons = MemoryStoreInMemory(), MemoryStoreInMemory()
    classes.save([{"category": "none"}], "https://www.baidu.com/s?wd=a")
    classes.save([{"category": "search", "by": "user"}], "https://www.baidu.com/s?wd=b")
    classes.save([{"category": "tools"}], "计算器")
    lessons.save([{"situation": "搜不到", "action": "换个词", "confirmed": 1}], "https://www.baidu.com/s?wd=a")
    lessons.save([{"situation": "搜不到", "action": "换个词", "confirmed": 2},
                  {"situation": "广告多", "action": "跳过", "confirmed": 1}], "https://www.baidu.com/s?wd=b")
    assert merge_by_site(classes, lessons) == 4
    assert sorted(classes.names()) == ["baidu.com", "计算器"]
    assert classes.load("baidu.com") == [{"category": "search", "by": "user"}]    # 你改过的优先
    got = {r["situation"]: r["confirmed"] for r in lessons.load("baidu.com")}
    assert got == {"搜不到": 3, "广告多": 1} and lessons.names() == ["baidu.com"]
    assert merge_by_site(classes, lessons) == 0                                  # 做过一次，再做不变
