"""一条里的编号、名字和旁边的数是不是原文同一条的（engine/row_facts），和「最快的几趟」的核对。"""

from types import SimpleNamespace

from cyber_worker.automation.agent.context import TaskState
from cyber_worker.automation.agent.guards.finish import add_mixed_note, before_finish
from cyber_worker.engine import ranking, row_facts
from cyber_worker.engine.cite import Sources

TRAINS = [  # 12306 给读屏念的写法，车次和票价分两段
    "复兴号G 7 5 9 9次列车11点21分从金山北出发,12点整到达杭州东,历时39分,,静音车厢，", "61元起 G 7 5 9 9次列车二等席位有票",
    "T 1 3 6 9次列车13点5分从金山北出发,13点44分到达杭州东,历时39分,,静音车厢，", "55元起 T 1 3 6 9次列车二等席位有票",
    "复兴号G 7 5 9 5次列车13点9分从上海松江出发,13点52分到达杭州东,历时43分,,静音车厢，",
    "70元起 G 7 5 9 5次列车二等席位有票",
    "复兴号T 7 3 4 7次列车14点39分从上海松江出发,15点22分到达杭州东,历时43分,,静音车厢，", "63元起 T 7 3 4 7次列车二等席位有票",
    "T 2 1 4 1次列车14点整从金山北出发,14点53分到达杭州东,历时53分,,静音车厢，", "61元起 T 2 1 4 1次列车二等席位有票",
    "K 3 8 1次列车15点21分从金山北出发,16点8分到达杭州东,历时47分,,静音车厢，", "49元起 K 3 8 1次列车二等席位有票",
    "T 1 3 6 9次列车12点44分从上海虹桥出发,13点44分到达杭州东,历时1小时整,,静音车厢，", "78元起 T 1 3 6 9次列车二等席位有票"]
FILMS = ["欢迎来龙餐馆 淘票票评分 9.9 33.8万人评 主演：沈腾", "八仙！ 淘票票评分 9.6 24.2万人评",
         "奥德赛 淘票票评分 9.5 8.0万人评"]
RIGHT = ("最快的三趟：\n1. **T1369** 13:05 金山北 → 13:44 杭州东，39分钟，55元\n"
         "2. **G7595** 13:09 上海松江 → 13:52 杭州东，43分钟，70元\n3. **T7347** 14:39 → 15:22，43分钟，63元")


def test_a_train_number_put_on_another_trains_times_is_found():
    got = row_facts.mixed(RIGHT.replace("**T1369**", "**G7599**"), TRAINS)
    assert [m.row for m in got] == ["G7599"] and got[0].owner == "T1369"
    assert {"13:05", "13:44", "55元"} <= set(got[0].values) and "金山北" in got[0].quote


def test_right_rows_tables_and_comparisons_are_left_alone():
    assert not row_facts.mixed(RIGHT, TRAINS)
    assert not row_facts.mixed("| 车次 | 出发 |\n|---|---|\n| T1369 | 13:05 |\n| G7595 | 13:09 |", TRAINS)
    assert not row_facts.mixed("- G7595 比 T1369 贵，要 70元，T1369 只要 55元", TRAINS)
    assert not row_facts.mixed("- **T1369** 建议 12:30 到站，打车约 88元", TRAINS)  # 原文里没有的数不归这里管


def test_scores_swapped_between_two_names_are_found():
    assert not row_facts.mixed("1. **欢迎来龙餐馆** 9.9分（33.8万人评）\n2. **八仙！** 9.6分", FILMS)
    got = row_facts.mixed("1. **欢迎来龙餐馆** 9.6分\n2. **八仙！** 9.9分（24.2万人评）", FILMS)
    assert [(m.row, m.values, m.owner) for m in got] == [
        ("欢迎来龙餐馆", ("9.6",), "八仙！"), ("八仙！", ("9.9",), "欢迎来龙餐馆")]


def test_a_bare_number_proves_nothing_but_an_unclear_line_does():
    wrong = "- G7595 13:05 发车"
    assert row_facts.mixed(wrong, [*TRAINS, "13:05"])  # 同一条里的时间又单独读到一遍
    assert not row_facts.mixed(wrong, [*TRAINS, "13:05 起部分列车调整停靠站，以车站公告为准"])


