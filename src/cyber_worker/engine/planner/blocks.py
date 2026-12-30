"""show 的积木（声明式界面，declarative UI）：模型用一组积木搭卡片，程序只检查结构、限住数量，页面照着画。

积木分两种：容器（section 分段、columns 并排，里面再放积木）和内容（小标题、文字、列表、提示框、代码、引用、
键值、图片组、聊天消息、表格、时间线、大数字、条形图、链接）。文字类积木里可以写行内标记：**加粗**、`代码`、[字](网址)。
图片写成引用（视频镜头 / 截下来的图 / 本机文件），由执行的一侧换成真的图。
这里只管形状：check 把积木理顺（去掉不认识的字段、截长）或说清哪里不对。
"""
from __future__ import annotations

import re

BLOCK_TYPES = ("section", "columns", "heading", "text", "list", "callout", "code", "quote", "kv", "images", "message",
               "table", "timeline", "stat", "bars", "link", "read", "page")
CONTAINERS = ("section", "columns")
LAYOUTS = ("grid", "hero", "masonry", "carousel", "compare")  # 图片组怎么排：网格 / 一大几小 / 瀑布流 / 左右划 / 对比
TONES = ("note", "tip", "important", "warning", "caution")  # 提示框的语气：说明 / 小贴士 / 重要 / 注意 / 小心
RATIOS = ("1", "4/3", "3/4", "16/9", "9/16", "auto")
MAX_DEPTH = 3       # 容器最多套三层
MAX_BLOCKS = 40     # 一张卡片里积木总数
MAX_IMAGES = 60     # 一张卡片里的图
MAX_COLS = 6
MAX_ROWS = 40       # 表格行数
MAX_TABLE_COLS = 8
MAX_ITEMS = 20      # 键值、时间线、条形图各自的条数
TEXT_MAX = 600
CODE_MAX = 4000
SHORT_MAX = 80

STR = {"type": "string"}

# 消息下面那行小字，一栏只放一样：没读到就空着，不拿别的话顶上（时间栏里写「高赞」，赞数栏里写「很多」）
_WHEN = re.compile(r"\d|刚|今|昨|前天|星期|周|早|午|晚|凌晨|月|年|now|today|yesterday|ago|just", re.I)
_LIKED = re.compile(r"^(?:👍|点赞|获赞|赞)?\s*([\d.,]+\s*[万亿wkm]?\+?)\s*(?:个|次)?(?:👍|赞|点赞|likes?)?$", re.I)
_LIKE_WORD = re.compile(r"👍|赞|like", re.I)


def _tidy_meta(out: dict) -> None:
    """时间栏只留时间，赞数、回复数只留数；赞数写进了时间栏就挪回去。"""
    when = str(out.get("time") or "")
    if when and _LIKE_WORD.search(when):
        if (m := _LIKED.match(when)) and not out.get("likes"):
            out["likes"] = m.group(1).strip()
        del out["time"]
    elif when and not _WHEN.search(when):
        del out["time"]
    for f in ("likes", "replies"):
        if f in out and not re.search(r"\d", str(out[f])):
            del out[f]
IMAGE = {"type": "object", "description": "一张图：shot（视频镜头号，几个视频时加 video）/ capture（截图工具给的编号）/ "
                                          "file（本机图片文件的完整路径）三选一；可加 tag 角标、caption 一句说明、mark 圈出来",
         "properties": {"shot": {"type": "integer"}, "video": STR, "capture": STR, "file": STR, "tag": STR, "caption": STR,
                        "mark": {"type": "boolean"}}}
