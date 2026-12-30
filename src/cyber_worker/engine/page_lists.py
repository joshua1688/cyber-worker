"""一个网站连着抓几页时，哪一组是正文、哪一组是每页都有的菜单（boilerplate removal）。

后台网页按「名称加起来最长」把正文排第一；侧边菜单条目多的网站会排错。翻过页就看得出来：菜单每页都是同一批链接，正文每页不同。
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from cyber_worker.engine.ports.web import ListItem, WebList

SAME = 0.5  # 一组里超过这么多链接别的页也有：是菜单


def content_groups(pages: Sequence[WebList]) -> list[tuple[ListItem, ...]]:
    """每一页的正文那组，和 pages 一一对应；只有一页、或者哪组都像菜单时用排第一的那组。"""
    on = Counter(url for p in pages for url in {it.url for g in p.groups for it in g})

    def menu(group: tuple[ListItem, ...]) -> bool:
        return sum(on[it.url] > 1 for it in group) > len(group) * SAME
    out = []
    for p in pages:
        fresh = [g for g in p.groups if g and not menu(g)] if len(pages) > 1 else []
        out.append((fresh or [*p.groups, ()])[0])
    return out
