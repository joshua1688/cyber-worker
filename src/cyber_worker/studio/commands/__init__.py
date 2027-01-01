"""命令（command pattern + 命令注册表）：应用里每个操作登记一次，界面按钮（data-command）和助手（app_do）调同一条。
设计见 docs/commands.md。

每条命令：编号（领域.动作）、一句说明、参数（JSON Schema）、风险档、在哪执行（后台 server / 页面 page）、
什么时候能用（when）、总管能不能在助手干活时直接执行（instant）。各领域在自己的模块里用 @command 登记，
这里不 import 任何领域：load() 扫一遍本包里的模块。
"""
from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

RISK = ("change", "delete", "send", "public")
SCOPES = ("server", "page")
_TYPES: dict[str, type | tuple[type, ...]] = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
                                              "array": list, "object": dict}


@dataclass
class Done:
    """做完一件：给卡片的几行（哪一项、旧、新），给模型看的一句，撤销怎么做。"""
    rows: list[dict]
    say: str
    undo: Callable[[], object] | None = None
    card: dict | None = None  # 直接给用户看的卡片（不是「设置改了」那种）
    offer: Any = None  # 要用户点头才往外交的（automation/agent/offer.Offer）：助手接着问、点了头再交
    data: dict = field(default_factory=dict)  # 页面按钮要的结果（导出的文件在哪）：/api/commands/run 原样带回


@dataclass
class Action:
    """注册表里的一条（已经绑好执行上下文）：run(args) -> Done。"""
    name: str
    title: str  # 给模型看的说明
    risk: str
    run: Callable[[dict], Done]
    params: dict = field(default_factory=dict)  # JSON Schema（type: object）；空 = 老写法，参数写在 title 里
    scope: str = "server"
    when: Callable[[], str | None] | None = None  # 现在不能用时回一句为什么
    instant: bool = False  # 总管在助手干活时可以直接执行（不打断手上的活）
    page: str = ""  # 页面命令在哪一页做（nav.PAGES 的名字，editor = 工作流编辑器）；空 = 哪一页都行
    agent: bool = True  # 给助手用（列进 app_do 的清单）；False = 只是页面按钮的入口，助手有自己的工具做这件事
    stay: str = ""  # 页面命令管的是那一页现在的样子（正在放的视频）：只由开着它的标签页做，没有时回这一句


@dataclass(frozen=True)
class Spec:
    """@command 登记的一条（还没绑上下文）：fn(ctx, args) -> Done；when(ctx) -> 不能用的原因或 None。"""
    id: str
    title: str
    fn: Callable[[Any, dict], Done]
    risk: str = "change"
    params: dict = field(default_factory=dict)
    scope: str = "server"
    when: Callable[[Any], str | None] | None = None
    instant: bool = False
    page: str = ""
    agent: bool = True
    stay: str = ""


CATALOG: dict[str, Spec] = {}
STATES: dict[str, tuple[str, Callable[[Any], str]]] = {}  # app_query 能查的：名字 → （说明, fn(ctx) -> 一段字）


def state(what: str, title: str):
    """登记一项「现在是什么样」（state provider）：app_query 的 what。"""
    def wrap(fn: Callable[[Any], str]) -> Callable[[Any], str]:
        if what in STATES:
            raise ValueError(f"查询 {what} 登记了两次")
        STATES[what] = (title, fn)
        return fn
    return wrap


def command(id: str, title: str, *, risk: str = "change", params: dict | None = None, scope: str = "server",
            when: Callable[[Any], str | None] | None = None, instant: bool = False, page: str = "",
            agent: bool = True, stay: str = ""):
    """登记一条命令。params 写 properties / required（type 默认 object）。page：页面命令在哪一页做。"""
    if risk not in RISK or scope not in SCOPES:
        raise ValueError(f"命令 {id}：risk 只能是 {RISK}，scope 只能是 {SCOPES}")
    if page and scope != "page":
        raise ValueError(f"命令 {id}：只有页面命令（scope=page）才写 page")
    schema = {"type": "object", "properties": {}, **(params or {})}

    def wrap(fn: Callable[[Any, dict], Done]) -> Callable[[Any, dict], Done]:
        if id in CATALOG:
            raise ValueError(f"命令 {id} 登记了两次")
        CATALOG[id] = Spec(id, title, fn, risk, schema, scope, when, instant, page, agent, stay)
        return fn
    return wrap


