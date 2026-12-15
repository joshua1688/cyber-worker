"""没有字段名的数据（protobuf 拆出来的字段号）按「形状」认一条条：同一个位置上反复出现的同一种结构是一组同类记录，
再按每一列值的样子（列统计）定哪一列是谁、说了什么、头像、时间、编号。

和 records 按字段名认是互补的：字段名认得出就用它，认不出（字段号、缩写名）才用这里。
一组至少 MIN_ROWS 行才判断（一行看不出哪列在变、哪列是固定的类型名）。"""

from __future__ import annotations

import re
import zlib
from collections.abc import Sequence
from datetime import UTC, datetime

MIN_ROWS = 2
COL_DEPTH = 3       # 一行往里看几层子结构
FILL = 0.5          # 一列至少这么多行有值才用
HUMAN = 0.8         # 文字列里这么多值像人写的
SHARE = 0.6         # 一组里这么多行认得出，才算这一组
WHO_MAX = 40
EARLIEST = 1104537600     # 时间列：2005-01-01 以后、到明天以前的时刻
NODE_DEPTH = 10     # 在整棵树里往下找结构最多几层
_CJK = re.compile(r"[㐀-鿿豈-﫿]")
_IDLIKE = re.compile(r"^[0-9a-fA-F_\-:=+/.]{8,}$")
_CODE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")   # send_uid：程序里的名字，不是人写的


def is_url(v: object) -> bool:
    return isinstance(v, str) and v.startswith(("http://", "https://", "//")) and " " not in v[:200]


def is_human_text(v: object) -> bool:
    """像人写的字：有汉字，或有两个以上字母；不是网址、不是编号、不是程序里的名字。"""
    if not isinstance(v, str) or not v.strip() or is_url(v) or _IDLIKE.match(v.strip()) or _CODE.match(v.strip()):
        return False
    return bool(_CJK.search(v)) or sum(c.isalpha() for c in v) >= 2


def epoch_of(v: object) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        n = float(v)
    except ValueError:
        return None
    if 1e12 <= n < 1e13:
        n /= 1000
    return n if EARLIEST < n < datetime.now().timestamp() + 86400 else None


def nodes(tree: object, path: str = "$", depth: int = 0, out: list | None = None) -> list[tuple[str, dict]]:
    """树里所有的结构（dict），带位置：list 里的下标不算位置（同一个重复字段里的都在一个位置）。"""
    out = [] if out is None else out
    if depth > NODE_DEPTH:
        return out
    if isinstance(tree, dict):
        out.append((path, tree))
        for k, v in tree.items():
            nodes(v, f"{path}.{k}", depth + 1, out)
    elif isinstance(tree, list):
        for v in tree[:500]:
            nodes(v, f"{path}[]", depth + 1, out)
    return out


def group_key(path: str, node: dict) -> str:
    """同一个位置、同一套字段（连下一层子结构的字段也算）：同一种记录。
    同一个位置上混着礼物、点赞、聊天几种消息时，外层常常一样（{类型名, 内容}），要看到内容里那一层才分得开。"""
    def keys(n: dict) -> str:
        return ",".join(sorted(n))
    inner = [f"{k}:{keys(v)}" for k, v in sorted(node.items()) if isinstance(v, dict)]
    return path + "|" + keys(node) + ("|" + ";".join(inner) if inner else "")


def _cells(node: dict, prefix: str = "", depth: int = 0) -> dict[str, object]:
    out: dict[str, object] = {}
    for k, v in node.items():
        p = f"{prefix}.{k}" if prefix else k
        if isinstance(v, list):
            v = v[0] if v and not isinstance(v[0], (list, dict)) else None  # 标量列表取第一个（头像的多个地址）
        if isinstance(v, dict):
            if depth < COL_DEPTH:
                out.update(_cells(v, p, depth + 1))
        elif v is not None:
            out[p] = v
    return out


def _parent(path: str) -> str:
    return path.rsplit(".", 1)[0] if "." in path else ""


class _Col:
    def __init__(self, path: str, values: list[object]):
        self.path = path
        self.values = values
        have = [v for v in values if v is not None]
        self.fill = len(have) / len(values)
        strs = [v for v in have if isinstance(v, str)]
        self.is_str = bool(have) and len(strs) == len(have)
        self.urls = sum(is_url(v) for v in strs) / max(1, len(strs))
        self.human = sum(is_human_text(v) for v in strs) / max(1, len(strs))
        self.mean = sum(len(v) for v in strs) / max(1, len(strs))
        self.distinct = len({repr(v) for v in have})
        n = len(have)
        # 固定不变的类型名（WebcastChatMessage 这类）：每行都一样、又不是人话里常见的样子
        self.constant = n >= MIN_ROWS and self.distinct == 1 and not (strs and (_CJK.search(strs[0]) or " " in strs[0]))
        self.times = sum(epoch_of(v) is not None for v in have) / max(1, n)


def _named(path: str) -> bool:
    """字段名是昵称、某某名（nick、name、badgename、screen_name）。没有字段名的（protobuf 的编号）不算。"""
    key = path.rsplit(".", 1)[-1].split("[", 1)[0].lower()
    return key in ("nick", "uname") or key.endswith(("name", "nick"))


