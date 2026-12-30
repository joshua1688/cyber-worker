"""按时间读聊天和动态：只读在滚的那一栏、边界只认时间标签、从新的那头读起。几种排法都一样，不认是哪个程序。"""

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from live_fakes import D, FakeDriver, agent_runner, wait_end
from PIL import Image, ImageDraw, ImageFont

from cyber_worker.automation.agent.timebound import dated, dated_lines, day_range, is_label, label_order, label_time
from cyber_worker.automation.agent.tools.read_pane import PACE_FROM, Pace
from cyber_worker.automation.vision.ocr import Ocr
from cyber_worker.automation.vision.panes import separators

FONTS = ("/System/Library/Fonts/STHeiti Medium.ttc", "/System/Library/Fonts/PingFang.ttc", "C:/Windows/Fonts/msyh.ttc")
FONT = next((f for f in FONTS if Path(f).exists()), None)
K = 2  # 画面 1 点 = 2 像素
VIEW, HEAD, FOOT = 420, 50, 130  # 聊天那一栏：看得见的高、顶上的标题、底下的输入框（点）
DARK = {"panel": (31, 31, 31), "bubble": (52, 52, 52), "ink": (230, 230, 230), "dim": (150, 150, 150), "side": (45, 45, 45)}
LIGHT = {"panel": (237, 237, 237), "bubble": (255, 255, 255), "ink": (20, 20, 20), "dim": (130, 130, 130),
         "side": (215, 215, 215)}


def day(back: int) -> str:
    when = datetime.now() - timedelta(days=back)
    return "昨天" if back == 1 else f"{when.month}/{when.day}"


TALK = [(None, f"{day(3)} 20:11"), ("小王", "大前天说的第一句"), ("阿紫", "大前天说的第二句"),
        (None, f"{day(2)} 09:30"), ("小王", "前天早上出发爬山"), ("阿紫", "前天记得带雨衣"), ("小王", "前天路上堵车了"),
        (None, "昨天 12:23"), ("阿紫", "昨天中午吃火锅"), ("小王", "昨天下午开会到五点"),
        (None, "昨天 21:05"), ("阿紫", "昨天晚上看电影"),
        (None, "08:15"), ("小王", "昨天也是这样"), ("阿紫", "今天准时上班"), ("小王", "今天中午吃面条"), ("阿紫", "今天早点下班")]


def font(size):
    return ImageFont.truetype(FONT, size * K)


def paint(width: int, look: dict, names: bool) -> Image.Image:
    """整段聊天画成一长条。"""
    img = Image.new("RGB", (width * K, 2000 * K), look["panel"])
    d, y = ImageDraw.Draw(img), 10
    for i, (who, text) in enumerate(TALK):
        if who is None:
            d.text((width * K / 2, (y + 12) * K), text, font=font(12), fill=look["dim"], anchor="mm")
            y += 34
            continue
        face = (120, 160, 220) if who == "小王" else (220, 150, 120)
        d.rounded_rectangle([14 * K, y * K, 50 * K, (y + 36) * K], 6 * K, fill=face)
        d.ellipse([24 * K, (y + 8 + i % 3) * K, 40 * K, (y + 24 + i % 3) * K], fill=(250, 250, 250))
        top = y
        if names:
            d.text((60 * K, (y - 2) * K), who, font=font(12), fill=look["dim"])
            top += 18
        d.rounded_rectangle([60 * K, top * K, (80 + 15 * len(text)) * K, (top + 36) * K], 6 * K, fill=look["bubble"])
        d.text((70 * K, (top + 9) * K), text, font=font(15), fill=look["ink"])
        y = top + 60
    return img.crop((0, 0, width * K, y * K))


