"""一长列记录由程序排最快、最便宜，交差时照它核对。"""
import pytest

from cyber_worker.engine import ranking

ASK = "上海到南京，明天下午，二等座"
SPAN = (12 * 60, 18 * 60)


def _train(start, code, end, took, price, second="有票"):
    return f"{start} {code}静 {end} {price}｜上海虹桥 {took} 南京南｜二等{second} 一等3张 商务候补；复兴号"


TRAINS = [_train("11:00", "G2", "11:50", "50分", "¥100起"), _train("12:05", "G7012", "13:45", "1小时40分", "¥141起"),
          _train("13:12", "G468", "14:12", "1小时整", "¥145起"), _train("15:00", "G22", "15:59", "59分", "¥162起"),
          _train("15:32", "G1822", "16:48", "1小时16分", "¥141起"), _train("16:01", "D3142", "18:08", "2小时7分", "¥124起"),
          _train("16:53", "G460", "17:50", "57分", "¥110起", "候补"), _train("17:07", "G1940", "18:21", "1小时14分", "¥1不"),
          _train("13:16", "G7182", "14:45", "1小时29分", "¥14起"),
          _train("17:46", "G810", "19:12", "1小时26分", "¥136起")]


def _rows():
    return ranking.rows_of([*TRAINS, TRAINS[3]], ASK, SPAN)


def test_only_rows_that_meet_the_request_are_ranked():
    rows = _rows()
    names = " ".join(r.name for r in rows)
    assert "G2静" not in names and "G460" not in names and len(rows) == 8  # 不在下午的、二等没票的不算，读到两遍的只算一次
    said = ranking.digest(rows)
    assert "用时最短：15:00 G22" in said and "价格最低：16:01 D3142" in said
    assert "¥1；" not in said and not said.endswith("¥1")  # 价格被挡住半截的不算


@pytest.mark.parametrize(("answer", "wrong"), [
    ("1. **G468** 13:12→14:12｜1小时整｜¥145起\n   二等有票，最省时间", 1),
    ("1. G22，59分钟，最快\n2. D3142，2小时7分，¥124，最便宜", 0),
    ("- G1940，¥141起，最便宜", 1), ("三趟里最快的是 G468，1小时", 0), ("G468 是最快的之一，1小时", 0),
    ("最快的是 G468", 1), ("最快的是下午那趟", 0),
    ("| G468 | 1小时 | 最快 |", 1), ("G22最快只要59分钟，G1822最便宜141起", 1), ("G22最快只要59分钟，D3142最便宜", 0)])
def test_a_wrong_best_is_caught_and_a_right_one_is_left_alone(answer, wrong):
    assert len(ranking.wrong(answer, _rows())) == wrong


def test_short_lists_and_plain_text_are_not_ranked():
    assert ranking.digest(ranking.rows_of(TRAINS[:4], ASK)) == ""
    assert ranking.digest(ranking.rows_of([f"张三：今天第 {i} 次跑步，跑了 {i + 20} 分钟的步，很累" for i in range(3)])) == ""


def test_goods_with_plain_prices_are_ranked_too():
    goods = [f"保温杯 {i} 号｜¥{30 + i}｜已售 {i}00 件" for i in range(8)] + ["保温杯 特价款｜¥19.9｜无货"]
    rows = ranking.rows_of(goods, "帮我找个便宜的保温杯")
    assert "价格最低：保温杯 0 号" in ranking.digest(rows)


def test_a_list_sorted_by_what_was_asked_is_settled_once_the_top_ones_are_in():
    def row(i, took, start=800):
        return ranking.Row(f"G{100 + i}", start, took, None)
    rising = [row(i, 30 + i) for i in range(10)]
    assert "已经齐了" in ranking.settled(rising, rising, "最快的三趟")
    assert not ranking.settled(rising, rising, "最便宜的三趟")
    assert not ranking.settled(rising, rising[8:], "最快的三趟")  # 要的时段里还没凑够三个
    assert not ranking.settled(rising[::-1], rising, "最快的三趟") and not ranking.settled(rising[:6], rising[:6], "最快的三趟")
    twice = [*rising[:4], row(0, 90), *rising[4:]]  # 同一趟车从别的站上的那条很慢：不算乱
    assert ranking.settled(twice, twice, "最快的三趟")


def test_the_fastest_under_a_stated_condition_is_not_refuted():
    rows = [ranking.Row(f"G{i}", 800, 39 + i, None) for i in range(8)]
    assert not ranking.wrong("最快的是 G0，39 分钟。如果只从虹桥出发，最快也要 45 分钟", rows)
    assert ranking.wrong("最快的是 45 分钟", rows)
