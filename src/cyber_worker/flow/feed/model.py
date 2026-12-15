"""页面快照和一条记录的格式。

快照 = 控件树连容器一起读成的扁平节点表（角色、字、框、父节点），和平台无关：控件路、截图路都能产出，
抽取只吃快照，所以能离线测、能存成考题。记录字段照 ActivityStreams 的 Note 取名。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

Rect = tuple[float, float, float, float]  # x, y, 宽, 高（点，屏幕坐标）

TEXT = "text"
IMAGE = "image"
LINK = "link"
BUTTON = "button"
INPUT = "input"
BOX = "box"  # 容器（分组、列表、单元格……）
KINDS = (TEXT, IMAGE, LINK, BUTTON, INPUT, BOX)


@dataclass
class Node:
    id: int
    parent: int  # -1 = 根
    kind: str  # KINDS 之一
    role: str  # 平台原来的角色名（AXStaticText……），只用来对比结构
    text: str
    rect: Rect | None
    url: str = ""  # 链接 / 图片的地址
    depth: int = 0

    @property
    def square(self) -> bool:
        """方形（头像多是方的或圆的）。"""
        return self.rect is not None and self.rect[2] > 0 and 0.8 <= self.rect[3] / self.rect[2] <= 1.25


@dataclass
class Snapshot:
    nodes: list[Node]
    view: Rect | None = None  # 要读的那块（滚动区）在屏上的范围
    source: str = ""  # 程序 / 网址
    shot: str = ""  # 同一时刻的截图文件名（和快照放一起）
    scale: float = 1.0  # 截图像素 / 点

    def children(self) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {}
        for n in self.nodes:
            out.setdefault(n.parent, []).append(n.id)
        return out

    def dump(self, path: Path) -> None:
        data = {"view": self.view, "source": self.source, "shot": self.shot, "scale": self.scale,
                "nodes": [[n.id, n.parent, n.kind, n.role, n.text, n.rect, n.url, n.depth] for n in self.nodes]}
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Snapshot:
        data = json.loads(path.read_text(encoding="utf-8"))
        nodes = [Node(i, p, k, r, t, tuple(rect) if rect else None, u, d)
                 for i, p, k, r, t, rect, u, d in data["nodes"]]
        view = tuple(data["view"]) if data.get("view") else None
        return cls(nodes, view, data.get("source", ""), data.get("shot", ""), data.get("scale", 1.0))


@dataclass
class Record:
    who: str = ""
    text: str = ""
    time: str = ""  # 页面上写的
    at: str = ""  # 换算成的具体时间（ISO），换算不了空着
    avatar: Rect | None = None
    face: str = ""  # 头像长相指纹（16 位十六进制），没截图空着
    badges: list[str] = field(default_factory=list)
    media: list[Rect] = field(default_factory=list)
    quote: str = ""
    reply_to: str = ""  # 回复谁（名字）
    parent: int | None = None  # 楼中楼：挂在第几条下面（同一次读的序号）
    likes: str = ""
    replies: int | None = None
    side: str = ""  # 聊天：left / right
    box: Rect | None = None
    sure: float = 1.0
    nodes: list[int] = field(default_factory=list)  # 这条用到的快照节点（控件编号对回去用）

    def line(self) -> str:
        """给模型看的一行：谁（几点）：正文 [N 赞 · M 回复]。"""
        head = self.who or "（没写名字）"
        if self.reply_to:
            head += f" 回复 {self.reply_to}"
        meta = [x for x in (f"{self.likes} 赞" if self.likes else "", f"{self.replies} 条回复" if self.replies else "") if x]
        when = f"（{self.time}）" if self.time else ""
        pics = f" [配图 {len(self.media)} 张]" if self.media else ""
        return f"{head}{when}：{self.text}{pics}" + (f"  [{' · '.join(meta)}]" if meta else "")

    def plain(self) -> dict:
        d = asdict(self)
        d.pop("nodes")
        return d
