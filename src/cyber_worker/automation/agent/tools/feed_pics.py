"""截长图读动态时，把每一条的配图从长图里切出来存进图片库：模型拿编号就能图文一起给用户看（show 的 message 积木），
不用再滚回去一张张截。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from cyber_worker.automation.agent import feed_table
from cyber_worker.automation.agent.tools.screenshot import png
from cyber_worker.automation.media import captures
from cyber_worker.automation.pagemodel import align, present
from cyber_worker.engine.planner.blocks import MAX_ROWS

PICS_MAX = 60  # 一次最多存这么多张（和一张卡片能放的一样多）
MIN_SIDE = 24  # 比这还小（像素）的不是配图（图标、表情）


def save_pics(root: Path, img: np.ndarray, posts: Sequence[tuple[int, float, float, Sequence]],
              where: str) -> dict[int, list[str]]:
    """posts：（这一条是第几行, y, 高, 图的框 [(x, y, w, h)]），都是长图里的像素。
    回 {第几行: [截图编号]}。每张存的时候带上整条动态的样子，「看是在哪截的」能看到它在哪一条里。"""
    out: dict[int, list[str]] = {}
    total = 0
    for line, y, h, boxes in posts:
        top, bottom = max(0, int(y)), min(img.shape[0], int(y + h))
        if not boxes or bottom - top < MIN_SIDE:
            continue
        post = img[top:bottom]
        origin = png(post)
        for bx, by, bw, bh in boxes:
            if total >= PICS_MAX:
                return out
            x0, y0 = max(0, int(bx)), max(0, int(by))
            x1, y1 = min(img.shape[1], int(bx + bw)), min(img.shape[0], int(by + bh))
            if x1 - x0 < MIN_SIDE or y1 - y0 < MIN_SIDE:
                continue
            box = [x0 / post.shape[1], (y0 - top) / post.shape[0], (x1 - x0) / post.shape[1], (y1 - y0) / post.shape[0]]
            rel = captures.save(root, png(img[y0:y1, x0:x1]), ".png", "capture", where=where, origin=origin, box=box)
            out.setdefault(line, []).append(rel)
            total += 1
    return out


def with_pics(lines: list[str], saved: dict[int, list[str]]) -> list[str]:
    """把配图的编号写在那一条后面。"""
    return [f"{t}（配图：{'、'.join('截图编号 ' + r for r in saved[i])}）" if i in saved else t
            for i, t in enumerate(lines)]


def feed_items(items: list[dict], lines: list[str], saved: dict[int, list[str]], span: tuple[int, int] | None,
               marks: tuple = ()) -> list[dict]:
    """截长图读到的一条条（who / text / time / pics）：只留读的范围里的（span：范围是第几行到第几行；None = 全部）。
    marks：范围两头的标记；哪一条里有一行就是标记（时间写在最后一行：比要的早的那条），整条都不算范围里的。
    show 的 read 积木按这里的顺序放，模型说第几到第几条就行。"""
    out = []
    for it in items:
        a, b = it["rows"]
        if span is not None and not (span[0] <= a and b <= span[1]):  # 整条都在范围里才算（按行号：「[图片]」这种行到处都有）
            continue
        if any(m is not None and m.search(t) for m in marks for t in lines[a:b]):
            continue
        out.append({"who": it.get("who") or "", "text": it.get("text") or "", "time": it.get("time") or "",
                    "pics": [p for i in range(a, b) for p in saved.get(i, [])]})
    return out


FEED_MAX = 100  # 读到的原样放进卡片：最多这么多条
PLACEHOLDER = re.compile(r"\[图片\]\s*")


def _shown(text: str, pics: list[str]) -> str:
    """图已经在下面显示了：正文里的「[图片]」占位不再写。"""
    if not pics:
        return text
    return "\n".join(t for line in text.splitlines() if (t := PLACEHOLDER.sub("", line).strip()))


def read_count(tree: list) -> int:
    """read 积木换成的消息有多少条（不占模型自己能写的块数）。"""
    return sum(1 for b in tree if isinstance(b, dict) and b.get("_read")) + sum(
        read_count(b["blocks"]) for b in tree if isinstance(b, dict) and isinstance(b.get("blocks"), list))


def _reply_note(f: dict, feed: list[dict]) -> dict:
    """楼中楼：挂在那一条下面（reply）；回的是楼里另一条回复时再写明回的是谁。"""
    p = f.get("parent")
    if not (isinstance(p, int) and 0 <= p < len(feed)):
        return {}
    up = feed[p]
    return {"reply": True, **({"to": up["who"]} if up.get("parent") is not None and up.get("who") else {})}


def _counts(f: dict) -> dict:
    """赞数、回复数、头像地址（网页接口给了才有）。"""
    out = {k: str(f[k]) for k in ("likes", "replies") if f.get(k) not in (None, "", 0, "0")}
    if str(f.get("avatar") or "").startswith(("https://", "http://")):
        out["avatar"] = f["avatar"]
    return out


def _tables(feed: list[dict]) -> list[dict]:
    return [{**x, "_read": True} for x in feed_table.to_blocks(feed, MAX_ROWS)]


def expand_read(tree: list, feed: list[dict], page=None) -> list:
    """把 read 积木（放刚读到的第几到第几条）换成一条条 message 积木；page 积木按页面模型换成程序选的积木。
    没读过就原样留着，由检查说清。"""
    out: list = []
    for b in tree:
        if not isinstance(b, dict):
            out.append(b)
            continue
        if b.get("type") == "page":
            if page is None and not feed:
                raise ValueError("show 的 page 积木：这件事里还没 read_all 读过，没有可放的")
            if page is None and feed[0].get("cells") and b.get("view") in (None, "", "table"):
                out += _tables(feed[:int(b.get("top") or FEED_MAX)])
                continue
            model = page if page is not None else align.build(feed, [])
            got = present.to_blocks(model, str(b.get("view") or ""), str(b.get("sort") or "page"), b.get("top"),
                                    bool(b.get("seen")))
            out += [{**x, "_read": True} for x in got]
            continue
        if b.get("type") == "read":
            if not feed:
                raise ValueError("show 的 read 积木：这件事里还没 read_all 读过，没有可放的")
            lo = max(1, int(b.get("from") or 1))
            hi = min(len(feed), int(b.get("to") or len(feed)))
            if feed[lo - 1:hi] and feed[0].get("cells"):  # 网页上本来就是表格：还放成表格
                out += _tables(feed[lo - 1:hi][:FEED_MAX])
                continue
            out += [{"_read": True, "type": "message", "who": f["who"], "text": _shown(f["text"], f["pics"]), "time": f["time"],
                     "images": [{"capture": p} for p in f["pics"]], **_reply_note(f, feed), **_counts(f)}
                    for f in feed[lo - 1:hi][:FEED_MAX]]
            continue
        if isinstance(b.get("blocks"), list):
            b = {**b, "blocks": expand_read(b["blocks"], feed, page)}
        out.append(b)
    return out


def pics_note(saved: dict[int, list[str]], items: int = 0) -> str:
    n = sum(len(v) for v in saved.values())
    if not items and not n:
        return ""
    pics = f"，配图从长图里切下来存好了 {n} 张" if n else ""
    return (f"。读到的 {items} 条按顺序编了号（1–{items}）{pics}：要原样给用户看（图文一起）就用 show 的 blocks 放一块 "
            "{\"type\": \"read\"}（只要其中几条加 from / to，第几到第几条），名字、字、时间、配图程序会填，不要自己一条条抄"
            if items else f"。配图从长图里切下来存好了 {n} 张，编号写在那一条后面")
