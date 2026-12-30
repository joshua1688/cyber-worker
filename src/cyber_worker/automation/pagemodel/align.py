"""对齐：画面上读到的一条条（结构、顺序、层级）和抓包认出的一条条（数据）对成页面模型。

规则：数据以抓包为准；顺序、看没看到、层级以画面为准（画面没给层级时用抓包的上级）。
对法：正文开头（只留字母数字汉字）互相包含、名字对得上或一边没名字；按画面顺序找，抓包那条只用一次。
画面有、抓包没有 → 来源 screen；抓包有、画面没有 → seen False，排在后面。"""

from __future__ import annotations

import re
from collections import Counter

from cyber_worker.automation.pagemodel.model import Node, PageModel, Value

HEAD = 16
HEAD_MIN = 4
CUT = re.compile(r"(展开|全文|更多|收起)+$")
FIELDS = ("who", "avatar", "text", "title", "at", "likes", "replies", "url", "image", "price", "duration")
SCREEN_FIELDS = ("who", "text", "time", "pics")   # 画面读到的字段（pics：截下来的配图编号）


def key(text: object) -> str:
    return CUT.sub("", re.sub(r"[^\w]|_", "", str(text or "")).casefold())


def _same_who(a: object, b: object) -> bool:
    x, y = key(a), key(b)
    return not x or not y or x in y or y in x


def _match(screen: dict, rec: dict) -> bool:
    s, r = key(screen.get("text")), key(rec.get("text"))
    if len(s) < HEAD_MIN or len(r) < HEAD_MIN:
        return False
    return (r[:HEAD] in s or s[:HEAD] in r) and _same_who(screen.get("who"), rec.get("who"))


def build(screen: list[dict], records: list[dict], *, url: str = "", site: str = "", title: str = "") -> PageModel:
    """screen：画面读到的（read_all 的 run.feed：who / text / time / parent 序号 / depth）；
    records：抓包认出的（automation/netcap/records：kind / id / parent / who / text / … / path）。"""
    model = PageModel(url=url, site=site, title=title)
    used: set[int] = set()
    by_id: dict[str, int] = {}
    for i, sc in enumerate(screen):
        hit = next((k for k, r in enumerate(records) if k not in used and _match(sc, r)), None)
        node = Node(role="item", order=i, depth=int(sc.get("depth") or 0),
                    parent=sc.get("parent") if isinstance(sc.get("parent"), int) else None)
        for f in SCREEN_FIELDS:
            if sc.get(f):
                node.data[f] = Value(sc[f], "screen")
        if hit is not None:
            used.add(hit)
            rec = records[hit]
            node.kind, node.id = rec.get("kind", ""), str(rec.get("id") or "")
            path = str(rec.get("path") or "")
            for f in FIELDS:
                if rec.get(f) in (None, ""):
                    continue
                both = f in node.data and (f != "text" or key(rec[f]).startswith(key(node.data[f].v)[:HEAD]))
                node.data[f] = Value(rec[f], "both" if both else "data", path)  # 数据以抓包为准
            if node.id:
                by_id[node.id] = len(model.nodes)
        model.nodes.append(node)
    # 画面上读的那种（对上的大多是评论）：抓包里别的种类（旁边的推荐视频、商品）不是这一串的，不往后补
    main = Counter(records[k].get("kind", "") for k in used).most_common(1)
    for k, rec in enumerate(records):  # 抓包里有、画面上没看到的：排在后面
        if k in used or not rec.get("text") or (main and rec.get("kind", "") != main[0][0]):
            continue
        node = Node(role="item", kind=rec.get("kind", ""), order=len(model.nodes), seen=False, id=str(rec.get("id") or ""),
                    data={f: Value(rec[f], "data", str(rec.get("path") or "")) for f in FIELDS if rec.get(f) not in (None, "")})
        if node.id:
            by_id[node.id] = len(model.nodes)
        model.nodes.append(node)
    recs = {str(r.get("id")): r for r in records if r.get("id")}
    for i, n in enumerate(model.nodes):  # 画面没给层级：用抓包的上级
        up = str(recs.get(n.id, {}).get("parent") or "")
        if n.parent is None and up in by_id and by_id[up] != i:
            n.parent = by_id[up]
            n.depth = max(n.depth, model.nodes[n.parent].depth + 1)
    kinds = Counter(n.kind for n in model.nodes if n.kind)
    model.kind = kinds.most_common(1)[0][0] if kinds else ""
    paths = Counter((records[k].get("path", ""), records[k].get("kind", "")) for k in used)
    model.bound = {p: kd for (p, kd), c in paths.items() if p and c >= 2}
    return model


def coverage(model: PageModel) -> dict:
    """对得怎么样：画面上的条数、对上的、只有画面的、只有抓包的。"""
    seen = [n for n in model.nodes if n.seen]
    return {"screen": len(seen), "both": sum(1 for n in seen if n.id),
            "screen_only": sum(1 for n in seen if not n.id), "data_only": sum(1 for n in model.nodes if not n.seen)}
