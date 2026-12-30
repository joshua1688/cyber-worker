"""抓到的清单 → 表格文件（CSV，Excel / Numbers 直接打开）。

网页上每条卡片里的几段字（正文、作者、价格、标签）各成一列：同一个位置的字放同一列，列名用网页自己的叫法。
每条都一样的字（「加入购物车」「Tags:」）不成列。分不出列的，整条的字放一列。
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

from cyber_worker.engine.ports.web import ListItem

BASE = ("序号", "标题", "链接")
WHOLE = "卡片上的字"
PAGE = "第几页"
COLUMNS_MAX = 12  # 从卡片里最多分出几列
FILLED = 0.2      # 至少这么多条有字，才值得成一列
ALWAYS = 0.8      # 这么多条都有、又是同一句：固定的字，不是内容（只有几条有的「新品」「已售完」要留着）
# 网页给一段字起的名字里常见的词 → 列名；认不出的照原来的写
NAMES = {"price": "价格", "author": "作者", "tag": "标签", "date": "日期", "time": "时间", "score": "评分", "rating": "评分",
         "stock": "库存", "comment": "评论", "category": "分类", "desc": "简介", "summary": "简介", "location": "地点",
         "address": "地址", "text": "正文", "content": "正文", "title": "名称", "name": "名称"}


PART = "没抓全"  # 后面还有页没抓时写在结果里的话
_ALL = re.compile(r"全部|所有|全都|整站|都抓|抓完|一共\s*\d+\s*(?:条|本|个|件)")
_OWNS_PART = re.compile(r"没抓全|没抓完|只抓|才抓|前\s*\d+\s*页|后面还有|还(?:剩|有)\s*\d*\s*页")


def claims_all(answer: str, done: Sequence[str]) -> bool:
    """最后一次抓列表后面还有页没抓，回答却说是全部。"""
    last = next((x for x in reversed(done) if "表格的列是" in x), "")
    return PART in last and bool(_ALL.search(answer)) and not _OWNS_PART.search(answer)


def _cell(item: ListItem, key: str) -> str:
    return "、".join(dict.fromkeys(text for name, text in item.parts if name == key))


def part_columns(items: Sequence[ListItem]) -> list[str]:
    """卡片里哪几段字各成一列，按在卡片里出现的先后。"""
    filled = Counter(key for it in items for key in {name for name, _ in it.parts})
    order = list(dict.fromkeys(name for it in items for name, _ in it.parts))
    out = []
    for key in order:
        if filled[key] < len(items) * FILLED:
            continue
        cells = [_cell(it, key) for it in items]
        if len(items) > 1 and len(set(cells) - {""}) == 1 and filled[key] >= len(items) * ALWAYS:  # 每条都一样：按钮、小标题
            continue
        if all(it.title.startswith(c.rstrip(".… ")) and (c == it.title or c.endswith(("...", "…")))
               for c, it in zip(cells, items, strict=True)):  # 就是标题那一列，或者它截短的样子
            continue
        out.append(key)
    return out[:COLUMNS_MAX]


def titled(keys: Sequence[str]) -> list[str]:
    """列名：认得的词换成中文，重名的后面加号。"""
    out: list[str] = []
    for key in keys:
        words = re.split(r"[-_]", key.lower())
        name = next((zh for en, zh in NAMES.items() if en in words or f"{en}s" in words), key)
        same = sum(x == name or x.startswith(f"{name} ") for x in (*BASE, *out, PAGE))
        out.append(f"{name} {same + 1}" if same else name)
    return out


def write(path: Path, items: Sequence[tuple[int, ListItem]], link: Callable[[str], str]) -> list[str]:
    """（第几页，一条）写成表格，返回列名。"""
    keys = part_columns([it for _, it in items])
    head = [*BASE, *(titled(keys) or [WHOLE]), PAGE]
    with path.open("w", encoding="utf-8-sig", newline="") as f:  # 带 BOM：Excel 认得出中文
        w = csv.writer(f)
        w.writerow(head)
        for i, (page, it) in enumerate(items, 1):
            w.writerow([i, it.title, link(it.url), *([_cell(it, k) for k in keys] or [it.text]), page])
    return head