BLOCK = {"type": "object", "properties": {
    "type": {"type": "string", "enum": list(BLOCK_TYPES)},
    "title": STR, "note": STR, "text": STR, "who": STR, "time": STR, "quote": STR, "url": STR,
    "value": STR, "delta": STR,
    "ordered": {"type": "boolean", "description": "list：有先后顺序写 true（1. 2. 3.），没有就不写"},
    "items": {"type": "array", "description": "list 的每一条：一句字，或 {title 名字, text 说明, quote 一句原话}",
              "items": {"anyOf": [STR, {"type": "object", "properties": {
                  "title": STR, "text": STR, "quote": STR, "ordered": {"type": "boolean"},
                  "items": {"type": "array", "description": "这一条下面再分的点（往里缩一层，最多三层），写法同上",
                            "items": {"anyOf": [STR, {"type": "object"}]}}}}]}},
    "tone": {"type": "string", "enum": list(TONES), "description": "callout 的语气"},
    "lang": {"type": "string", "description": "code 的语言或用途（python、终端…）"},
    "blocks": {"type": "array", "items": {"type": "object"}, "description": "section / columns 里面的积木（同样的写法）"},
    "layout": {"type": "string", "enum": list(LAYOUTS)},
    "cols": {"type": "integer"}, "ratio": {"type": "string", "enum": list(RATIOS)},
    "max": {"type": "integer", "description": "图片组最多先放几张，多的最后一格写 +N"},
    "images": {"type": "array", "items": IMAGE},
    "pairs": {"type": "array", "items": {"type": "array", "items": STR}},
    "columns": {"type": "array", "items": STR},
    "rows": {"type": "array", "items": {"type": "array"}, "description": "表格每行；格子是字，或一张图（同 images 的写法）"},
    "best": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}},
             "description": "表格里要标出来的格子 [行, 列]（从 0 数，不算表头）"},
    "steps": {"type": "array", "items": {"type": "object", "properties": {
        "time": STR, "title": STR, "text": STR, "image": IMAGE}}},
    "bars": {"type": "array", "items": {"type": "object", "properties": {
        "label": STR, "value": {"type": "number"}, "text": STR}}},
    "view": {"type": "string", "enum": ["thread", "table", "article", "images", "timeline"],
             "description": "page：用户说了要怎么看才写（一条条 / 表格 / 文章 / 宫格 / 时间线），不写程序按页面结构选"},
    "sort": {"type": "string", "enum": ["page", "likes", "time"], "description": "page：按页面顺序 / 赞多的在前 / 按时间"},
    "top": {"type": "integer", "description": "page：只放前几条"},
    "seen": {"type": "boolean", "description": "page：true = 只放画面上看到的（不写也放抓包里有、还没滚到的）"},
    "from": {"type": "integer", "description": "read：从读到的第几条放起（从 1 数），不写从第一条"},
    "to": {"type": "integer", "description": "read：放到第几条，不写放到最后"},
}, "required": ["type"]}


class BlockError(ValueError):
    """积木写得不对：一句说清哪一块、怎么改。"""


def _s(v: object, n: int = SHORT_MAX) -> str:
    return str(v if v is not None else "").strip()[:n]


def image_ref(v: object, where: str) -> dict:
    """一张图的引用理顺：shot / capture / file 正好一个。"""
    if not isinstance(v, dict):
        raise BlockError(f"{where} 的图要写成对象（shot / capture / file 三选一）")
    keys = [k for k in ("shot", "capture", "file") if v.get(k) not in (None, "")]
    if len(keys) != 1:
        raise BlockError(f"{where} 的图要写 shot / capture / file 其中一个")
    k = keys[0]
    out: dict = {}
    if k == "shot":
        try:
            out["shot"] = int(v["shot"])
        except (TypeError, ValueError):
            raise BlockError(f"{where} 的 shot 要写镜头号（数字）") from None
        if v.get("video"):
            out["video"] = _s(v["video"], 200)
    else:
        out[k] = _s(v[k], 500)
    for f in ("tag", "caption"):
        if v.get(f):
            out[f] = _s(v[f], 12 if f == "tag" else SHORT_MAX)
    if v.get("mark"):
        out["mark"] = True
    return out


LIST_DEPTH = 3  # 清单里分点最多几层（业界常见的缩进层数）


def _item(x: object, where: str, depth: int = 1) -> str | dict:
    """列表的一条：一句字，或带名字 / 原话的一条；items 是这一条下面再分的点（往里缩一层）。"""
    if isinstance(x, dict):
        out: dict = {f: _s(x[f], TEXT_MAX if f != "title" else 40) for f in ("title", "text", "quote") if _s(x.get(f))}
        if not out:
            raise BlockError(f"{where} 要写 title、text 或 quote")
        kids = x.get("items")
        if isinstance(kids, list) and kids:
            if depth >= LIST_DEPTH:
                raise BlockError(f"{where} 分点最多 {LIST_DEPTH} 层")
            out["items"] = [_item(k, f"{where} 第 {i + 1} 小点", depth + 1) for i, k in enumerate(kids[:MAX_ROWS])]
            if x.get("ordered"):
                out["ordered"] = True
        return out
    if not _s(x):
        raise BlockError(f"{where} 是空的")
    return _s(x, TEXT_MAX)


NO_NAME = "名字没认出"


class Empty(BlockError):
    """一块积木没写内容：只去掉这一块，不为它把整张卡片退回去。"""


class Full(BlockError):
    """积木放满了（MAX_BLOCKS）。"""


