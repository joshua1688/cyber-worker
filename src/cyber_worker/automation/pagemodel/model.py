"""页面模型：结构树（画面）+ 每个节点绑好的数据（抓包）+ 每项数据的来源。字段名对齐 schema.org。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

# 内部字段 → schema.org 属性（出页面模型、导出时用）
SCHEMA = {"who": "author.name", "avatar": "author.image", "text": "text", "title": "headline", "at": "dateCreated",
          "likes": "interactionStatistic.LikeAction", "replies": "commentCount", "parent": "parentItem",
          "url": "url", "image": "image", "price": "offers.price", "duration": "duration", "time": "dateCreatedText"}
TYPES = {"comment": "Comment", "post": "SocialMediaPosting", "article": "Article", "video": "VideoObject",
         "product": "Product", "user": "Person", "message": "Message"}
SOURCES = ("data", "screen", "both")


@dataclass
class Value:
    v: object
    source: str            # 这项数据从哪来。data：只有抓包里有；screen：只有画面上有；both：两边对上了
    path: str = ""         # 抓包里的来源（JSON Path）


@dataclass
class Node:
    role: str                              # item：一条（评论、帖子、商品、文章段落）
    kind: str = ""                         # comment / post / article / …（records 的内容类型）
    order: int = 0                         # 阅读顺序（画面上的先后；没显示的排在最后）
    depth: int = 0                         # 层级：0 = 顶层，1 = 楼中楼
    parent: int | None = None              # 上级节点的序号
    seen: bool = True                      # 画面上看到了没有（没滚到、折叠里的是 False）
    data: dict[str, Value] = field(default_factory=dict)
    id: str = ""                           # 抓包里的编号（对上了才有）

    def get(self, name: str, default: object = "") -> object:
        val = self.data.get(name)
        return default if val is None or val.v in (None, "") else val.v


@dataclass
class PageModel:
    url: str
    site: str = ""
    title: str = ""
    kind: str = ""                         # 主要内容类型（条数最多的）
    nodes: list[Node] = field(default_factory=list)
    bound: dict[str, str] = field(default_factory=dict)  # 学到的绑定：列表路径 → 内容类型（包装器）

    def items(self, seen_only: bool = False) -> list[Node]:
        return [n for n in self.nodes if n.role == "item" and (n.seen or not seen_only)]

    def to_dict(self) -> dict:
        return asdict(self)

    def schema_org(self) -> list[dict]:
        """导出：每条一个 schema.org 对象（JSON-LD 风格）。"""
        out = []
        for n in self.items():
            obj: dict = {"@type": TYPES.get(n.kind, "CreativeWork")}
            for k, val in n.data.items():
                if k == "parent" or val.v in (None, ""):
                    continue
                obj[SCHEMA.get(k, k)] = val.v
            if n.parent is not None:
                obj["parentItem"] = {"@id": f"#{n.parent}"}
            obj["@id"] = f"#{n.order}"
            out.append(obj)
        return out