def column(width: int, look: dict, rows: list[tuple[str, str]]) -> Image.Image:
    """旁边不动的一栏（会话列表、成员名单）：每行一个头像、名字、日期。"""
    img = Image.new("RGB", (width * K, VIEW * K), look["side"])
    d = ImageDraw.Draw(img)
    for i, (name, when) in enumerate(rows):
        y = 12 + 58 * i
        d.ellipse([10 * K, y * K, 46 * K, (y + 36) * K], fill=(90, 190, 140))
        d.text((54 * K, y * K), name, font=font(13), fill=look["ink"])
        d.text((54 * K, (y + 20) * K), "别的群说的话", font=font(11), fill=look["dim"])
        d.text(((width - 8) * K, y * K), when, font=font(10), fill=look["dim"], anchor="ra")
    return img


def window(look: dict, names: bool, members: bool, talk: Image.Image):
    """（画一屏的函数, 聊天那一栏的左右边界, 总共能滚多少点）。"""
    chats = column(200, look, [("家庭群", "昨天"), ("徒步群", "10/25"), ("同学群", "2023/09/05"), ("房东", "10/20")])
    parts = [chats, talk] + ([column(160, look, [("张三", ""), ("李四", "")])] if members else [])
    total = sum(p.width for p in parts)
    tall = VIEW - HEAD - FOOT

    def screen(y: float) -> np.ndarray:
        img, x = Image.new("RGB", (total, VIEW * K), look["panel"]), 0
        for p in parts:
            if p is talk:
                top = round(y * K)
                img.paste(p.crop((0, top, p.width, top + tall * K)), (x, HEAD * K))
                ImageDraw.Draw(img).text((x + 16 * K, 16 * K), "周末徒步群", font=font(16), fill=look["ink"])
            else:
                img.paste(p, (x, 0))
            x += p.width
        return np.array(img)[:, :, ::-1].copy()

    return screen, (200 * K / total, (200 * K + talk.width) / total), talk.height / K - tall


LAYOUTS = {"三栏深色有名字": (DARK, True, True), "两栏浅色没名字": (LIGHT, False, False), "两栏深色有名字": (DARK, True, False)}


@pytest.fixture(scope="module")
def ocr():
    if FONT is None:
        pytest.skip("没有中文字体")
    return Ocr()


def read(ocr, layout: str, start: float | None = None, **args) -> tuple[list[str], str, list]:
    from cyber_worker.automation.vision.read import read_region
    look, names, members = LAYOUTS[layout]
    screen, pane, deep = window(look, names, members, paint(480, look, names))
    at, moves = {"y": deep if start is None else start}, []  # 打开聊天：停在最下面
    driver = FakeDriver(page=(("e1", "认出来的字" * 10),))
    driver.from_picture = lambda: True
    driver.view_height = lambda ref=None: float(VIEW)
    driver.capture = lambda: screen(at["y"])

    def scroll_by(way, points, ref=None):
        moves.append(way)
        at["y"] = min(deep, max(0.0, at["y"] + (points if way == "down" else -points)))

    def placed(image):
        h, w = image.shape[:2]
        blocks = read_region(image, 1.0, (0, 0, w, h), ocr.read, read_line=ocr.read_line, stamp=is_label)
        return [(f"{b.who}：{b.text}" if b.who else b.text, b.y, b.h, b.pics,
                 {"who": b.who, "text": b.text, "time": b.when, "label": b.kind == "time"}) for b in blocks]

    driver.scroll_by, driver.scroll_pane = scroll_by, lambda ref=None: pane
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="聊天", inputs={}), D("read_all", **args),
                                   D("finish", result="好")], driver)
    r._read_text, r.read_placed = (lambda image: ""), placed
    r.start("看看群里聊了什么")
    end = wait_end(r, 15)  # 一屏一屏真认字，慢
    assert end["status"] == "done", end
    feed = r._w.run.feed
    return [f["text"] for f in feed], next(x for x in asked[-1]["done"] if "按范围读" in x), moves