def extract(rows: list[dict], talk_kind: str = "post") -> list[dict | None]:
    """一组同类记录 → 每行认出的一条（认不出是 None，和 rows 一一对应）；这一组不像内容就全是 None。"""
    n = len(rows)
    if n < MIN_ROWS:
        return [None] * n
    cells = [_cells(r) for r in rows]
    paths = sorted({p for c in cells for p in c})
    cols = [_Col(p, [c.get(p) for c in cells]) for p in paths]
    cols = [c for c in cols if c.fill >= FILL and not c.constant]
    words = [c for c in cols if c.is_str and c.urls == 0 and c.human >= HUMAN]
    urls = [c for c in cols if c.is_str and c.urls >= 0.8]
    def avatar_of(path: str) -> _Col | None:  # 名字所在的子结构里（任意深）的网址：头像
        home = _parent(path)
        return min((u for u in urls if home and u.path.startswith(home + ".")), key=lambda u: len(u.path), default=None)

    who = next((c for c in sorted(words, key=lambda c: (c.mean, c.path)) if c.mean <= WHO_MAX
                and avatar_of(c.path) is not None), None)  # 和头像在同一个子结构里的短字：名字
    rest = [c for c in words if c is not who]
    text = max(rest, key=lambda c: (c.mean, -c.path.count(".")), default=None)
    if who is None and text is not None:  # 没有头像：比正文短、在子结构里的字当名字
        short = [c for c in rest if c is not text and c.mean <= WHO_MAX and c.mean < text.mean
                 and c.path.count(".") > text.path.count(".")]
        who = min(short, key=lambda c: c.mean, default=None)
    if text is None or _named(text.path):   # 「正文」那列本身叫昵称 / 某某名：是名单、标签，不是谁说的话
        return [None] * n
    avatar = avatar_of(who.path) if who is not None else None
    at = next((c for c in cols if c.times >= 0.8), None)
    ids = [c for c in cols if c.fill == 1 and c.distinct == n and c is not at and c not in words
           and all((isinstance(v, int) and v >= 100000) or (isinstance(v, str) and _IDLIKE.match(v))
                   for v in c.values)]
    ident = ids[0] if ids else None
    out: list[dict | None] = []
    for c in cells:
        said = c.get(text.path)
        if not isinstance(said, str) or not said.strip():
            out.append(None)
            continue
        item: dict = {"text": said.strip()}
        if who is not None and isinstance(c.get(who.path), str):
            item["who"] = str(c[who.path]).strip()
        if avatar is not None and is_url(c.get(avatar.path)):
            u = str(c[avatar.path])
            item["avatar"] = "https:" + u if u.startswith("//") else u
        if at is not None and (t := epoch_of(c.get(at.path))) is not None:
            item["at"] = datetime.fromtimestamp(t, UTC).astimezone().isoformat(timespec="seconds")
        if ident is not None:
            item["id"] = str(c[ident.path])
        ok = bool(item.get("who") or item.get("at") or item.get("id"))
        item["kind"] = talk_kind if item.get("who") else "article"
        out.append(item if ok else None)
    if sum(x is not None for x in out) < SHARE * n:
        return [None] * n
    return out


def _score(found: list[dict | None]) -> int:
    return sum(1 + bool(x.get("who")) + bool(x.get("avatar")) + bool(x.get("at")) for x in found if x is not None)


def pick(groups: dict[str, list[dict]], talk_kind: str = "post") -> dict[str, list[dict | None]]:
    """几组里挑出内容记录：同一条记录会在好几层都成组（整条推送、外层信封、内容本身、里面的用户），
    挑认得最全的那层（有名字、头像、时间的加分），和它上下套着的不再算。"""
    found = {k: extract(rows, talk_kind) for k, rows in groups.items()}
    ranked = sorted((k for k in found if _score(found[k])), key=lambda k: (-_score(found[k]), -k.count(".")))
    chosen: dict[str, list[dict | None]] = {}
    for k in ranked:
        path = k.split("|")[0]
        if any(_nested(path, c.split("|")[0]) for c in chosen):
            continue
        chosen[k] = found[k]
    return chosen


def _nested(a: str, b: str) -> bool:
    return a == b or a.startswith((b + ".", b + "[")) or b.startswith((a + ".", a + "["))


def items_in(trees: Sequence[object], talk_kind: str = "post") -> list[dict]:
    """几棵树（一个响应里拆出来的）里的内容记录。"""
    groups: dict[str, list[dict]] = {}
    for t in trees:
        for path, node in nodes(t):
            groups.setdefault(group_key(path, node), []).append(node)
    out: list[dict] = []
    for key, found in pick(groups, talk_kind).items():
        path = key.split("|")[0]
        out += [{**g, "path": path, "id": g.get("id") or f"{path}#{i}"} for i, g in enumerate(found) if g is not None]
    return out


def unzip(data: bytes) -> bytes | None:
    """整段是 gzip / zlib 压缩的：解开；不是是 None。"""
    for wbits, magic in ((16 + zlib.MAX_WBITS, (b"\x1f\x8b",)), (zlib.MAX_WBITS, (b"\x78\x01", b"\x78\x5e",
                                                                                  b"\x78\x9c", b"\x78\xda"))):
        if data[:2] in magic:
            try:
                return zlib.decompressobj(wbits).decompress(data)
            except zlib.error:
                return None
    return None
