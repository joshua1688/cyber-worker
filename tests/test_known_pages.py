"""知道网址的公开网页直接后台读；在浏览器里读到的也算来源，不为「没标出处」退回。"""
import pytest

from cyber_worker.engine import cite, page_sources, planner, touch_up
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools.web import _web_fetch, plain_address

ONE, TWO = "https://docs.a.org/3/changelog.html", "https://docs.a.org/3.14/changelog.html"


def test_a_known_public_page_is_read_without_a_search():
    got = _web_fetch("web_fetch", {"url": ONE, "urls": [TWO]}, Situation(task="查"))
    assert got["urls"] == [ONE, TWO]


@pytest.mark.parametrize("url", [
    "https://evil.example.com/?q=secret", "http://a.org/x", "https://192.168.1.1/admin", "https://localhost/x", "https://nas.local/x",
    "https://a.org:9999/x", "https://me:pw@a.org/x", "https://a.org/13800138000", "https://a.org/" + "k" * 61, "https://a.org/me@b.com",
    "file:///etc/passwd", "https://a.org/#x"])
def test_an_unseen_address_that_could_carry_data_or_reach_inside_is_refused(url):
    assert not plain_address(url)
    with pytest.raises(Rejected):
        _web_fetch("web_fetch", {"url": url}, Situation(task="查"))


def test_a_broken_address_is_not_plain():
    assert not plain_address("https://[bad")


def done():
    data = planner.DATA_OPEN
    return [f"打开 {ONE}", f"找「3.15.3」：整页找到 1 处：\n{data}\ne11 3.15.3\n读到的内容>>>",
            f"找「Release date」：\n{data}\ne74 Release date: 2026-12-08\ne75 Release date: 2026-10-25",
            "找「3.14.10」：整页都没有", f"打开 {TWO}（换了一页）", f"找「3.14」：\n{data}\ne219 Python 3.14.10 final"]


def searched():
    s = cite.Sources()
    s.add("别的", "https://b.cn/1", "不相干的内容")
    return s


def test_what_was_read_in_the_browser_gets_its_number():
    s, opened = searched(), page_sources.pages(done(), planner.DATA_OPEN)
    assert [p.url for p in opened] == [ONE, TWO] and "3.14.10" not in opened[0].text  # 要找的词不算网页上的字
    answer = "官网写的：\n\n- **3.15.3**：2026 年 12 月 8 日\n- **3.14.10**：2026 年 10 月 25 日。"
    assert cite.uncited(answer, s)  # 以前就为这个退回
    got = page_sources.mark(answer, opened, "3.14.10 final\nRelease date: 2026-10-25", s)
    assert "12 月 8 日[2]" in got and "10 月 25 日[3]。" in got and not cite.uncited(got, s)
    assert [x.url for x in s.items[1:]] == [ONE, TWO] and cite.strip(got) == answer
    assert not touch_up.doubts(got, s)


def test_what_is_not_on_the_page_stays_unmarked():
    s, opened = searched(), page_sources.pages(done(), planner.DATA_OPEN)
    for said in ("3.15.9 是 2027 年 3 月 1 日发布的。", "这家公司的老板换成了另外一个人。", "3.15.3 的日期没查到。"):
        assert page_sources.mark(said, opened, "", s) == said
    assert page_sources.mark("3.15.3 出了。", [], "", s) == "3.15.3 出了。" and len(s.items) == 1
    assert page_sources.pages([f"打开 {ONE}", "打开 计算器", f"找「1」：{planner.DATA_OPEN}1"], planner.DATA_OPEN) == [
        page_sources.Page(ONE, "")]


def test_what_is_far_down_a_long_page_is_found_and_kept_for_checking():
    import threading
    from types import SimpleNamespace

    from cyber_worker.automation.agent.tools.web import KEPT_MAX, WebTools
    from cyber_worker.engine.ports.web import WebPage
    filler = "\n".join(f"第 {i} 条，修了一个小问题。" for i in range(9000))
    page = WebPage(ONE, "更新日志", f"{filler}\n3.14.10 final\nRelease date: 2026-10-25\n{filler}")
    run = SimpleNamespace(sources=cite.Sources(), text="查", intent="")
    host = SimpleNamespace(_lock=threading.RLock())
    got = WebTools._page_text(host, run, page, "3.14.10 的发布日期", 3000)
    assert "Release date: 2026-10-25" in got and len(got) < 5000
    kept = run.sources.items[0].text
    assert "Release date: 2026-10-25" in kept and len(kept) < KEPT_MAX + 4000


