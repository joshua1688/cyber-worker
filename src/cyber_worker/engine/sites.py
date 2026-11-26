"""以前按整串网址记的程序（每个搜索词、每个页面各算一个）合并成按网站记：分类留一条，学会的本事合在一起。"""
from __future__ import annotations

from cyber_worker.engine.links import site_of
from cyber_worker.engine.ports.memory import RecordStore


def merge_by_site(classes: RecordStore, lessons: RecordStore) -> int:
    """工作室启动时做一次（做过的再做不变）。返回合并掉了几条。"""
    moved = 0
    for store, join in ((classes, _one_class), (lessons, _all_lessons)):
        groups: dict[str, list[str]] = {}
        for key in store.names():
            site = site_of(key)
            if site != key:
                groups.setdefault(site, []).append(key)
        for site, keys in groups.items():
            store.save(join([store.load(site), *(store.load(k) for k in keys)]), site)
            for k in keys:
                store.delete(k)
            moved += len(keys)
    return moved


def _one_class(parts: list[list[dict]]) -> list[dict]:
    """分类留一条：你手动改过的优先，其次第一条认出了类的，都没有就「none」。"""
    rows = [r for p in parts for r in p]
    pick = next((r for r in rows if r.get("by") == "user"), None) \
        or next((r for r in rows if r.get("category") not in (None, "", "none")), None)
    return [pick or {"category": "none"}]


def _all_lessons(parts: list[list[dict]]) -> list[dict]:
    """学会的本事合在一起：同一种情况只留一条（确认次数多的那条，次数相加）。"""
    out: dict[str, dict] = {}
    for row in (r for p in parts for r in p):
        key = str(row.get("situation", "")).strip()
        old = out.get(key)
        if old is None:
            out[key] = dict(row)
        else:
            keep = row if row.get("confirmed", 0) > old.get("confirmed", 0) else old
            out[key] = {**keep, "confirmed": old.get("confirmed", 0) + row.get("confirmed", 0)}
    return list(out.values())
