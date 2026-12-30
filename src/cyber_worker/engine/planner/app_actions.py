"""软件操作清单的按需加载（deferred loading）：平时只给每类有哪些操作（索引），参数用到那一类才加载。

清单一百多项，带上参数有一万多字，每件事的第一问都要重读，而大多数事根本用不到它。
模型用 use_skill 加载一类（名字是 app.类名）；没加载就直接写了 app_do，程序先把那一类的用法给它、让它重写一次，
不拿猜的参数去执行。加载的用法只往消息后面追加，前面的缓存不受影响。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Any, NamedTuple

from cyber_worker.engine.planner.situation import Situation

PREFIX = "app."  # use_skill 的名字里，软件操作的类和技能目录分开（两边都有 video）
FULL_UP_TO = 12  # 一共不超过这么多项：直接全列，不用加载
SHORT_MAX = 24  # 短名最多几个字
# 参数在 planner.md 的 app_do 那一段写全了的：不用再加载一次
DOCUMENTED = frozenset({"schedule.add", "wingman.start", "action.undo", "chat.export"})

FULL_MARK = {"delete": "（删除：先 ask_user 确认）", "public": "（公开出去：用户明说才做，拿不准先 ask_user）"}
SHORT_MARK = {"delete": "（先确认）", "public": "（明说才做）"}


class AppAction(NamedTuple):
    name: str
    title: str  # 说明，后面接着参数怎么写
    risk: str
    params: Mapping[str, Any] = MappingProxyType({})  # JSON Schema


def actions_of(s: Situation) -> list[AppAction]:
    return [AppAction(*a) for a in s.actions]


def group_of(name: str) -> str:
    return name.split(".", 1)[0]


def short_title(title: str) -> str:
    """说明里冒号、句号、括号前面那段。"""
    return re.split(r"[：；。（(]", title, maxsplit=1)[0].strip()[:SHORT_MAX]


def _choices(params: Mapping[str, Any]) -> str:
    """必填参数能选的几样（设置有哪些、个性有哪几条）：只看「改设置」猜不出管什么。"""
    props = params.get("properties") or {}
    names = [str(n) for key in params.get("required") or () for n in (props.get(key) or {}).get("enumNames") or ()]
    return f"（{'/'.join(names)}）" if names else ""


def _direct(a: AppAction) -> bool:
    """不用先看用法：没有参数，或者说明书里写全了。"""
    return a.name in DOCUMENTED or ("properties" in a.params and not a.params["properties"])


def deferred(s: Situation) -> bool:
    return len(s.actions) > FULL_UP_TO


def groups(s: Situation) -> dict[str, list[AppAction]]:
    out: dict[str, list[AppAction]] = {}
    for a in actions_of(s):
        out.setdefault(group_of(a.name), []).append(a)
    return out


def _full(a: AppAction) -> str:
    return f"- {a.name}：{a.title}{FULL_MARK.get(a.risk, '')}"


def _short(a: AppAction) -> str:
    name = a.name + ("*" if _direct(a) else "")  # 写全名：只写后半截，模型会照抄成「undo」
    return f"{name} {short_title(a.title)}{_choices(a.params)}{SHORT_MARK.get(a.risk, '')}"


def index_lines(s: Situation) -> list[str]:
    """常驻的那一段：项目少就全列，多了每类一行，只写名字。"""
    if not s.actions:
        return []
    if not deferred(s):
        return ["软件操作清单（app_do 的 action，args 照说明写）：", *map(_full, actions_of(s))]
    lines = ["软件操作清单（app_do 的 action 照这里写全，如 video.rename；这里只列名字，参数要加载了才看得到："
             "要用哪一类，先 use_skill，name 写「app.类名」，如 app.video；带 * 的不用加载，直接 app_do）："]
    for key, items in groups(s).items():
        lines.append(f"- {key}：" + "、".join(map(_short, items)))
    return lines


def usage_lines(s: Situation, opened: Iterable[str]) -> list[str]:
    """加载了的几类的完整用法。"""
    if not deferred(s):
        return []
    known = groups(s)
    lines = [_full(a) for key in opened for a in known.get(key, ())]
    return ["已加载的软件操作用法（app_do 的 args 照这里写）：", *lines] if lines else []


def to_open(args: dict, s: Situation) -> list[str]:
    """这次 app_do（连同 more 里的）用到、还没加载的类。没给参数又没有必填的、说明书里写全了的，直接做。"""
    if not deferred(s):
        return []
    known = {a.name: a for a in actions_of(s)}
    more = args.get("more")
    need: list[str] = []
    for one in (args, *(more if isinstance(more, list) else ())):
        a = known.get(str(one.get("action") or "")) if isinstance(one, dict) else None
        if a is None or group_of(a.name) in (*s.opened, *need) or _direct(a):
            continue
        if one.get("args") or a.params.get("required"):
            need.append(group_of(a.name))
    return need
