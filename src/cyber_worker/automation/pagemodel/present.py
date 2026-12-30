"""显示：页面模型出 show blocks 积木（engine/planner/blocks 的格式）。

用哪种积木由程序按结构特征定（choose）：一条条「谁 + 说了什么」→ message；字段整齐、数字多 → table；
一大段正文 → 文章（heading + text）；以图为主 → images 宫格；都带时间 → timeline。
模型只在用户说了看法时填参数（view / sort / top / seen），不逐条抄内容。默认的放不下（表太宽）自动退到下一个。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from cyber_worker.automation.pagemodel.model import Node, PageModel

VIEWS = ("thread", "table", "article", "images", "timeline")
SORTS = ("page", "likes", "time")
MAX = 60            # 一张卡片最多放这么多条
QUOTE = 40          # 楼中楼引用上级的字数
WIDE = 120          # 表格一格平均超过这么多字就太宽，退回一条条
LONG_TEXT = 400     # 平均一条超过这么多字、条数又少 → 是文章
NUMERIC = ("likes", "replies", "price", "duration")


@dataclass
class Features:
    n: int = 0              # 条数
    talk: float = 0         # 有名字又有正文的占比
    nested: bool = False    # 有楼中楼
    numeric: float = 0      # 带数字字段（赞、价格、时长）的占比
    pictures: float = 0     # 以图为主（有图、字少）的占比
    timed: float = 0        # 带时间的占比
    avg_text: float = 0     # 平均正文字数


def features(nodes: list[Node]) -> Features:
    if not nodes:
        return Features()
    n = len(nodes)

    def share(test) -> float:
        return sum(1 for x in nodes if test(x)) / n

    return Features(
        n=n,
        talk=share(lambda x: x.get("who") and x.get("text")),
        nested=any(x.parent is not None for x in nodes),
        numeric=share(lambda x: any(x.get(f) not in ("", None) for f in NUMERIC if f not in ("likes", "replies"))),
        pictures=share(lambda x: (x.get("image") or x.get("pics")) and len(str(x.get("text"))) < 30),
        timed=share(lambda x: x.get("at") or x.get("time")),
        avg_text=sum(len(str(x.get("text"))) for x in nodes) / n,
    )


def choose(model: PageModel, seen_only: bool = False) -> list[str]:
    """按结构特征给看法排先后：第一个是默认，后面是放不下时的退路。"""
    f = features(model.items(seen_only))
    scored = {
        "article": 3.0 if model.kind == "article" or (f.n <= 3 and f.avg_text >= LONG_TEXT) else 0,
        "thread": 2 * f.talk + (0.5 if f.nested else 0),
        "table": 2 * f.numeric + (0.5 if model.kind == "product" else 0),
        "images": 2.2 * f.pictures,
        "timeline": 1.2 * f.timed if not f.talk >= 0.5 and f.timed >= 0.8 else 0,
    }
    order = sorted(VIEWS, key=lambda v: -scored[v])
    return order if scored[order[0]] > 0 else ["thread", *[v for v in order if v != "thread"]]


def _num(v: object) -> float:
    m = re.search(r"[\d.]+", str(v).replace(",", ""))
    if not m:
        return 0.0
    n = float(m.group()) if m.group() != "." else 0.0
    return n * (10000 if "万" in str(v) else 1)


def _pick(model: PageModel, sort: str, top: int | None, seen_only: bool) -> list[Node]:
    nodes = model.items(seen_only)
    if sort == "likes":
        nodes = sorted(nodes, key=lambda n: -_num(n.get("likes", 0)))
    elif sort == "time":
        nodes = sorted(nodes, key=lambda n: str(n.get("at") or n.get("time")))
    return nodes[: min(top or MAX, MAX)]


def _counts(n: Node) -> str:
    bits = [f"赞 {n.get('likes')}" if n.get("likes") not in ("", 0, "0") else "",
            f"回复 {n.get('replies')}" if n.get("replies") not in ("", 0, "0") else ""]
    return " · ".join(b for b in bits if b)


def _pics(n: Node) -> list[dict]:
    caps = n.get("pics") or []
    return [{"capture": c} for c in caps] if isinstance(caps, list) else []


def _thread(model: PageModel, nodes: list[Node]) -> list[dict]:
    out = []
    for n in nodes:
        b: dict = {"type": "message", "who": str(n.get("who")), "text": str(n.get("text")),
                   "time": str(n.get("time") or n.get("at")), "images": _pics(n)}
        if n.parent is not None and 0 <= n.parent < len(model.nodes):
            up = model.nodes[n.parent]
            b["quote"] = f"{up.get('who')}：{str(up.get('text'))[:QUOTE]}"
        if note := _counts(n):
            b["note"] = note
        out.append({k: v for k, v in b.items() if v})
    return out


def _table(nodes: list[Node]) -> list[dict] | None:
    cols = [("who", "谁"), ("title", "标题"), ("text", "内容"), ("price", "价格"), ("duration", "时长"),
            ("likes", "赞"), ("replies", "回复"), ("time", "时间")]
    used = [(k, label) for k, label in cols if any(n.get(k) not in ("", None) for n in nodes)]
    full = [[str(n.get(k) or (n.get("at") if k == "time" else "")) for k, _ in used] for n in nodes]
    if not full or not used:
        return None
    if max(sum(len(r[c]) for r in full) / len(full) for c in range(len(used))) > WIDE:
        return None  # 有一栏太长（评论正文）：一条条放更好读
    rows = [[c[:200] for c in r] for r in full]
    return [{"type": "table", "columns": [label for _, label in used], "rows": rows}]


def _images(nodes: list[Node]) -> list[dict] | None:
    imgs = [{"capture": p["capture"], "caption": str(n.get("title") or n.get("text"))[:40]}
            for n in nodes for p in _pics(n)[:1]]
    return [{"type": "images", "layout": "grid", "images": imgs}] if imgs else None


def _timeline(nodes: list[Node]) -> list[dict] | None:
    steps = [{"time": str(n.get("time") or n.get("at")), "title": str(n.get("who") or n.get("title"))[:40],
              "text": str(n.get("text"))[:300]} for n in nodes if n.get("time") or n.get("at")]
    return [{"type": "timeline", "steps": steps}] if steps else None


def _article(model: PageModel, nodes: list[Node]) -> list[dict] | None:
    body = [{"type": "text", "text": str(n.get("text"))} for n in nodes if n.get("text")]
    if not body:
        return None
    first = nodes[0]
    head = str(model.title or first.get("title") or "")[:40]
    return ([{"type": "heading", "text": head}] if head else []) + body


def to_blocks(model: PageModel, view: str = "", sort: str = "page", top: int | None = None,
              seen_only: bool = False) -> list[dict]:
    """view 不写：程序按结构选（choose）；写了但放不下：退到下一个能放的。"""
    nodes = _pick(model, sort if sort in SORTS else "page", top, seen_only)
    order = choose(model, seen_only)
    if view in VIEWS:
        order = [view, *[v for v in order if v != view]]
    for v in order:
        got = {"thread": lambda: _thread(model, nodes) or None, "table": lambda: _table(nodes),
               "article": lambda: _article(model, nodes), "images": lambda: _images(nodes),
               "timeline": lambda: _timeline(nodes)}[v]()
        if got:
            return got
    return []
