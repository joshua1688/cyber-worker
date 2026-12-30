"""只看得到眼前的画面（第一人称迷宫、地牢）：程序替模型连着走，替模型记地图。

模型只做大决定（去拿钥匙、走左边那条、回头），一格一格怎么按由这里做：
- `steps_until`：一直按同一个键，每按一下看一眼画面，看到岔路、前面被挡、出现新东西 / 新提示就停。
- `Map`：从画面上的朝向（「面朝东」）和按键推出自己在哪，记下去过的格子、死路、还没走过的路口。

画面上的字怎么读（都是常见说法，不是某一个程序的）：
- 朝向：「面朝东」「朝向北」；没有朝向的画面不记地图。
- 四周：「前方：墙」「左边：通路」「右边：…」；带「墙 / 挡 / 锁 …」的算走不通。
- 数字变了（已走 6 步 → 7 步、计时）不算画面变了。
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field

HEADS = "北东南西"
MOVE = {0: (0, -1), 1: (1, 0), 2: (0, 1), 3: (-1, 0)}  # x 往东变大，y 往南变大
_COMPASS = re.compile(r"(?:面朝|朝向|面向|方向[：:]?)\s*([东南西北])")
_SIDE = re.compile(r"(前方|前面|左边|左侧|右边|右侧|后面|后方)[：:]\s*([^\s，。；;,]+)")
_SIDE_TURN = {"前方": 0, "前面": 0, "右边": 1, "右侧": 1, "后面": 2, "后方": 2, "左边": 3, "左侧": 3}
_CLOSED = re.compile(r"墙|挡|堵|锁|关着|走不了|不能走|过不去|撞")
FORWARD = {"up", "arrowup", "w"}
TURNS = {"left": 3, "arrowleft": 3, "a": 3, "right": 1, "arrowright": 1, "d": 1}
MAX_WALK = 12  # 一次最多连按几下


def norm(texts) -> tuple[str, ...]:
    """数字换成 #：步数、计时变了不算画面变了。"""
    return tuple(re.sub(r"\d+", "#", t) for t in texts)


def heading(texts) -> int | None:
    for t in texts:
        m = _COMPASS.search(t)
        if m:
            return HEADS.index(m.group(1))
    return None


def sides(texts) -> dict[int, str]:
    """四周：相对朝向（0 前 1 右 2 后 3 左）→ 画面上写的（墙、通路、钥匙…）。"""
    out: dict[int, str] = {}
    for t in texts:
        for name, what in _SIDE.findall(t):
            out.setdefault(_SIDE_TURN[name], what)
    return out


def is_open(what: str) -> bool:
    return not _CLOSED.search(what)


def blocked_note(before, after) -> bool:
    """按了以后冒出「撞墙了」「门锁着」这类话：没走过去。"""
    old = set(norm(before))
    return any(_CLOSED.search(t) and t not in old for t in norm(after) if not _SIDE.search(t))


def news(before, after) -> list[str]:
    """按了以后多出来的话（不算四周和朝向那一行）：捡到东西、门开了、状态变了。"""
    old = set(norm(before))
    return [t for t, n in zip(after, norm(after)) if n not in old and not _SIDE.search(t) and not _COMPASS.search(t)]


def worth_stopping(before, after) -> str:
    """连着走时，这一下以后该不该停下来让模型决定：返回原因，不用停返回空。"""
    if list(after) == list(before):
        return "画面没有变化，走不动了"
    around = sides(after)
    if around:
        if 0 in around and not is_open(around[0]):
            return f"前面是{around[0]}"
        side = [f"{'右边' if k == 1 else '左边'}{v}" for k, v in sorted(around.items()) if k in (1, 3) and is_open(v)]
        if side:
            return "、".join(side)
        if 0 in around and around[0] not in ("通路", "路", "空地", "走廊"):
            return f"前面是{around[0]}"
    elif norm(after) != norm(before):  # 读不出四周：画面一变就停
        return "画面变了"
    new = news(before, after)
    return f"出现「{'；'.join(new)[:60]}」" if new else ""


