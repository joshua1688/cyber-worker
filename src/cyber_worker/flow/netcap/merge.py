"""把网站接口返回的一条条（抓包认出的）对回屏上读到的一条条：屏上的字被截断、名字没读出、时间是「3 小时前」时，
用接口里的补全（完整正文、名字、准确时间、赞数、回复数、头像网址、楼中楼的上级）。

按正文开头对：接口正文的开头在屏上这行里（或屏上这行的开头在接口正文里，屏上被截断时），名字对得上或屏上没名字才算。
对不上的不动；屏上没读到的不加进来（只说接口里还有几条）。"""

from __future__ import annotations

import re

HEAD = 16      # 比正文开头这么多字
HEAD_MIN = 4   # 正文短于这么多字不对（「哈哈」「赞」太多重复）
FILL = ("at", "likes", "replies", "avatar", "url")


def _squash(text: str) -> str:
    return re.sub(r"[\s|]+", "", str(text or "")).casefold()


CUT = re.compile(r"(…|\.{3}|展开|全文|更多|收起)+$")  # 屏上被截断时结尾的记号


def head(text: str) -> str:
    """正文开头（拿来比两边是不是同一条）；太短的不比，回空。"""
    flat = _squash(text)
    return flat[:HEAD] if len(flat) >= HEAD_MIN else ""


def _screen(text: str) -> str:
    return CUT.sub("", _squash(text))


def _same_who(screen: str, api: str) -> bool:
    a, b = _squash(screen), _squash(api)
    return not a or not b or a in b or b in a


def with_api(feed: list[dict], items: list[dict]) -> tuple[list[dict], int]:
    """feed：read_all 的 run.feed（who / text / time / parent 序号）；items：records 认出的（kind / id / who / text / …）。
    返回补好的 feed 和接口里有、屏上没对上的条数。"""
    usable = [it for it in items if len(_squash(it.get("text", ""))) >= HEAD_MIN]
    heads: dict[str, int] = {}
    for k, it in enumerate(usable):
        heads.setdefault(_squash(it["text"])[:HEAD], k)
    used: dict[int, int] = {}   # 接口那条 → feed 序号
    by_id: dict[str, int] = {}
    for i, rec in enumerate(feed):
        flat = _screen(rec.get("text", ""))
        if len(flat) < HEAD_MIN:
            continue
        hit = next((k for h, k in heads.items() if k not in used and (h in flat or flat[:HEAD] in _squash(usable[k]["text"]))
                    and _same_who(rec.get("who", ""), usable[k].get("who", ""))), None)
        if hit is None:
            continue
        it = usable[hit]
        used[hit] = i
        if it.get("id"):
            by_id[str(it["id"])] = i
        if it.get("who") and not rec.get("who"):
            rec["who"] = it["who"]
        if len(_squash(it["text"])) > len(flat):  # 屏上被「展开」截断了：用完整的
            rec["text"] = it["text"]
        for field in FILL:
            if it.get(field) and not rec.get(field):
                rec[field] = it[field]
        rec["api"] = True
    for k, i in used.items():  # 楼中楼：接口说上级是谁，屏上也读到了上级，就挂上
        up = usable[k].get("parent")
        if up and feed[i].get("parent") is None and str(up) in by_id and by_id[str(up)] != i:
            feed[i]["parent"] = by_id[str(up)]
    return feed, len(usable) - len(used)
