"""技能（Agent Skills）：一类软件一个，一个程序一个，下层继承上层。每个技能一个文件夹，里面一份 SKILL.md。

格式照 Agent Skills 标准：开头 YAML 写 name（小写英文加连字符，和文件夹同名）、description（是什么、什么时候用）、
allowed-tools（这一类能用的工具，空格分开）；标准以外的放进 metadata：title（中文名）、extends（继承谁）、
aliases / keywords（怎么认出来）、dimensions（六个维度上的默认位置）。
用到才给模型：先是大类，再是小类（可以好几层：游戏 → 益智解谜 → 扫雷），最后是具体程序，越往下越细，只补充不推翻。
文件夹都平放在 skills/ 下，层级只看 extends。工具和维度往下继承，下层可以改维度。最底下的通用层是 engine/prompts 里的提示词。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).parent / "skills"
MAX_ENTRIES = 3  # 一次最多几个具体程序
GENERAL = "general"  # 最底层：engine/prompts 里的通用提示词，不在这里


@dataclass(frozen=True)
class Skill:
    key: str  # name：小写英文，和文件夹同名
    name: str  # metadata.title：给人和模型看的中文名
    body: str
    aliases: tuple[str, ...] = ()  # 具体程序：用户怎么叫它
    keywords: tuple[str, ...] = ()  # 大类：看到这些字就是这一类
    extends: str = GENERAL
    description: str = ""
    dimensions: dict = field(default_factory=dict)
    tools: tuple[str, ...] = ()
    lesson_fields: tuple[str, ...] = ()  # 大类：经验要按哪几项记（游戏：操作方式、规则、常犯的错……）
    read: dict = field(default_factory=dict)  # 读长内容时这个平台的说法（种类 → 词）：replies / more / full_text / end / wall

    @property
    def display(self) -> str:  # 旧名字
        return self.name

    @property
    def group(self) -> bool:
        """大类、小类（没有 aliases）；有 aliases 的是具体程序。"""
        return not self.aliases

    def text(self) -> str:
        """给模型看的一段：名字 + 维度 + 正文。"""
        dims = "，".join(f"{k}：{v}" for k, v in self.dimensions.items())
        return f"【{self.name}】" + (f"（{dims}）" if dims else "") + f"\n{self.body}"


def _read(path: Path) -> Skill:
    _, head, body = path.read_text(encoding="utf-8").split("---", 2)
    front = yaml.safe_load(head) or {}
    meta = front.get("metadata") or {}
    return Skill(str(front["name"]), str(meta.get("title") or front["name"]), body.strip(),
                 aliases=tuple(str(a) for a in meta.get("aliases") or ()),
                 keywords=tuple(str(a) for a in meta.get("keywords") or ()),
                 extends=str(meta.get("extends") or GENERAL), description=str(front.get("description") or ""),
                 dimensions=dict(meta.get("dimensions") or {}), tools=tuple(str(front.get("allowed-tools") or "").split()),
                 lesson_fields=tuple(str(a) for a in meta.get("lesson-fields") or ()),
                 read={str(k): [str(w) for w in v or ()] for k, v in (meta.get("read") or {}).items()})


@dataclass(frozen=True)
class Layers:
    """这一步用到的技能，从上到下：大类在前，具体程序在后。"""

    entries: tuple[Skill, ...] = ()

    @property
    def tools(self) -> tuple[str, ...]:
        seen: dict[str, None] = {}
        for e in self.entries:
            seen.update(dict.fromkeys(e.tools))
        return tuple(seen)

    def texts(self) -> tuple[str, ...]:
        return tuple(e.text() for e in self.entries)

    @property
    def dims(self) -> dict[str, dict]:
        """每一层实际的维度：上层的往下继承，下层写了就用下层的。"""
        out: dict[str, dict] = {}
        for e in self.entries:
            out[e.key] = {**out.get(e.extends, {}), **e.dimensions}
        return out

    @property
    def tolerant(self) -> bool:
        """这一类错了能重来（游戏、小工具）：少想，快速决定。有一类（最细的那层）不是，就照常想。"""
        groups = [e for e in self.entries if e.group]
        parents = {e.extends for e in groups}
        deepest = [e for e in groups if e.key not in parents]
        dims = self.dims
        return bool(deepest) and all(str(dims[e.key].get("出错代价", "")).startswith("能重来") for e in deepest)

    @property
    def turn_based(self) -> bool:
        """最细的那层不赶时间（回合制、轮流、可以慢慢想）：错了能重来也照常想。
        数独、华容道、井字棋不想就下：一步顾不上对方的威胁、来回撤步，想得太久的回答还会被掐断。"""
        groups = [e for e in self.entries if e.group]
        parents = {e.extends for e in groups}
        dims = self.dims
        return any(re.search(r"回合|轮流|慢慢", str(dims[e.key].get("实时性", "")))
                   for e in groups if e.key not in parents)


class SkillStore:
    def __init__(self, root: Path = ROOT) -> None:
        skills = [_read(p) for p in sorted(root.glob("*/SKILL.md"))]
        groups = {s.key: s for s in skills if s.group}
        # 大类在前，小类按层级往下排（游戏、游戏 › 益智解谜 …）
        self.categories = dict(sorted(groups.items(), key=lambda kv: (self._root_of(groups, kv[0]),
                                                                      self._depth(groups, kv[0]), kv[0])))
        self.apps = [s for s in skills if not s.group]

    @staticmethod
    def _depth(groups: dict, key: str) -> int:
        n = 0
        while key in groups and groups[key].extends != GENERAL and n < 10:
            key, n = groups[key].extends, n + 1
        return n

    @staticmethod
    def _root_of(groups: dict, key: str) -> str:
        n = 0
        while key in groups and groups[key].extends != GENERAL and n < 10:
            key, n = groups[key].extends, n + 1
        return key

    def chain(self, key: str) -> list[Skill]:
        """从最上面的大类到这一类（含）：一层一层。"""
        out: list[Skill] = []
        while key in self.categories and len(out) < 10:
            out.insert(0, self.categories[key])
            key = self.categories[key].extends
        return out

    def read_words(self, where: str) -> dict[str, list[str]]:
        """在这里（程序名、网址）读长内容时的说法：认得出的程序技能里写的加上它所属各层的（大类在前），同一种合在一起。"""
        out: dict[str, list[str]] = {}
        for skill in self.layers(where).entries:
            for kind, words in skill.read.items():
                out.setdefault(kind, []).extend(w for w in words if w not in out.get(kind, []))
        return out

    def title_of(self, key: str) -> str:
        """「游戏 › 益智解谜」：给人看的完整归类名。"""
        return " › ".join(c.name for c in self.chain(key))

    @property
    def tops(self) -> dict[str, Skill]:
        """最上面的大类（直接继承通用层）。"""
        return {k: c for k, c in self.categories.items() if c.extends == GENERAL}

    @property
    def entries(self) -> list[Skill]:
        return [*self.categories.values(), *self.apps]

    def catalog(self) -> tuple[tuple[str, str, str, tuple[str, ...]], ...]:
        """技能目录（渐进加载）：每项（英文名, 中文名, 管什么, 它给的工具），模型看了自己决定 use_skill 哪项。"""
        out = []
        for e in self.entries:
            title = self.title_of(e.key) if e.group else e.name
            desc = e.description.removeprefix(f"{e.name}：").removeprefix(f"{e.name}（")
            out.append((e.key, title, desc, tuple(e.tools)))
        return tuple(out)

    def match(self, text: str) -> tuple[Skill, ...]:
        """这句话和已做的步骤里提到了哪些程序。"""
        low = text.casefold()
        return tuple(e for e in self.apps if any(a.casefold() in low for a in e.aliases))[:MAX_ENTRIES]

    def category_of(self, name: str) -> Skill | None:
        """没有自己技能的程序属于哪一类：看名字里有没有这一类的关键词，认得出就归到最细的那一层。
        认不出来就没有，只用通用层。"""
        low = name.casefold()
        best = None
        for c in self.categories.values():
            hits = sum(len(k) for k in c.keywords if k.casefold() in low)
            if hits:
                rank = (self._depth(self.categories, c.key), hits)
                if best is None or rank > best[0]:
                    best = (rank, c)
        return best[1] if best else None

    def unknown(self, programs: tuple[str, ...]) -> list[str]:
        """没有自己的技能、名字里也认不出是哪一类的程序：要问模型一次。"""
        known = {a.casefold() for app in self.apps for a in app.aliases}
        return [p for p in programs if p.casefold() not in known and not any(a in p.casefold() for a in known)
                and self.category_of(p) is None]

    def layers(self, text: str, programs: tuple[str, ...] = (), classes: dict[str, str] | None = None,
               also: tuple[str, ...] = ()) -> Layers:
        """text：任务和已做的步骤；programs：打开过的程序名；classes：问过模型、存下来的「程序 → 大类」；
        also：不管这句话说了什么都要带上的技能（大类或程序）（比如只发来一个链接：视频帮手也能拿它做事）。返回从上到下的技能。"""
        apps = list(self.match(" ".join([text, *programs])))
        apps += [a for a in self.apps if a.key in also and a not in apps]
        cats: dict[str, Skill] = {}

        def add(key: str) -> None:  # 连上面几层一起：从最稳定的往下排，模型服务的前缀缓存才命中
            for c in self.chain(key):
                cats.setdefault(c.key, c)

        for app in apps:
            add(app.extends)
        for key in also:
            if key in self.categories:
                add(key)
        known = {a.casefold() for app in apps for a in app.aliases}
        for name in programs:
            if name.casefold() in known:
                continue
            # 存下的归类（用户改过的）优先，其次看名字，最后看这句话
            c = self.categories.get((classes or {}).get(name, "")) or self.category_of(name) or self.category_of(text)
            if c:
                add(c.key)
        if not programs and (c := self.category_of(text)):  # 还没打开程序：这句话说的那一类也算上（视频链接里带着网站名）
            add(c.key)
        ordered = sorted(cats.values(), key=lambda c: (self._root_of(self.categories, c.key),
                                                       self._depth(self.categories, c.key)))
        return Layers((*ordered, *apps))


def tree(root: Path = ROOT, detail: bool = False) -> tuple[str, list[str]]:
    """技能的层级，画成一棵树（按 extends 连起来；文件夹本身是平的）。返回（树, 问题）：
    问题是 extends 指向不存在的技能、或者绕成了圈。"""
    skills = {s.key: s for s in (_read(p) for p in sorted(root.glob("*/SKILL.md")))}
    problems: list[str] = []
    children: dict[str, list[Skill]] = {}
    for s in skills.values():
        if s.extends != GENERAL and s.extends not in skills:
            problems.append(f"{s.key}：extends 写的是「{s.extends}」，没有这个技能")
            continue
        children.setdefault(s.extends, []).append(s)
    for s in skills.values():  # 往上找，回到自己就是绕圈了
        at, seen = s.extends, {s.key}
        while at in skills:
            if at in seen:
                problems.append(f"{s.key}：extends 绕成了圈（{' → '.join([*seen, at])}）")
                break
            seen.add(at)
            at = skills[at].extends

    def label(s: Skill) -> str:
        out = f"{s.name}（{s.key}）"
        if detail:
            extra = [f"工具：{' '.join(s.tools)}" if s.tools else "", f"认名字：{'、'.join(s.aliases)}" if s.aliases else ""]
            out += "".join(f"  [{x}]" for x in extra if x)
        return out

    lines = ["通用（engine/prompts）"]

    def walk(key: str, pad: str, depth: int) -> None:
        kids = sorted(children.get(key, []), key=lambda s: (not s.group, s.key))
        for i, s in enumerate(kids):
            last = i == len(kids) - 1
            lines.append(f"{pad}{'└ ' if last else '├ '}{label(s)}")
            if depth < 10:
                walk(s.key, pad + ("  " if last else "│ "), depth + 1)

    walk(GENERAL, "", 0)
    return "\n".join(lines), problems
