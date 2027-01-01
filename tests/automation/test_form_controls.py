"""网页表单上的控件：勾选框和旁边的字是一条，点开下拉再打字算选那一项。"""
from cyber_worker.automation.agent import paging
from cyber_worker.automation.agent.step_merge import tidy
from cyber_worker.automation.io.mac import toggle_labels

TOGGLES = {"AXCheckBox", "AXRadioButton"}


def pair(*rows):
    """rows：(角色, 字, 框)。"""
    return toggle_labels.pair([(i, r[0]) for i, r in enumerate(rows)], TOGGLES, lambda i: rows[i][1], lambda i: rows[i][2])


def click(ref):
    return {"tool": "click", "args": {"target": ref}}


def test_the_words_next_to_a_toggle_are_not_listed_twice():
    skip, names = pair(("AXRadioButton", "男", (0, 0, 14, 14)), ("AXStaticText", "男", (18, 0, 16, 16)),
                       ("AXRadioButton", "女", (50, 0, 14, 14)), ("AXStaticText", "女", (68, 0, 16, 16)),
                       ("AXStaticText", "出生日期", (0, 40, 60, 16)))
    assert skip == {1, 3} and not names


def test_a_toggle_without_a_name_takes_the_words_beside_it():
    skip, names = pair(("AXCheckBox", "", (0, 0, 14, 14)), ("AXStaticText", "牛奶 24 盒", (20, 0, 90, 16)),
                       ("AXCheckBox", "", (0, 80, 14, 14)), ("AXStaticText", "隔得很远的一段", (0, 200, 90, 16)))
    assert names == {0: "牛奶 24 盒", 2: toggle_labels.UNNAMED} and skip == {1}


def test_typing_into_an_open_dropdown_means_picking_that_option():
    seen = {"e1": "下拉框（年）：-", "e2": "输入框（姓名）："}
    typed = {"tool": "type", "args": {"text": "1994"}}
    assert tidy([click("e1"), typed, click("e2"), typed], seen) == [
        {"tool": "select_option", "args": {"target": "e1", "option": "1994"}}, click("e2"), typed]
    assert tidy([], seen) == [] and tidy([typed], seen) == [typed]


def test_toggles_in_a_rating_table_are_named_by_row_and_column():
    rows = [("AXStaticText", t, (100 + 60 * i, 0, 30, 16)) for i, t in enumerate(("很差", "一般", "满意"))]
    for y, name in ((40, "挂号"), (80, "取药")):
        rows += [("AXStaticText", name, (0, y, 40, 16)), *(("AXRadioButton", "", (108 + 60 * i, y, 14, 14)) for i in range(3))]
    skip, names = pair(*rows)
    assert [names[i] for i in (4, 5, 6, 8, 9, 10)] == [
        "挂号 · 很差", "挂号 · 一般", "挂号 · 满意", "取药 · 很差", "取药 · 一般", "取药 · 满意"] and not skip


def test_a_plain_row_of_toggles_is_not_a_table():
    skip, names = pair(("AXStaticText", "请选择", (18, -30, 60, 16)), ("AXStaticText", "性别", (-60, 0, 30, 16)),
                       ("AXRadioButton", "", (0, 0, 14, 14)), ("AXStaticText", "男", (18, 0, 16, 16)),
                       ("AXRadioButton", "", (50, 0, 14, 14)), ("AXStaticText", "女", (68, 0, 16, 16)))
    assert names == {2: "男", 4: "女"} and skip == {3, 5}


def test_rating_stars_say_which_one_they_are():
    rows = [("AXStaticText", "★", (30 * i, 0, 26, 26)) for i in range(5)] + [("AXStaticText", "★", (0, 90, 26, 26))]
    named = toggle_labels.numbered(list(enumerate_roles(rows)), lambda i: rows[i][1], lambda i: rows[i][2])
    assert named[3] == "（第 4 个，共 5 个）" and set(named) == set(range(5))


def test_inputs_without_a_name_take_the_words_beside_or_above():
    rows = [("AXStaticText", "订单号 ", (0, 0, 50, 16)), ("AXTextField", "", (54, 0, 150, 20)),
            ("AXStaticText", "税号 *", (300, 0, 40, 16)), ("AXTextField", "", (300, 22, 150, 20)),
            ("AXButton", "搜", (500, 0, 30, 20)), ("AXTextField", "", (540, 0, 150, 20))]
    found = [(i, r[0]) for i, r in enumerate(rows)]
    assert toggle_labels.captions(found, {"AXTextField"}, lambda i: rows[i][1], lambda i: rows[i][2]) == {1: "订单号", 3: "税号"}


class Page:
    def __init__(self, *stops):
        self.stops, self.at, self.scroll_moved = stops, 0, True

    def scroll_fraction(self, direction, ref):
        return self.stops[self.at]

    def scroll(self, direction, amount, ref):
        self.at += 1


def test_a_sliver_left_at_the_end_is_scrolled_too():
    page = Page(0.76, 0.99, 1.0)
    paging.turn(page, "down", 5, None)
    assert page.at == 2
    page = Page(0.95, 0.97, 0.99)  # 很长的一页：剩下的还有一屏多，照样要看
    paging.turn(page, "down", 5, None)
    assert page.at == 1


def enumerate_roles(rows):
    return ((i, r[0]) for i, r in enumerate(rows))