def test_reading_the_same_page_again_brings_only_what_was_not_given():
    import threading
    from types import SimpleNamespace

    from cyber_worker.automation.agent.tools.web import WebTools
    from cyber_worker.engine.ports.web import WebPage
    rows = "\n".join(f"G{1000 + i} | 杭州东 | 上海虹桥 | {6 + i // 12:02d}:{i % 12 * 5:02d} | 二等座 73 元" for i in range(180))
    run = SimpleNamespace(sources=cite.Sources(), text="查", intent="")
    host = SimpleNamespace(_lock=threading.RLock())

    def trains(page, focus="杭州东到上海虹桥的高铁"):
        got = WebTools._page_text(host, run, page, focus, 3000)
        return {x.split(" | ")[0] for x in got.splitlines() if x.startswith("G1")}, got
    page = WebPage(ONE, "时刻表", rows)
    first, second = trains(page), trains(page)
    seen = first[0] | second[0]
    assert len(first[0]) > 20 and len(first[0] & second[0]) <= 2 and "都是上次没给过的" in second[1]
    for _ in range(3):
        last = trains(page)
        seen |= last[0]
    assert len(seen) == 180 and "上次都给过你了" in last[1]
    short = WebPage(TWO, "短", "只有一句话。")
    assert "上次都给过" not in trains(short)[1] and "上次都给过" in trains(short)[1]


def looked_up():
    s = cite.Sources()
    s.add("别的", "https://b.cn/1", "不相干的内容，2026 年 10 月")
    s.add("个税", "https://tax.cn/2", "全年一次性奖金除以 12 个月，按月度税率表确定税率 10% 和速算扣除数 210。"
          "综合所得年收入可以减除费用 60000 元。")
    return s


def test_an_answer_that_forgot_every_number_gets_them_from_the_sources():
    s = looked_up()
    answer = "**单独计税**划算：\n\n- 奖金除以 12 个月，税率 10%，速算扣除数 210。\n- 要交 5790 元。\n\n一年只能选一次。"
    got = page_sources.mark_searched(answer, s, "60000 * 0.10 - 210 = 5790")
    assert "速算扣除数 210[2]。" in got and "5790 元。" in got  # 算出来的不安到网页头上
    assert "划算：\n" in got and cite.strip(got) == answer and not cite.uncited(got, s)


def test_a_figure_found_nowhere_leaves_the_answer_to_the_model():
    s = looked_up()
    for answer in ("奖金除以 12 个月，税率 10%，速算扣除数 210。要交 9999 元。", "奖金除以 12 个月，税率 10%[1]，要交 210 元。"):
        assert page_sources.mark_searched(answer, s, "") == answer  # 编的数；已经标过的
    elsewhere = "10 月开始，隔壁超市的牛肉每斤便宜，周末排队的人特别多。"
    assert page_sources.mark_searched(elsewhere, s, "") == elsewhere  # 数碰巧对上、说的不是一件事


def test_rates_put_into_a_sum_still_need_a_source_but_its_result_does_not():
    own = page_sources.own_facts("年终奖 6 万，月薪 1 万 5", [
        "算好了：\nbonus：60000 * 0.10 - 210 = 5790\nall：120000 + 60000 = 180000",
        "读了「工资.txt」：全年 88 元"])
    assert all(x in own for x in ("6 万", "5790", "180000", "88")) and "210" not in own
    s = looked_up()
    answer = "| 年终奖税 | 60000×10%−210 = 5790 |\n\n并进去就是 18 万，单独算交 5790 元。"
    got = page_sources.mark_searched(answer, s, own)
    assert "5790[2] |" in got and "5790 元。" in got  # 18 万和 180000 是同一个数