class _Count:
    def __init__(self) -> None:
        self.blocks = 0
        self.limit = MAX_BLOCKS
        self.images = 0
        self.empty = ""  # 第一块没写内容的积木说了什么（整张都空时照它说）

    def image(self, where: str) -> None:
        self.images += 1
        if self.images > MAX_IMAGES:
            raise BlockError(f"一张卡片最多放 {MAX_IMAGES} 张图：挑最要紧的，多的在图片组里用 max 收成 +N")


def _block(b: object, depth: int, count: _Count, where: str) -> dict:
    if not isinstance(b, dict):
        raise BlockError(f"{where} 要写成对象，带 type")
    kind = str(b.get("type") or "")
    if kind not in BLOCK_TYPES:
        raise BlockError(f"{where} 的 type 只能是 {'/'.join(BLOCK_TYPES)}")
    count.blocks += 1
    if count.blocks > count.limit:
        raise Full
    out: dict = {"type": kind}
    here = f"{where}（{kind}）"
    if kind in ("callout", "text", "heading") and not _s(b.get("text")):  # 字写在了别的栏里：拿来当内容
        alt = next((b[f] for f in ("title", "note", "value") if _s(b.get(f))), None)
        if alt is not None:
            b = {**b, "text": alt, **({"title": ""} if kind == "callout" and alt == b.get("title") else {})}
    if kind in CONTAINERS:
        if depth >= MAX_DEPTH:
            raise BlockError(f"{here} 套得太深：容器最多套 {MAX_DEPTH} 层")
        kids = b.get("blocks")
        if not isinstance(kids, list) or not kids:
            raise BlockError(f"{here} 要写 blocks（里面放的积木）")
        if kind == "columns" and len(kids) > 3:
            raise BlockError(f"{here} 并排最多 3 块，窗口窄放不下")
        out["blocks"] = [x for i, k in enumerate(kids) if (x := _kept(k, depth + 1, count, f"{here} 第 {i + 1} 块"))]
        if not out["blocks"]:
            raise Empty(f"{here} 里面的积木都是空的")
        if b.get("title"):
            out["title"] = _s(b["title"])
        if b.get("note"):
            out["note"] = _s(b["note"], 120)
        return out
    if kind == "heading":
        if not _s(b.get("text")):
            raise Empty(f"{here} 要写 text（小标题）")
        out["text"] = _s(b["text"], 40)
        return out
    if kind == "list":
        items = b.get("items")
        if not isinstance(items, list) or not items:
            raise Empty(f"{here} 要写 items（每一条）")
        out["items"] = [_item(x, f"{here} 第 {i + 1} 条") for i, x in enumerate(items[:MAX_ROWS])]
        if b.get("ordered"):
            out["ordered"] = True
        return out
    if kind == "callout":
        if not _s(b.get("text")):
            raise Empty(f"{here} 要写 text（要提醒的话）")
        tone = str(b.get("tone") or "note")
        if tone not in TONES:  # 语气写错：按一般的说明画，不为它退回
            tone = "note"
        out.update(tone=tone, text=_s(b["text"], TEXT_MAX))
        if b.get("title"):
            out["title"] = _s(b["title"], 20)
        return out
    if kind == "code":
        text = str(b.get("text") or "").strip("\n")
        if not text.strip():
            raise Empty(f"{here} 要写 text（代码）")
        out["text"] = text[:CODE_MAX]
        if b.get("lang"):
            out["lang"] = _s(b["lang"], 20)
        return out
    if kind in ("text", "quote"):
        if not _s(b.get("text")):
            raise Empty(f"{here} 要写 text")
        out["text"] = _s(b["text"], TEXT_MAX)
        if kind == "quote" and b.get("who"):
            out["who"] = _s(b["who"], 40)
    elif kind == "kv":
        pairs = [p for p in b.get("pairs") or [] if isinstance(p, list) and len(p) >= 2]
        if not pairs:
            raise Empty(f"{here} 要写 pairs（[[名字, 值], …]）")
        out["pairs"] = [[_s(p[0], 30), _s(p[1], 200)] for p in pairs[:MAX_ITEMS]]
    elif kind == "images":
        imgs = b.get("images")
        if not isinstance(imgs, list) or not imgs:
            raise Empty(f"{here} 要写 images")
        layout = str(b.get("layout") or "grid")
        if layout not in LAYOUTS:
            raise BlockError(f"{here} 的 layout 只能是 {'/'.join(LAYOUTS)}")
        if layout == "compare" and len(imgs) not in (2, 3):
            raise BlockError(f"{here} compare 是两三张并排对比")
        out["layout"] = layout
        if b.get("cols") is not None:
            try:
                out["cols"] = max(1, min(MAX_COLS, int(b["cols"])))
            except (TypeError, ValueError):
                raise BlockError(f"{here} 的 cols 写数字（1–{MAX_COLS}）") from None
        if b.get("ratio"):
            if str(b["ratio"]) not in RATIOS:
                raise BlockError(f"{here} 的 ratio 只能是 {'/'.join(RATIOS)}")
            out["ratio"] = str(b["ratio"])
        if b.get("max") is not None:
            try:
                out["max"] = max(1, int(b["max"]))
            except (TypeError, ValueError):
                raise BlockError(f"{here} 的 max 写数字") from None
        out["images"] = []
        for i, v in enumerate(imgs):
            count.image(here)
            out["images"].append(image_ref(v, f"{here} 第 {i + 1} 张"))
        if b.get("title"):
            out["title"] = _s(b["title"])
    elif kind == "page":  # 刚读的这一页：程序按结构选积木、填内容，模型只写看法
        if b.get("view") in ("thread", "table", "article", "images", "timeline"):
            out["view"] = b["view"]
        if b.get("sort") in ("page", "likes", "time"):
            out["sort"] = b["sort"]
        if b.get("top") not in (None, ""):
            try:
                out["top"] = max(1, int(b["top"]))
            except (TypeError, ValueError):
                raise BlockError(f"{here} 的 top 写数字") from None
        if b.get("seen"):
            out["seen"] = True
    elif kind == "read":  # 刚读到的那几条原样放进来（名字、字、时间、配图由程序填，模型不用一条条抄）
        for f in ("from", "to"):
            if b.get(f) not in (None, ""):
                try:
                    out[f] = max(1, int(b[f]))
                except (TypeError, ValueError):
                    raise BlockError(f"{here} 的 {f} 写第几条（数字）") from None
    elif kind == "message":
        if b.get("quote") and not b.get("text"):  # 只有引用没有正文：那句就是他自己说的（回复别人总有自己的话）
            b = {**b, "text": b["quote"]}
            b.pop("quote")
        if not (_s(b.get("text")) or b.get("images")):  # 什么也没说的一条：不放，别为它把整张卡片退回去
            count.blocks -= 1
            return {}
        out["who"] = _s(b.get("who"), 40) or NO_NAME  # 名字没认出来：照样放，写明没认出
        for f, n in (("text", TEXT_MAX), ("time", 30), ("quote", 200), ("note", 120), ("to", 40), ("likes", 12),
                     ("replies", 12)):
            if b.get(f) not in (None, "", 0):
                out[f] = _s(str(b[f]), n)
        _tidy_meta(out)
        if b.get("reply"):  # 楼中楼：挂在上一条楼主评论下面
            out["reply"] = True
        if str(b.get("avatar") or "").startswith(("https://", "http://")):
            out["avatar"] = _s(b["avatar"], 600)
        if b.get("images"):
            out["images"] = []
            for i, v in enumerate(b["images"] if isinstance(b["images"], list) else []):
                if count.images >= MAX_IMAGES:  # 图放满了：这条照样放，多的图不放（不为它退回整张卡片）
                    break
                count.image(here)
                out["images"].append(image_ref(v, f"{here} 第 {i + 1} 张"))
            if not out["images"]:
                del out["images"]
    elif kind == "table":
        rows = [r for r in b.get("rows") or [] if isinstance(r, list)]
        if not rows:
            raise Empty(f"{here} 要写 rows")
        if len(rows) > MAX_ROWS:
            raise BlockError(f"{here} 最多 {MAX_ROWS} 行：挑要紧的")
        width = max(len(r) for r in rows)
        if width > MAX_TABLE_COLS:
            raise BlockError(f"{here} 最多 {MAX_TABLE_COLS} 列")
        cells: list[list] = []
        for ri, r in enumerate(rows):
            line: list = []
            for ci, c in enumerate(r):
                if isinstance(c, dict):
                    count.image(here)
                    line.append(image_ref(c, f"{here} 第 {ri + 1} 行第 {ci + 1} 格"))
                else:
                    line.append(_s(c, 200))
            cells.append(line)
        out["rows"] = cells
        if b.get("columns"):
            head: list = []
            for ci, c in enumerate(b["columns"][:MAX_TABLE_COLS]):
                if isinstance(c, dict):
                    count.image(here)
                    head.append(image_ref(c, f"{here} 表头第 {ci + 1} 格"))
                else:
                    head.append(_s(c, 40))
            out["columns"] = head
        best = [[int(x[0]), int(x[1])] for x in b.get("best") or []
                if isinstance(x, list) and len(x) == 2 and all(isinstance(y, int) for y in x)]
        if best:
            out["best"] = best[:MAX_ROWS * MAX_TABLE_COLS]
    elif kind == "timeline":
        steps = [s for s in b.get("steps") or [] if isinstance(s, dict)]
        if not steps:
            raise Empty(f"{here} 要写 steps（每步 time / title / text，可带 image）")
        out["steps"] = []
        for i, s in enumerate(steps[:MAX_ITEMS]):
            if not _s(s.get("title")) and not _s(s.get("text")):
                raise BlockError(f"{here} 第 {i + 1} 步要写 title 或 text")
            step: dict = {f: _s(s[f], 200 if f == "text" else 40) for f in ("time", "title", "text") if s.get(f)}
            if s.get("image"):
                count.image(here)
                step["image"] = image_ref(s["image"], f"{here} 第 {i + 1} 步")
            out["steps"].append(step)
    elif kind == "stat":
        if not _s(b.get("value")):
            raise Empty(f"{here} 要写 value（那个数）")
        out["value"] = _s(b["value"], 30)
        for f in ("delta", "note", "title"):
            if b.get(f):
                out[f] = _s(b[f], SHORT_MAX)
    elif kind == "bars":
        bars: list[dict] = []
        for x in b.get("bars") or []:
            if not isinstance(x, dict) or not _s(x.get("label")):
                continue
            try:
                v = float(x.get("value"))  # type: ignore[arg-type]  # 不是数字由 except 接住
            except (TypeError, ValueError):
                raise BlockError(f"{here} 每条的 value 要写数字") from None
            bars.append({"label": _s(x["label"], 30), "value": v, **({"text": _s(x["text"], 30)} if x.get("text") else {})})
        if not bars:
            raise Empty(f"{here} 要写 bars（每条 label + value）")
        if any(x["value"] < 0 for x in bars):
            raise BlockError(f"{here} 条形图的 value 不能是负数")
        out["bars"] = bars[:MAX_ITEMS]
        if b.get("title"):
            out["title"] = _s(b["title"])
    elif kind == "link":
        url = _s(b.get("url"), 1000)
        if not url.startswith(("http://", "https://")):
            raise BlockError(f"{here} 的 url 要写完整网址（http 开头）")
        out["url"] = url
        for f in ("title", "text"):
            if b.get(f):
                out[f] = _s(b[f], 200)
    return out


