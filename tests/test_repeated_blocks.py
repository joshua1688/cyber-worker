"""网页上重复的块拼成一行一条；问了时段的，落在里面的行一行不落地给。"""
from cyber_worker.engine import passages
from cyber_worker.infra.web.lookup import page_text


def card(start, train, end, price):
    return (f'<div class="item card"><div class="t">{start}</div><div>东站</div><div>{train}</div>'
            f'<div class="t">{end}<!-- --> </div><button>预订</button></div><style>x</style>'
            f'<div class="open"><ul><li>二等座<div>{price}</div></li><li>一等座<div>{price + 50}</div></li></ul></div>')


def timetable(rows):
    return "<html><title>时刻表</title><body><p>页头</p><div>" + "".join(card(*r) for r in rows) + "</div></body></html>"


ROWS = [("01:55", "V528", "03:46", 24), ("06:56", "G4142", "08:13", 78), ("07:27", "G1410", "08:42", 87),
        ("08:01", "G7", "08:59", 90), ("12:10", "G9", "13:20", 91)]


def test_each_repeated_block_is_one_line_with_the_block_that_follows_it():
    lines = page_text(timetable(ROWS))[1].split("\n")
    assert lines == ["页头", *(f"{a} | 东站 | {t} | {b} | 二等座 | {p} | 一等座 | {p + 50}" for a, t, b, p in ROWS)]


def test_headlines_and_paragraphs_stay_as_they_are():
    news = "".join(f"<ul class='n'><li>第一条新闻标题{i}</li><li>另一件事的标题</li><li>还有一件</li></ul>" for i in range(5))
    assert "|" not in page_text(f"<body>{news}</body>")[1]
    prose = "".join(f"<div class='p'><p>{'这一段写得很长，' * 8}</p><p>价格</p><p>{i}00</p></div>" for i in range(1, 6))
    assert "|" not in page_text(f"<body>{prose}</body>")[1]
    assert "|" not in page_text(timetable(ROWS[:3]))[1]  # 只有三条，看得清，不拼


def test_items_without_closing_tags_do_not_run_into_each_other():
    items = "".join(f"<li class=a><b>{i}</b><p>片名{i}<p>{i * 10}万" for i in range(1, 6))
    assert page_text(f"<ol>{items}</ol><p>尾巴")[1].split("\n") == [*(f"{i} | 片名{i} | {i * 10}万" for i in range(1, 6)), "尾巴"]


def test_every_row_inside_the_asked_time_is_handed_over():
    many = [(f"{h:02}:{m:02}", f"K{h}{m}", f"{h + 1:02}:{m:02}", 50) for h in range(9, 22) for m in range(0, 60, 5)]
    text = page_text(timetable([*ROWS[:4], *many]))[1]
    got, n = passages.pick(text, "早上 9 点前到的高铁和二等座票价", 900)
    assert n and all(x in got for x in ("G4142", "G1410", "G7")) and "K125" not in got and "V528" not in got


def test_a_row_of_values_is_not_repeated_as_a_table_head():
    rows = "\n".join(f"{i:02}:10 | 甲站 | {i * 3}" for i in range(40))
    assert "\n".join(passages.chunks(rows, 100)) == rows
    named = "\n".join(["车次 | 站 | 2027", *(f"G{i} | 甲站 | {i * 3}" for i in range(40))])
    assert all(c.startswith("车次") for c in passages.chunks(named, 100))