def said(*days: str) -> list[str]:
    """TALK 里某几天的话。"""
    out, now = [], ""
    for who, text in TALK:
        if who is None:
            now = text.split()[0] if " " in text else "今天"
        elif now in days:
            out.append(text)
    return out


@pytest.mark.parametrize("layout", LAYOUTS)
def test_yesterdays_chat_is_read_whole_and_only_from_the_chat_pane(ocr, layout):
    got, told, _ = read(ocr, layout, since="昨天", to="今天", direction="up")
    assert got == said("昨天") and "读全了" in told, (got, told)


@pytest.mark.parametrize("args", [{"since": "今天"}, {"since": "今天", "direction": "up"}])
def test_todays_chat_is_read_upward_whichever_way_was_asked(ocr, args):
    got, told, moves = read(ocr, "三栏深色有名字", **args)
    assert got == said("今天") and "读全了" in told, (got, told)
    assert moves[0] == "down" and "up" in moves[1:] and "down" not in moves[1:]


def test_a_chat_left_scrolled_up_is_still_read_from_its_newest_message(ocr):
    """聊天停在上次翻到的地方：先回到最下面再往上读，下面没露出来的不能漏。"""
    got, told, moves = read(ocr, "两栏浅色没名字", start=150.0, since="昨天", direction="up")
    assert got == said("昨天", "今天") and "读全了" in told and moves[0] == "down", (got, told)


def test_the_day_before_yesterday_leaves_out_what_came_after(ocr):
    got, told, _ = read(ocr, "两栏浅色没名字", **{"from": "前天", "to": "昨天", "direction": "up"})
    assert got == said(day(2)) and "读全了" in told, (got, told)


def test_a_span_older_than_the_history_says_the_start_was_not_seen(ocr):
    got, told, _ = read(ocr, "两栏深色有名字", since="7天", direction="up")
    assert got == [t for who, t in TALK if who] and "没读全" in told


def test_the_panes_are_found_by_their_borders():
    if FONT is None:
        pytest.skip("没有中文字体")
    screen, pane, _ = window(DARK, True, True, paint(480, DARK, True))
    shot = screen(0)
    cuts = separators(shot, K)
    assert [round(c / shot.shape[1], 2) for c in cuts] == [round(p, 2) for p in pane]


def test_only_a_line_that_is_nothing_but_a_time_is_a_label():
    for t in ("昨天 23:10", "昨天23:10", "16:36", "星期二 09:30", "12/15 18:02", "2026年12月10日 12:11", "下午 3:05"):
        assert is_label(t), t
    for t in ("昨天也是", "小王：昨天", "12/10 我买了", "3 个", "谁昨天 23:10 还在"):
        assert not is_label(t), t


def test_day_marks_only_count_labels_in_a_chat():
    now = datetime(2026, 12, 17, 17, 0)
    older, newer = day_range("昨天", "今天", now)
    older.labels = newer.labels = True
    assert older.search("12/15 18:02") and not older.search("昨天 10:00") and not older.search("小王：前天")
    assert newer.search("16:36") and not newer.search("昨天 10:00") and not newer.search("小王：今天")
    assert day_range("张三说 12月1日 去爬山的那条消息啊", "", now) == (None, None)  # 提到日子的内容不是日子


def test_after_jumping_to_that_day_it_reads_on_from_there(ocr):
    """从软件自己的日期入口跳到前天以后：往下翻到「昨天」那头就够了，不回到最新的。"""
    got, told, moves = read(ocr, "两栏深色有名字", start=150.0, since="前天", to="昨天", direction="up")
    assert got == said(day(2)) and "读全了" in told, (got, told)
    assert moves.count("down") <= 2