def _kept(b: object, depth: int, count: _Count, where: str) -> dict:
    """一块积木理顺；没写内容的（Empty）去掉，回 {}。"""
    before = count.blocks
    try:
        return _block(b, depth, count, where)
    except Empty as e:
        count.blocks = before
        count.empty = count.empty or str(e)
        return {}


def check(blocks: object, extra: int = 0) -> list[dict]:
    """把模型写的积木理顺；不对就抛 BlockError，说清哪一块、怎么改。
    extra：程序替模型放进来的块数（read 积木换成的一条条消息），不占模型能写的那些。"""
    if not isinstance(blocks, list) or not blocks:
        raise BlockError("show kind=blocks 要写 blocks（一组积木）")
    count = _Count()
    count.limit = MAX_BLOCKS + max(0, extra)
    out: list[dict] = []
    for i, b in enumerate(blocks):
        try:
            got = _kept(b, 0, count, f"第 {i + 1} 块")
        except Full:  # 放满了：前面的照样给，最后说还有几条没放下（不为超了几块把整张卡片退回去）
            out.append({"type": "text", "text": f"还有 {len(blocks) - i} 条没放下"})
            break
        if got:
            out.append(got)
    if not out:
        raise BlockError(count.empty or "show kind=blocks 的积木都是空的：每块写上内容")
    return out


def image_refs(blocks: list[dict]) -> list[dict]:
    """按出现的顺序列出所有图的引用（就是这些 dict 本身，执行的一侧原地换成图的编号）。"""
    out: list[dict] = []

    def walk(b: dict) -> None:
        out.extend(b.get("images") or [])
        for r in [*(b.get("columns") or [])] + [c for row in b.get("rows") or [] for c in row]:
            if isinstance(r, dict):
                out.append(r)
        out.extend(s["image"] for s in b.get("steps") or [] if s.get("image"))
        for k in b.get("blocks") or []:
            walk(k)
    for b in blocks:
        walk(b)
    return out
