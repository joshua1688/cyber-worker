"""在浏览器里读的列表（视频、商品、文章）→ 标题 + 链接的清单，和 web_list 抓的一样能用 show 的 links 放出来。

标题来自网站接口的条目；接口多半只给编号不给链接，链接按页面上的写法推（URL template）：
页面上至少两个链接里带着条目的编号、写法相同，就照这个写法给其余的补上。
"""
from __future__ import annotations

import re
from collections import Counter
from types import SimpleNamespace

from cyber_worker.automation.agent.tools import api_list

TITLED = {"video", "article", "product", "post"}  # 有标题的几种内容；评论、消息没有
TITLED_SHARE = 0.8   # 这么多条有标题和链接才算一份清单
LEAST = 3            # 少于几条不算清单
SAME_FORM = 2        # 几个链接写法相同才照着推
HOLE = "{id}"


def _form(url: str, key: str) -> str:
    """链接里的编号换成空位；编号要是完整的一段（/BV1x/、id=123），夹在别的字里不算。"""
    m = re.search(rf"(?<=[/=]){re.escape(key)}(?=$|[/?#&.])", url)
    if not m:
        return ""
    tail = url[m.end():]
    path = "?" not in url[:m.start()]  # 编号在路径里：后面的参数是统计用的，不要
    return url[:m.start()] + HOLE + (re.split(r"[?#]", tail)[0] if path else "")


def with_urls(items: list[dict], links: list[str]) -> list[dict]:
    """给没有链接的条目补上链接；推不出写法就原样。"""
    keys = [str(it.get("id") or "") for it in items]
    forms: Counter[str] = Counter()
    for key in {k for k in keys if len(k) >= 3 and not k.startswith("$")}:
        forms.update({f for url in links if (f := _form(url, key))})
    best = forms.most_common(1)
    if not best or best[0][1] < SAME_FORM:
        return items
    form = best[0][0]
    return [it if it.get("url") or not k or k.startswith("$") else {**it, "url": form.replace(HOLE, k)}
            for it, k in zip(items, keys, strict=True)]


def entries(items: list[dict], links: list[str]) -> list[SimpleNamespace]:
    """条目 → 清单的一条条（title、url）；不是有标题的内容、凑不齐标题和链接是空的。"""
    items = [it for it in items if it.get("kind") in TITLED]
    if len(items) < LEAST:
        return []
    out = [SimpleNamespace(title=str(it["title"]), url=str(it["url"]))
           for it in with_urls(items, links) if it.get("title") and it.get("url")]
    return out if len(out) >= max(LEAST, TITLED_SHARE * len(items)) else []


def note(rt, run, driver, page_url: str, api=None, limit: int | None = None) -> str:
    """read_all 读完后：读的是有标题的列表就记成一份清单，返回给模型的一句话；不是就空。"""
    api = api or api_list.find(rt.netcap, page_url, api_list.wall_start(run), run.feed)
    if api is None:
        return ""
    links: list[str] = getattr(driver, "page_links", lambda: [])()
    got = entries(api.items[:limit], links)
    if not got:
        return ""
    names = {str(it.get("who") or "") for it in api.items}
    rt._remember_list(names.pop() if len(names) == 1 and "" not in names else "网页上的列表", page_url, got)
    return (f"这 {len(got)} 条的标题和链接已经记成清单：用户要清单、标题、链接，就用 show（kind list，links 写 last），"
            "不要放 read 积木（那是正文，没有标题）")