def test_a_chat_too_busy_to_reach_by_scrolling_stops_early():
    now = datetime(2026, 12, 17, 17, 0)
    pace = Pace(datetime(2026, 12, 10), now, 150)
    assert pace.left("16:50", 1) is None
    assert pace.left("16:20", PACE_FROM - 1) is None  # 才滚了几屏：还说不准
    assert pace.left("16:10", PACE_FROM) > 1000
    near = Pace(datetime(2026, 12, 16), now, 150)
    assert near.left("16:50", 1) is None and near.left("08:00", PACE_FROM) is None  # 半天都翻过了：翻得到


def test_a_time_label_says_the_day_and_the_clock():
    now = datetime(2026, 12, 17, 17, 0)
    assert label_time("昨天 23:10", now) == datetime(2026, 12, 16, 23, 10)
    assert label_time("下午 3:05", now) == datetime(2026, 12, 17, 15, 5) and label_time("小王：昨天", now) is None


def test_a_very_tall_chat_is_read_in_parts_without_losing_or_doubling(ocr):
    from cyber_worker.automation.vision.read import read_region
    from cyber_worker.automation.vision.tall import CHUNK, read_tall

    one = np.array(paint(480, DARK, True))[:, :, ::-1]
    tall = np.vstack([one] * 5)
    assert tall.shape[0] > CHUNK + 1500
    got = read_tall(tall, lambda p: read_region(p, 1.0, (0, 0, p.shape[1], p.shape[0]), ocr.read, read_line=ocr.read_line,
                                                stamp=is_label))
    assert [b.text for b in got if b.who] == [t for who, t in TALK if who] * 5


def test_a_label_carries_its_date_and_weekday():
    now = datetime(2026, 12, 17, 21, 0)  # 星期四
    assert dated("星期六 20:56", now) == "星期六 20:56（12月12日）"
    assert dated("昨天 12:23", now) == "昨天 12:23（12月16日 星期三）"
    assert dated("2026/12/11 15:12", now) == "2026/12/11 15:12（星期五）"
    assert dated("16:36", now) == "16:36"
    assert dated("23:59", now) == "23:59（没看清是哪天）"  # 比现在还晚，不可能是今天
    assert dated("小王：星期六见", now) == "小王：星期六见"


def test_a_label_with_no_message_under_it_is_left_out():
    """撤回提示不算消息：它上面的时间不能落到下一条头上。"""
    now = datetime(2026, 12, 17, 21, 0)
    lines = ["2026/12/11 01:35", "2026/12/11 15:12", "我：[图片]", "昨天 12:23", "我：到了", "16:36"]
    assert dated_lines(lines, now) == ["2026/12/11 15:12（星期五）", "我：[图片]", "昨天 12:23（12月16日 星期三）", "我：到了"]
    assert dated_lines([], now) == []


def test_a_day_without_any_message_is_said_to_be_empty(ocr):
    a, b = (datetime.now() - timedelta(days=n) for n in (5, 4))
    got, told, _ = read(ocr, "两栏深色有名字", **{"from": f"{a.month}/{a.day}", "to": f"{b.month}/{b.day}"})
    assert got == [] and "什么都没有" in told


def test_the_order_of_labels_goes_by_the_whole_date_not_the_clock():
    now = datetime(2026, 12, 17, 21, 0)  # 星期四
    assert label_order(["星期六 20:56", "昨天 12:23"], now) == 1
    assert label_order(["12/11 15:12", "星期六 20:56", "昨天 12:23", "08:15"], now) == 1
    assert label_order(["08:15", "昨天 12:23", "星期六 20:56"], now) == -1
    assert label_order(["昨天 12:23"], now) == 0


@pytest.mark.parametrize("start", [0.0, 0.5])
def test_todays_chat_is_read_whole_from_wherever_it_was_left(ocr, start):
    """上次翻到中间、最上面就停在那了：照样从最新的读起，不漏。"""
    everything = [t for who, t in TALK if who]
    got, told, _ = read(ocr, "两栏深色有名字", start=start, since="昨天")
    assert got == everything[everything.index("昨天中午吃火锅"):] and "读全了" in told, (got, told)
