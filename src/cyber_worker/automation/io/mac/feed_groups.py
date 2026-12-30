"""读长内容时，画面上哪几个控件是同一条（帖子、评论、消息）：用 automation/feed 按重复结构认出来的记录分组。

认不出成片的列表就返回 None，调用的地方照旧按外框 / 排版分。"""

from __future__ import annotations

import re
from contextlib import suppress

from cyber_worker.automation.feed import when
from cyber_worker.automation.feed.fields import from_nest
from cyber_worker.automation.feed.model import BUTTON, LINK
from cyber_worker.automation.feed.records import page_of, pick
from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.io.mac.ax_snapshot import snapshot

NODES_MAX = 8000  # 一屏的网页读这么多个节点就够
SECONDS_MAX = 1.5
UP = 2  # 记录里的一片字往外找几层（字套在链接、按钮里，模型看到的编号是外面那层）
HOLDERS = (LINK, BUTTON)
FILL_MAX = 4  # 同一条前后两个编号之间最多夹这么多个没认出的才算进来（再多是别的栏插在中间）
MIN_SHARE = 0.3  # 认出来的记录至少要盖住这一屏这么多编号，不然不如原来的分法
CLOCK = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")  # 光写「时:分」的多半是视频时长


def web_area(window):
    """窗口里最大的那块网页。"""
    found = ax.walk(window, lambda e: ax.attr(e, "AXRole") == "AXWebArea")
    best, size = None, 0.0
    for e in found:
        r = ax.frame_of(e)
        if r is not None and r[2] * r[3] > size:
            best, size = e, r[2] * r[3]
    return best


def feed_groups(root, clip, seen: dict) -> tuple[dict[str, int], list[dict]] | None:
    """seen：编号 → 控件。返回 (编号 → 第几条, 各条认出的 {who, time, at, text, reply_to, parent})；
    parent 是上级那条的序号。认不出列表是 None。"""
    elements: list = []
    try:
        snap = snapshot(root, clip, nodes_max=NODES_MAX, seconds=SECONDS_MAX, elements=elements)
    except Exception:  # noqa: BLE001 - 读树出错就用原来的分法
        return None
    found = pick(page_of(snap))
    if found is None:
        return None
    ref_of: dict = {}
    for ref, element in seen.items():
        with suppress(TypeError):
            ref_of[element] = ref
    parent = {n.id: n.parent for n in snap.nodes}
    node_of = {n.id: n for n in snap.nodes}
    records = from_nest(found)
    out: dict[str, int] = {}
    for gid, rec in enumerate(records):
        for node in rec.nodes:
            at = node
            for _ in range(UP + 1):
                if at < 0:
                    break
                ref = ref_of.get(elements[at])
                if ref is not None:
                    out[ref] = gid
                    up = parent[at]
                    # 正好包着这段字的链接、按钮（名字链接：字和链接各有一个编号）也归这条
                    if up >= 0 and node_of[up].kind in HOLDERS and node_of[up].text.strip() == node_of[at].text.strip():
                        holder = ref_of.get(elements[up])
                        if holder is not None and holder not in out:
                            out[holder] = gid
                    break
                at = parent[at]
    if len(out) < MIN_SHARE * len(seen):
        return None
    groups = _fill(list(seen), out)
    if _merged(groups, seen):
        return None
    facts = [{"who": r.who, "time": r.time, "at": r.at, "text": r.text, "reply_to": r.reply_to, "parent": r.parent}
             for r in records]
    return groups, facts


def _merged(groups: dict[str, int], seen: dict) -> bool:
    """有一条里出现了两个发布时间：几条被并成了一条（切错了位置），这次认的不可信。"""
    times: dict[int, int] = {}
    last = None
    for ref in seen:  # 页面顺序：链接和它里面的字各有编号、挨着，同一个时间只算一次
        gid = groups.get(ref)
        if gid is None:
            continue
        text = (ax.text_of(seen[ref], 40) or "").strip()
        if not text or CLOCK.match(text) or when.parse(text) is None or (gid, text) == last:
            continue
        last = (gid, text)
        times[gid] = times.get(gid, 0) + 1
        if times[gid] > 1:
            return True
    return False


def _fill(order: list[str], groups: dict[str, int]) -> dict[str, int]:
    """前后两个编号属于同一条，夹在中间没认出来的几个也算这一条（「回复」按钮、分隔的「|」）；夹了一大片的不算。"""
    out = dict(groups)
    last_gid = None
    pending: list[str] = []
    for ref in order:
        gid = groups.get(ref)
        if gid is None:
            if last_gid is not None:
                pending.append(ref)
            continue
        if gid == last_gid and len(pending) <= FILL_MAX:
            for r in pending:
                out[r] = gid
        pending, last_gid = [], gid
    return out
