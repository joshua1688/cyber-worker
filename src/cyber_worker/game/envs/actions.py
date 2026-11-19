"""输入动作映射（input action mapping）：语义动作（Action）→ 键位绑定（Binding）→ 动作映射表（ActionMap）→ 输入事件。

与 Unity Input System / Unreal Enhanced Input / Steam Input 同一模型：策略只产出语义动作，
每个游戏一张 ActionMap（可按上下文分 scheme，如 gameplay / menu），编译成与设备无关的输入事件序列，
由环境（WindowEnv）交给具体后端发送。输入序列（motion input，如 ↓ ↘ → + P）也是一种绑定。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path


class Kind(StrEnum):
    BUTTON = "button"        # 离散按钮：按下 / 按住 / 连按
    AXIS2D = "axis2d"        # 二维方向（移动、视角、瞄准）
    POINTER = "pointer"      # 屏幕坐标（点地面、点目标）


# 标准动作词表（参照通用手柄布局的语义）；游戏可以只支持其中一部分，也可以扩展 skill_n
STANDARD: dict[str, Kind] = {
    "move": Kind.AXIS2D, "look": Kind.AXIS2D, "aim": Kind.AXIS2D,
    "jump": Kind.BUTTON, "attack": Kind.BUTTON, "interact": Kind.BUTTON,
    "crouch": Kind.BUTTON, "sprint": Kind.BUTTON, "dodge": Kind.BUTTON,
    "inventory": Kind.BUTTON, "menu": Kind.BUTTON, "confirm": Kind.BUTTON, "cancel": Kind.BUTTON,
    "restart": Kind.BUTTON,
    "point_at": Kind.POINTER,
}
SKILL_PREFIX = "skill_"      # skill_1 … skill_n：技能、大招、副武器
DIRECTIONS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0),
              "up_left": (-1, -1), "up_right": (1, -1), "down_left": (-1, 1), "down_right": (1, 1)}


def kind_of(name: str) -> Kind:
    if name.startswith(SKILL_PREFIX):
        return Kind.BUTTON
    if name not in STANDARD:
        raise KeyError(f"unknown action: {name}")
    return STANDARD[name]


@dataclass(frozen=True)
class Action:
    """策略输出的一个语义动作。
    value：AXIS2D 为方向名（DIRECTIONS），POINTER 为 (x, y)，BUTTON 为 None。
    hold：按住秒数（0 = 点按）；repeat：连按次数。"""
    name: str
    value: str | tuple | None = None
    hold: float = 0.0
    repeat: int = 1

    def __post_init__(self):
        k = kind_of(self.name)
        if k is Kind.AXIS2D and self.value not in DIRECTIONS:
            raise ValueError(f"{self.name} needs a direction, got {self.value!r}")
        if k is Kind.POINTER and not (isinstance(self.value, tuple) and len(self.value) == 2):
            raise ValueError(f"{self.name} needs (x, y), got {self.value!r}")


@dataclass(frozen=True)
class Input:
    """与设备无关的输入事件。device: key / mouse；op: down / up / move；at: 相对开始的秒数。"""
    device: str
    op: str
    code: str | tuple
    at: float


@dataclass
class Binding:
    """一个动作（或一个方向）的绑定。
    keys：同时按下的一组键（组合键）；sequence：依次按下的键组（输入序列 / motion input），step 为每组间隔秒数。"""
    keys: list[str] = field(default_factory=list)
    sequence: list[list[str]] = field(default_factory=list)
    step: float = 0.05
    mouse: str | None = None          # left / right / middle

    def compile(self, hold: float, start: float) -> tuple[list[Input], float]:
        out, t = [], start
        groups = self.sequence or ([self.keys] if self.keys else [])
        for i, group in enumerate(groups):
            last = i == len(groups) - 1
            press = hold if last else 0.0
            out += [Input("key", "down", k, t) for k in group]
            out += [Input("key", "up", k, t + max(press, 0.03)) for k in reversed(group)]
            t += max(press, 0.03) + (0 if last else self.step)
        if self.mouse:
            out += [Input("mouse", "down", self.mouse, t), Input("mouse", "up", self.mouse, t + max(hold, 0.03))]
            t += max(hold, 0.03)
        return out, t


@dataclass
class ActionMap:
    """一个游戏的动作映射表。bindings 的键：按钮动作名，或「轴动作.方向」（move.up）。
    provenance 记录每条绑定的来源（user > observed > model > default），冲突时高者优先。"""
    game: str
    scheme: str = "gameplay"
    bindings: dict[str, Binding] = field(default_factory=dict)
    provenance: dict[str, str] = field(default_factory=dict)

    RANK = {"user": 3, "observed": 2, "model": 1, "default": 0}

    def bind(self, slot: str, binding: Binding, source: str = "default") -> bool:
        """写入绑定；来源等级低于已有绑定时不覆盖。返回是否写入。"""
        if self.RANK.get(self.provenance.get(slot, ""), -1) > self.RANK[source]:
            return False
        self.bindings[slot], self.provenance[slot] = binding, source
        return True

    def supports(self, name: str) -> bool:
        return name in self.bindings or any(s.startswith(name + ".") for s in self.bindings)

    def slot(self, a: Action) -> str:
        return f"{a.name}.{a.value}" if kind_of(a.name) is Kind.AXIS2D else a.name

    def compile(self, a: Action) -> list[Input]:
        """语义动作 → 输入事件。斜向在没有专门绑定时由两个正向绑定合成。指针动作带坐标移动。"""
        if kind_of(a.name) is Kind.POINTER:
            b = self.bindings.get(a.name, Binding(mouse="left"))
            ev, _ = b.compile(a.hold, 0.0)
            return [Input("mouse", "move", a.value, 0.0)] + ev
        b = self.bindings.get(self.slot(a))
        if b is None and kind_of(a.name) is Kind.AXIS2D and "_" in str(a.value):
            parts = [self.bindings.get(f"{a.name}.{p}") for p in str(a.value).split("_")]
            if all(parts):
                b = Binding(keys=[k for p in parts for k in p.keys])
        if b is None:
            raise KeyError(f"{self.game}: no binding for {self.slot(a)}")
        out, t = [], 0.0
        for _ in range(max(1, a.repeat)):
            ev, t = b.compile(a.hold, t)
            out += ev
            t += 0.03
        return out

    # ---- 持久化：user_data/game/knowledge/<游戏>.bindings.json ----
    def to_json(self) -> dict:
        return {"game": self.game, "scheme": self.scheme, "provenance": self.provenance,
                "bindings": {k: asdict(v) for k, v in self.bindings.items()}}

    @classmethod
    def from_json(cls, d: dict) -> ActionMap:
        return cls(d["game"], d.get("scheme", "gameplay"), {k: Binding(**v) for k, v in d.get("bindings", {}).items()},
                   dict(d.get("provenance", {})))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_json(), ensure_ascii=False, indent=1))

    @classmethod
    def load(cls, path: Path, game: str) -> ActionMap:
        return cls.from_json(json.loads(path.read_text())) if path.exists() else cls(game)


def common_defaults(game: str) -> ActionMap:
    """常见默认绑定（来源 default，任何观测 / 模型 / 用户绑定都能覆盖）：方向键移动、空格跳、Z 攻击、X 闪避、E 交互、Esc 菜单、R 重开。"""
    m = ActionMap(game)
    for d in ("up", "down", "left", "right"):
        m.bind(f"move.{d}", Binding(keys=[d]))
    for name, key in (("jump", "space"), ("attack", "z"), ("dodge", "x"), ("interact", "e"), ("menu", "escape"),
                      ("confirm", "return"), ("restart", "r")):
        m.bind(name, Binding(keys=[key]))
    return m
