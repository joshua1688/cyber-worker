"""抓到的清单存成表格：卡片里的几段字各成一列。"""
import csv
from types import SimpleNamespace

from cyber_worker.automation.agent import list_table
from cyber_worker.automation.agent.tools import web as web_tools
from cyber_worker.automation.live import LiveRunner, Run
from cyber_worker.engine.ports.web import ListItem, WebList


def quote(n: int) -> ListItem:
    return ListItem(f"https://ex.com/{n}", f"第 {n} 句", f"第 {n} 句 作者 {n}",
                    (("text", f"第 {n} 句，完整的一整句"), ("author", f"作者 {n}"), ("a", "加入购物车"),
                     ("tag", "人生"), ("tag", f"标签 {n}"), *((("rare", "只有一条"),) if n == 1 else ())))


def test_each_kind_of_text_gets_its_own_column(tmp_path):
    path = tmp_path / "x.csv"
    head = list_table.write(path, [(1, quote(n)) for n in range(1, 9)], lambda u: u)
    assert head == ["序号", "标题", "链接", "正文", "作者", "标签", "第几页"]  # 每条都一样的、难得一见的不成列
    rows = list(csv.reader(path.open(encoding="utf-8-sig")))
    assert rows[1] == ["1", "第 1 句", "https://ex.com/1", "第 1 句，完整的一整句", "作者 1", "人生、标签 1", "1"]


def test_without_parts_the_whole_text_is_one_column(tmp_path):
    items = [(1, ListItem(f"https://ex.com/{n}", f"片 {n}", f"片 {n} 3 天前")) for n in range(3)]
    assert list_table.write(tmp_path / "x.csv", items, lambda u: u)[3] == list_table.WHOLE


def test_a_few_pages_are_saved_at_once_when_a_file_is_wanted(tmp_path):
    class Web:
        def list_page(self, url):
            n = int(url.rsplit("/", 1)[1])
            return WebList(url, "名言", (tuple(quote(n * 10 + i) for i in range(4)),), page=n,
                           next=f"https://ex.com/page/{n + 1}" if n < 2 else "")

    r = LiveRunner(None)
    r.web, r.inbox = Web(), SimpleNamespace(downloads=tmp_path)
    run = Run("r1", "做成表格存到下载")
    said = r._web_tool(run, "web_list", {"url": "https://ex.com/page/1", "pages": 10, "save": True}, "")
    assert "抓到 8 条" in said and "作者" in said and "没有下一页了" in said and "不用再读一遍" in said
    table = next(tmp_path.glob("*.csv"))
    assert len(table.read_text(encoding="utf-8-sig").splitlines()) == 9
    assert run.files["items"][0]["path"] == str(table)


def test_a_badge_on_a_few_items_stays_and_same_names_are_told_apart():
    items = [ListItem(f"u{n}", f"片 {n}", "", (("badge", "新品"),) if n < 4 else (("price_now", f"{n}"),)) for n in range(10)]
    assert list_table.part_columns(items) == ["badge", "price_now"]
    assert list_table.titled(["price_now", "price-old", "x"]) == ["价格", "价格 2", "x"]


def test_a_shortened_copy_of_the_title_is_not_a_column():
    items = [ListItem(f"u{n}", f"很长很长的书名 {n}", "", (("a", "很长很长 ..."), ("price", f"{n} 元"))) for n in range(5)]
    assert list_table.part_columns(items) == ["price"]


def test_pages_left_over_are_never_called_everything(tmp_path):
    class Web:
        def list_page(self, url):
            n = int(url.rsplit("/", 1)[1])
            return WebList(url, "书", (tuple(quote(n * 10 + i) for i in range(4)),), page=n, last=50,
                           next=f"https://ex.com/page/{n + 1}")

    r = LiveRunner(None)
    r.web, r.inbox = Web(), SimpleNamespace(downloads=tmp_path)
    said = r._web_tool(Run("r1", "都存下来"), "web_list", {"url": "https://ex.com/page/1", "pages": 2, "save": True}, "")
    assert "没抓全：只抓了 2 页，一共 50 页" in said and "就已经做完了" not in said
    assert list_table.claims_all("全部 8 条都存好了", [said])
    assert not list_table.claims_all("只抓了前 2 页，8 条都存好了", [said])
    assert not list_table.claims_all("全部 8 条都存好了", [said.replace(list_table.PART, "")])


def test_the_total_on_the_page_is_a_reminder_not_a_verdict():
    """抓完的通知里提到「比抓到的多……」只是让模型核对，不是说没抓全；真停在半路的才算。"""
    whole = "「书」抓了 50 页，一共 1000 条，表格的列是 标题（没有下一页了）。页面上写着：「1000 results」。"
    cut = f"「书」抓了 10 页，一共 200 条，表格的列是 标题（{list_table.PART}：翻到第 11 页时停了，打不开）。"
    assert not list_table.claims_all("全部 50 页抓完了，一共 1000 条", [whole + web_tools.COUNTS_NOTE])
    assert list_table.claims_all("全部抓完了，一共 200 条", [cut + web_tools.COUNTS_NOTE])