def page_command(id: str, title: str, *, page: str = "", params: dict | None = None, risk: str = "change",
                 instant: bool = False, done: str = "好了", agent: bool = True, stay: str = "") -> None:
    """登记一条只在页面上做的命令（做法在页面的 Commands.on 里）：后台只管发给页面、等回执。"""
    def fn(ctx: Any, a: dict) -> Done:
        return Done([], ctx.page(id, a) or done)
    command(id, title, risk=risk, params=params, scope="page", instant=instant, page=page, agent=agent,
            stay=stay)(fn)


class Shim:
    """路由函数要的 request：只用到 request.app.state.studio（命令在后台直接调路由里的做法）。"""

    def __init__(self, st: Any) -> None:
        self.app = type("App", (), {"state": type("State", (), {"studio": st})()})()


def route(fn: Callable[..., Any], *args: Any) -> Any:
    """调一个路由函数：HTTPException 换成 ValueError（说人话），命令出错都是这一种。"""
    from fastapi import HTTPException
    try:
        return fn(*args)
    except HTTPException as e:
        raise ValueError(str(e.detail)) from e


def load() -> dict[str, Spec]:
    """把本包里每个领域模块 import 一遍（各自的 @command 就登记好了）。"""
    for m in pkgutil.iter_modules(__path__):
        importlib.import_module(f"{__name__}.{m.name}")
    return CATALOG


def bind(spec: Spec, ctx: Any) -> Action:
    """绑上执行上下文（注册表）：说明后面接上参数怎么写，模型看清单就够了。"""
    check = spec.when
    when = (lambda: check(ctx)) if check is not None else None
    return Action(spec.id, spec.title + describe(spec.params), spec.risk, lambda a: spec.fn(ctx, a),
                  spec.params, spec.scope, when, spec.instant, spec.page, spec.agent, spec.stay)


def agent_actions() -> tuple[tuple[str, str, str, dict], ...]:
    """给助手用的命令（名字、说明、风险档、参数），不用绑工作室：评测拿它当真的软件操作清单。"""
    return tuple((c.id, c.title + describe(c.params), c.risk, c.params) for c in load().values() if c.agent)


def describe(schema: dict) -> str:
    """参数说明给模型看：「：size（side 并排 / full 全屏）」。没参数回空。"""
    props = schema.get("properties") or {}
    if not props:
        return ""
    need = set(schema.get("required") or [])
    parts = []
    for name, p in props.items():
        bits = [str(p.get("description") or "")]
        if p.get("enum"):
            names = p.get("enumNames") or []
            bits.append(" / ".join(f"{v} {names[i]}" if i < len(names) else str(v) for i, v in enumerate(p["enum"])))
        text = "；".join(b for b in bits if b)
        parts.append(f"{name}{'' if name in need else '（可不写）'}" + (f"（{text}）" if text else ""))
    return "：" + "，".join(parts)


def check_args(schema: dict, args: dict) -> dict:
    """按 JSON Schema 的常用部分检查参数（type / enum / required），不认识的参数扔掉；不对就说人话抛 ValueError。"""
    props = schema.get("properties") or {}
    if not props:
        return dict(args or {})
    args = dict(args or {})
    out = {}
    for name in schema.get("required") or []:
        if args.get(name) in (None, ""):
            raise ValueError(f"缺参数 {name}")
    for name, p in props.items():
        if name not in args or args[name] is None or (args[name] == "" and p.get("type") not in ("string", None)):
            continue  # 数字、开关写了空字符串 = 没写
        v = args[name]
        want = _TYPES.get(str(p.get("type") or ""))
        if p.get("type") == "integer" and isinstance(v, str) and v.strip().lstrip("-").isdigit():
            v = int(v)
        if p.get("type") == "string" and isinstance(v, (int, float)) and not isinstance(v, bool):
            v = str(v)  # 名字、编号写成了数字：照字认
        if want is not None and (not isinstance(v, want) or (p.get("type") in ("integer", "number") and isinstance(v, bool))):
            raise ValueError(f"参数 {name} 要写 {p.get('type')}")
        if p.get("enum") and v not in p["enum"]:
            raise ValueError(f"参数 {name} 只能是 {' / '.join(map(str, p['enum']))}")
        out[name] = v
    return out
