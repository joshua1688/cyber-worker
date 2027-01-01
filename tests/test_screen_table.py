"""画面上的表格整张记下来：对齐成格子、翻页接起来、交给 calc。"""
from types import SimpleNamespace

from cyber_worker.automation import documents
from cyber_worker.automation.agent.screen_cards import ScreenCards
from cyber_worker.automation.agent.screen_table import ScreenTable
from cyber_worker.automation.agent.tools import read
from cyber_worker.automation.feed.model import BOX, TEXT, Node, Snapshot
from cyber_worker.automation.io.mac import page_table

HEAD = ["卡号", "姓名", "积分"]


def rows(a: int, b: int) -> list[list[str]]:
    return [[f"HY{i}", f"会员{i}", str(i * 10)] for i in range(a, b)]


def test_cells_join_their_words_and_skip_repeats():
    nodes = [Node(0, -1, BOX, "AXRow", "", (0, 0, 200, 20)), Node(1, 0, BOX, "AXCell", "", (0, 0, 100, 20)),
             Node(2, 1, TEXT, "AXStaticText", "拿铁", (0, 0, 30, 20)), Node(3, 1, TEXT, "AXStaticText", "大杯", (40, 0, 30, 20)),
             Node(4, 3, TEXT, "AXStaticText", "大杯", (40, 0, 30, 20)), Node(5, 0, BOX, "AXCell", "", (100, 0, 100, 20))]
    assert page_table.cells_of(Snapshot(nodes, None, "")) == [(0, 0, 20, "拿铁 大杯"), (100, 0, 20, "")]


def test_merged_cell_fills_the_rows_it_covers():
    got = page_table.grid([[(0, 0, 40, "一栋"), (50, 0, 20, "101")], [(50, 20, 40, "102")],
                           [(0, 40, 60, "二栋"), (50, 40, 60, "201")]])
    assert got == [["一栋", "101"], ["一栋", "102"], ["二栋", "201"]]


def test_pages_join_and_more_rows_replace():
    t = ScreenTable()
    t.add([HEAD, *rows(0, 10)])
    t.add([HEAD, *rows(0, 20)])  # 加载更多
    assert len(t.rows) == 20
    t.add([HEAD, *rows(20, 40)])  # 下一页
    t.add([HEAD, *rows(0, 20)])  # 翻回来
    assert [r[0] for r in t.rows] == [f"HY{i}" for i in range(40)]
    assert "40 行（看过的 2 页接在一起）" in t.note()


def test_edited_sorted_and_filtered_do_not_double():
    t = ScreenTable()
    t.add([HEAD, *rows(0, 12)])
    changed = rows(0, 12)
    changed[3][2] = "999"
    t.add([HEAD, *changed[::-1]])
    assert len(t.rows) == 12 and ["HY3", "会员3", "999"] in t.rows
    assert not t.note()  # 短表：模型自己写更快
    t.add([HEAD, *rows(0, 3)])  # 搜过以后只剩几行
    assert len(t.rows) == 3 and not t.note()


def test_other_table_starts_over():
    t = ScreenTable()
    t.add([HEAD, *rows(0, 12)])
    t.add([["日期", "金额"], ["1/5", "30"], ["1/6", "40"]])
    assert t.head == ["日期", "金额"] and len(t.rows) == 2


def test_calc_counts_and_saves_the_table_on_screen(tmp_path):
    table = ScreenTable()
    table.add([HEAD, *rows(0, 30)])
    run = SimpleNamespace(id="t1", tables=[], screen_table=table, screen_cards=ScreenCards())
    saved = {}

    def save(_run, d):
        saved.update(d.args)
        documents.write(tmp_path / d.args["name"], "", d.args["rows"])
        return "存好了"

    def calc(**args):
        c = SimpleNamespace(args=args, run=run, driver=None, done=[], d=SimpleNamespace(think=""))
        read._do_calc(SimpleNamespace(_save_local=save), c)
        return c.done[-1]

    assert "积分 ≥ 200 的 10 行" in calc(file="画面", where=[{"col": "积分", "min": "200"}])
    assert "一共 30 行" in calc(file="画面", save=str(tmp_path / "会员.xlsx"))
    assert len(saved["rows"]) == 31 and saved["rows"][0] == HEAD
    run.screen_table = ScreenTable()
    assert "没认出表格" in calc(file="画面")


def test_a_small_table_with_empty_cells_is_written_by_column():
    t = ScreenTable()
    head = ["时间", "周二", "周三"]
    t.add([head, ["9:00", "忙", ""], ["10:00", "", "忙"], ["11:00", "", ""]], "点「张三」")
    assert "9:00：周二 忙，周三 空" in t.note() and "张三" not in t.note()
    t.add([head, ["9:00", "", "忙"], ["10:00", "忙", "忙"], ["11:00", "忙", ""]], "点「李四」")
    assert "点「李四」以后看到的〕\n9:00：周二 空，周三 忙" in t.note()
    t = ScreenTable()
    t.add([head, ["9:00", "忙", "忙"], ["10:00", "忙", "闲"]])
    assert not t.note()  # 没有空格子：模型自己看得出是哪一列


def test_a_small_table_switched_in_place_is_read_again(monkeypatch):
    shown = [["时间", "周二"], ["9 点", "忙"], ["10 点", ""], ["11 点", ""], ["14 点", ""], ["15 点", ""], ["16 点", "忙"]]
    monkeypatch.setattr(page_table.ax, "attr", lambda *_: list(range(len(shown))))
    monkeypatch.setattr(page_table.PageTables, "_words", staticmethod(lambda r: "|".join(shown[r])))
    monkeypatch.setattr(page_table.PageTables, "_whole", staticmethod(lambda rs: [list(shown[r]) for r in rs]))
    tables = page_table.PageTables()
    assert tables.read(["表"])[2] == ["10 点", ""]
    shown[2] = ["10 点", "忙"]  # 换了一个人：头、中间、尾三行碰巧一样
    assert tables.read(["表"])[2] == ["10 点", "忙"]