def test_a_film_not_in_the_answer_can_be_the_owner_and_a_chat_is_not_a_list():
    got = row_facts.mixed("1. **奥德赛** 9.5分（6.2万人评）", [*FILMS, "神探之痕迹 淘票票评分 9.5 6.2万人评", "6.2万人评"])
    assert got[0].values == ("6.2万",) and got[0].owner == "" and "神探之痕迹" in got[0].told()
    chat = ["陈老师 早上 7:40 集合，研学回执明天交", "周老师 今天 00:05 英语听写单词"]
    assert not row_facts.mixed("- **研学回执** 00:05 发的\n- **英语听写** 明天", chat)


def rows(span=(720, 1080)):
    return ranking.rows_of(row_facts.joined(TRAINS), "下午二等座最快的三趟", span)


def test_the_fastest_three_must_be_the_fastest_three():
    assert not ranking.wrong(RIGHT, rows(), "下午二等座最快的三趟")
    slow = RIGHT.replace("**T7347** 14:39 → 15:22，43分钟", "**T2141** 14:00 → 14:53，53分钟")
    told = ranking.wrong(slow, rows(), "下午二等座最快的三趟")
    assert len(told) == 1 and "T7347" in told[0] and "53 分" in told[0]
    assert not ranking.wrong(slow, rows(), "下午二等座的车有哪些")


def test_a_mixed_row_is_sent_back_and_a_corrected_answer_goes_through():
    """一屏屏划着看的（没有整段读的 feed）也核对。"""
    run = SimpleNamespace(text="下午二等座最快的三趟", steps=[], task=True, cards=[], found=None, sources=Sources(),
                          talk=[], asks=[])
    st = TaskState(held={}, stop=None, done=["读到"], driver=SimpleNamespace(borrowed=lambda: []))
    st.viewed.update(dict.fromkeys(TRAINS))
    rt = SimpleNamespace(keep_display=False, _history=[], _video_facts=lambda: [])
    c = SimpleNamespace(run=run, task=st, seen=[], args={})
    wrong = RIGHT.replace("**T1369**", "**G7599**")
    told = before_finish(rt, c, wrong, wrong)
    assert told and "抄串行了" in told and "T1369" in told
    assert before_finish(rt, c, RIGHT, RIGHT) is None  # 原文念「13点9分」，写成 13:09 也认
    assert "再核对一眼" in add_mixed_note(run, c, wrong) and add_mixed_note(run, c, RIGHT) == RIGHT


def test_a_sentence_that_names_a_row_only_halfway_is_not_that_rows():
    said = f"{RIGHT}\n\n第一趟 39分钟、55元起，G7595是43分钟、70元起。"
    assert not row_facts.mixed(said, TRAINS)
    assert row_facts.mixed("**G7595** — 13:05 发车", TRAINS)


def test_a_price_is_not_joined_when_a_train_has_two_boarding_stations():
    got = row_facts.listed(TRAINS)
    assert all(row_facts._CLOCK.search(t) for t in got)
    assert any("G7595" in t and "70元" in t for t in got)
    assert not any("T1369" in t and "元起" in t for t in got)


def test_a_price_belongs_to_the_card_it_is_level_with():
    """同一趟车两张卡片，读出来的先后不固定：按高度接，不按先后接。"""
    a, b = "T7303次列车16点41分从甲出发,17点20分到达乙", "T7303次列车16点20分从丙出发,17点20分到达乙"
    low, high = "52元起 T7303次列车有票", "63元起 T7303次列车有票"
    assert row_facts.prices_near([(low, 105), (a, 100), (high, 402), (b, 400)]) == {a: low, b: high}
    assert row_facts.prices_near([(high, 60), (a, 200), (b, 500)]) == {}  # 上面那张只露出票价：不接给下面的
    assert row_facts.prices_near([(a, 100), (low, 105)]) == {}  # 只有一张，不知道卡片多高
