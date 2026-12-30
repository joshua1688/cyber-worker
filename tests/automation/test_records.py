"""一条条格式一样的记录：按行拼成一条，格子不配错；聊天、动态不受影响。"""
from __future__ import annotations

import numpy as np

from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.automation.vision.records import group, read_records


def _card(y: float, start: str, no: str, end: str, price: str, seats: list[str], tag: str = "") -> list[TextBox]:
    out = [TextBox(tag, 47, y - 35, 66, 28, 1.0)] if tag else []
    out += [TextBox(t, x, y, w, 45, 1.0) for t, x, w in ((start, 54, 110), (no, 203, 200), (end, 443, 110),
                                                             (price, 639, 116))]
    out += [TextBox(t, x, y + 58, w, 38, 1.0) for t, x, w in (("上海虹桥", 50, 158), ("1小时50分", 234, 138),
                                                                  ("南京南", 426, 127))]
    return out + [TextBox(t, 54 + 178 * i, y + 148, 115, 36, 1.0) for i, t in enumerate(seats)]


def _page(n: int) -> list[TextBox]:
    return [b for i in range(n) for b in _card(60 + 260 * i, f"{8 + i:02d}:{i}7", f"G{7000 + i}", f"{10 + i:02d}:{i}7",
                                               f"¥{140 + i}起", ["二等有票", f"一等{i}张", "商务候补"][:2 + i % 2],
                                               "复兴号" if i % 3 else "")]


def test_each_record_keeps_its_own_cells():
    got = group(_page(9), 800)
    assert got is not None and len(got) == 9
    assert got[4].text == "复兴号｜12:47 G7004 14:47 ¥144起｜上海虹桥 1小时50分 南京南｜二等有票 一等4张"
    assert got[3].text.startswith("11:37 G7003 13:37 ¥143起") and got[3].text.endswith("一等3张 商务候补")


def test_a_chat_or_a_feed_is_not_a_record_list():
    chat = [TextBox(f"第{i}句话说了些什么" * (1 + i % 3), 80 if i % 2 else 300, 60.0 * i, 200 + 100 * (i % 3), 36, 1.0)
            for i in range(30)]
    assert group(chat, 800) is None
    table = [TextBox(f"{r}{c}", 90 + 90 * c, 60 * r, 60, 30, 1.0) for r in range(8) for c in range(3)]
    assert group(chat + [TextBox(b.text, b.x, b.y + 2000, b.w, b.h, 1.0) for b in table], 800) is None  # 聊天里发的表格截图


def test_a_tall_picture_is_read_in_pieces_without_breaking_records():
    page, image = _page(30), np.zeros((30 * 260 + 100, 800, 3), dtype=np.uint8)
    image[:, 0, 0], image[:, 0, 1] = np.arange(len(image)) % 256, np.arange(len(image)) // 256

    def read(part):
        top = int(part[0, 0, 0]) + 256 * int(part[0, 0, 1])
        return [TextBox(b.text, b.x, b.y - top, b.w, b.h, 1.0) for b in page if top <= b.y and b.y + b.h <= top + len(part)]

    got = read_records(image, read)
    assert got is not None and [b.text for b in got] == [b.text for b in group(page, 800) or []] and len(got) == 30
    assert read_records(image[:900], read) is None  # 一两屏不够长，照原来的整理