@dataclass
class Map:
    """自己在哪、去过哪：起点当 (0,0)。只在画面上有朝向时才记。"""

    pos: tuple[int, int] = (0, 0)
    head: int | None = None
    opens: dict[tuple[int, int], dict[int, bool]] = field(default_factory=dict)  # 格子 → 绝对方向 → 通不通
    visited: list[tuple[int, int]] = field(default_factory=list)
    links: dict[tuple[int, int], set[tuple[int, int]]] = field(default_factory=dict)
    seen: dict[tuple[int, int], str] = field(default_factory=dict)  # 格子 → 那里看到的东西（钥匙、门）

    @property
    def on(self) -> bool:
        return self.head is not None

    def look(self, texts) -> None:
        h = heading(texts)
        if h is None:
            return
        self.head = h
        if self.pos not in self.visited:
            self.visited.append(self.pos)
        cell = self.opens.setdefault(self.pos, {})
        for rel, what in sides(texts).items():
            way = (h + rel) % 4
            cell[way] = is_open(what)
            if what not in ("墙", "通路", "路"):
                dx, dy = MOVE[way]
                self.seen[(self.pos[0] + dx, self.pos[1] + dy)] = what

    def pressed(self, key: str, before, after) -> None:
        """按了一下：前进且真走过去了就挪一格；转向看画面上的新朝向。"""
        if heading(before) is None and heading(after) is None:
            return
        if self.head is None:
            self.look(before)
        k = key.strip().casefold()
        if k in FORWARD and self.head is not None:
            ahead = self.opens.get(self.pos, {}).get(self.head)
            went = list(after) != list(before) and ahead is not False and not blocked_note(before, after)
            if went:
                dx, dy = MOVE[self.head]
                nxt = (self.pos[0] + dx, self.pos[1] + dy)
                self.links.setdefault(self.pos, set()).add(nxt)
                self.links.setdefault(nxt, set()).add(self.pos)
                self.opens.setdefault(nxt, {})[(self.head + 2) % 4] = True  # 来的路
                self.pos = nxt
            else:
                self.opens.setdefault(self.pos, {})[self.head] = False
        self.look(after)

    def dead_ends(self) -> list[tuple[int, int]]:
        return [p for p in self.visited if p != (0, 0) and len(self.opens.get(p, {})) >= 3
                and sum(self.opens[p].values()) <= 1]

    def frontier(self) -> list[tuple[tuple[int, int], int]]:
        """去过的格子里，还有没走过的路：（格子, 方向）。"""
        out = []
        for p in self.visited:
            for way, ok in sorted(self.opens.get(p, {}).items()):
                dx, dy = MOVE[way]
                if ok and (p[0] + dx, p[1] + dy) not in self.visited:
                    out.append((p, way))
        return out

    def path(self, to: tuple[int, int]) -> list[tuple[int, int]] | None:
        """只走去过的格子，到 to 的最短路（不含起点）。"""
        prev: dict[tuple[int, int], tuple[int, int] | None] = {self.pos: None}
        queue = deque([self.pos])
        while queue:
            at = queue.popleft()
            if at == to:
                out = []
                while prev[at] is not None:
                    out.append(at)
                    at = prev[at]
                return out[::-1]
            for nxt in self.links.get(at, ()):
                if nxt not in prev:
                    prev[nxt] = at
                    queue.append(nxt)
        return None

    def summary(self) -> str:
        if not self.on:
            return ""
        def cell(p: tuple[int, int]) -> str:
            return f"({p[0]},{p[1]})"
        near = sorted(self.frontier(), key=lambda f: len(self.path(f[0]) or ()) if f[0] != self.pos else 0)
        open_ways = "、".join(f"{cell(p)}往{HEADS[w]}" for p, w in near[:6]) or "没有了"
        dead = "、".join(cell(p) for p in self.dead_ends()[-6:]) or "还没有"
        # 被挡住的（门、栅栏…）全列出来，不和别的挤：拿到东西、拉了机关以后，它们是「还没走过的路」里看不到的去处
        shut = [(p, w) for p, w in self.seen.items() if not is_open(w)]
        things = "、".join(f"{cell(p)}{w}" for p, w in [x for x in self.seen.items() if is_open(x[1])][-4:])
        blocked = "、".join(f"{cell(p)}{w}" for p, w in shut[-6:])
        return (f"自己的地图（程序记的，起点 (0,0)，x 往东变大、y 往南变大）：现在在 {cell(self.pos)} 面朝{HEADS[self.head]}；"
                f"去过 {len(self.visited)} 格；死路：{dead}；还没走过的路：{open_ways}"
                + (f"；看到过：{things}" if things else "")
                + (f"；被挡住过的：{blocked}（拿到新东西、拉了机关以后，回去用 to 写它的名字再看一次）" if blocked else "")
                + "。去没走过的路用 walk：to 写那一格、dir 写方向（如 to \"2,3\"、dir \"北\"），程序会自己转向；"
                "去看到过的东西跟前用 to 写它的名字（如 to \"钥匙\"、to \"出口的门\"）；不要再进死路")


def keys_to_thing(m: Map, name: str) -> tuple[list[str], tuple[int, int]] | None:
    """走到看到过的东西（钥匙、门、出口）跟前，转过去，再进去一格：（按键, 那一格）。没见过 / 走不到返回 None。"""
    word = name.strip()
    hits = [p for p, what in reversed(list(m.seen.items())) if word and (word in what or what.startswith(word[:2]))]
    for goal in hits:
        for way, (dx, dy) in MOVE.items():
            beside = (goal[0] - dx, goal[1] - dy)
            if beside not in m.visited:
                continue
            route = keys_to(m, beside) if beside != m.pos else []
            if route is None:
                continue
            head = m.head
            for k in route:
                head = (head + TURNS.get(k.casefold(), 0)) % 4
            return [*route, *turn_keys(head, way), "Up"], goal
    return None


def turn_keys(head: int, way: int) -> list[str]:
    """从朝 head 转到朝 way 要按的键。"""
    return {0: [], 1: ["Right"], 2: ["Right", "Right"], 3: ["Left"]}[(way - head) % 4]


def keys_to(m: Map, to: tuple[int, int]) -> list[str] | None:
    """沿去过的路走到 to：先转到要走的方向（Left / Right），再按 Up。走不到返回 None。"""
    route = m.path(to)
    if route is None or m.head is None:
        return None
    keys: list[str] = []
    head, at = m.head, m.pos
    for nxt in route:
        way = next(w for w, (dx, dy) in MOVE.items() if (at[0] + dx, at[1] + dy) == nxt)
        keys += [*turn_keys(head, way), "Up"]
        head, at = way, nxt
    return keys
