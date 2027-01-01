"""输入积木（input blocks）：停下来等用户回应的那一类。输出积木（engine/planner/blocks.py）只管给人看，不等。

一次提问 = 一组积木（fields，照这个顺序从上往下排）+ 一排按钮（actions，和 choice 的选项同一种写法）。
fields 里写了 label 的是要填的；没写的是夹在中间给人看的输出积木，整理好是 {"show": 积木}。
模型自己挑、自己搭（FIELDS 是给它看的写法），程序拼的表单也是同一种。
回答是一段人看得懂的字：第一行是按钮，下面一行一个「名字：内容」，只写改过的。页面点按钮、聊天软件里打字、说话都走这一条。
种类照业界的卡片规范（Adaptive Cards 的 Input.*）：文字、数字、日期、时间、开关、单选、多选。
账号密码另走 cards.secretForm，不经过这里。
加一种输入积木：KINDS 加一项，页面的 assistant/form.js 加同名的一项（tests/engine/test_form.py 核对两边一样）。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from cyber_worker.engine import choice

LABEL_MAX, TEXT_MAX, FIELDS_MAX, OPTIONS_MAX = 16, 300, 12, 12
SHOWN_MAX = 12  # 夹在中间给人看的最多几块
YES, NO = "要", "不要"
SEP = "、"
_YES = re.compile(r"要|是|好|带|带上|开|可以|行|yes|on|true", re.I)
_NO = re.compile(r"不要|不|否|别|不用|不带|关|no|off|false", re.I)
_LINE = re.compile(rf"\s*([^：:\n]{{1,{LABEL_MAX}}})[：:]\s*(.*)")


def _toggle(_f: dict, said: str) -> bool | None:
    said = said.strip()
    return True if _YES.fullmatch(said) else False if _NO.fullmatch(said) else None


def _one(f: dict, said: str) -> str | None:
    at = choice.pick(said, [{"title": o} for o in f["options"]])
    return f["options"][at] if at is not None else None


def _many(f: dict, said: str) -> list[str] | None:
    got = [x.strip() for x in re.split(r"[、，,]", said) if x.strip()]
    return got if all(x in f["options"] for x in got) else None


def _number(f: dict, said: str) -> int | float | None:
    try:
        n = float(said.strip().replace(",", ""))
    except ValueError:
        return None
    if n != n or abs(n) == float("inf") or n < f.get("min", n) or n > f.get("max", n):
        return None
    return int(n) if n.is_integer() else n


def _date(f: dict, said: str) -> str | None:
    try:
        day = date.fromisoformat(said.strip()).isoformat()
    except ValueError:
        return None
    return day if f.get("min", day) <= day <= f.get("max", day) else None


def _time(f: dict, said: str) -> str | None:
    try:
        at = datetime.strptime(said.strip().replace("：", ":"), "%H:%M").strftime("%H:%M")
    except ValueError:
        return None
    return at if f.get("min", at) <= at <= f.get("max", at) else None


@dataclass(frozen=True)
class Kind:
    """一种输入积木：没填时是什么、从一行字里读出来（读不懂 = None）、写成一行字。"""
    empty: Any
    read: Callable[[dict, str], Any]
    show: Callable[[Any], str]
    options: bool = False  # 要从几项里挑
    ranged: bool = False  # 能写 min / max（数字还能写 step：加减按钮一下多少，不写是 1；打字填小数照收）


KINDS: dict[str, Kind] = {
    "toggle": Kind(False, _toggle, lambda v: YES if v else NO),
    "text": Kind("", lambda _f, said: said.strip()[:TEXT_MAX], str),
    "number": Kind(None, _number, lambda v: "" if v is None else str(v), ranged=True),
    "date": Kind("", _date, str, ranged=True),  # 2027-01-01
    "time": Kind("", _time, str, ranged=True),  # 08:30
    "choice": Kind("", _one, str, options=True),
    "choices": Kind([], _many, SEP.join, options=True),
}


STR = {"type": "string"}
FIELDS = {
    "type": "array", "maxItems": FIELDS_MAX + SHOWN_MAX,
    "description": "用积木自己搭一张表给用户填（放哪几种、什么顺序、怎么搭配都由你挑）：要他给的不只是点一项"
                   "（要填字、数字、日期、时间，或者几样不同的一起给）时用，一次要齐，"
                   f"最多 {FIELDS_MAX} 样。"
                   "写了 label 的是要他填的；没写 label 的是夹在中间给他看的，写法同 show 的 blocks（图除外）。"
                   "options 写按钮（第一个是确定，最后一个是不做），不写就是「确定」「先不做」；这时不写 questions",
    "items": {"type": "object", "required": ["type"], "properties": {
        "type": {"type": "string", "description": "要填的：toggle 开关，text 填字，number 数字，date 日期，time 时间，"
                                                  "choice 几项里选一个，choices 可选几个；给他看的：show 的积木"},
        "label": {"type": "string", "description": f"要填的这一项叫什么，{LABEL_MAX} 字以内，不重"},
        "value": {"description": "已经知道、或者最可能的就先填好，用户只改不对的；不知道就不写，别编。"
                                 "date 写 2027-01-01，time 写 08:30，toggle 写 true / false"},
        "options": {"type": "array", "items": STR, "description": "choice、choices 才写：有哪几项"},
        "min": {"description": "number、date、time 最小（最早）"}, "max": {"description": "最大（最晚）"},
        "step": {"type": "number", "description": "number 的加减按钮一下加减多少，不写是 1；打字填多少都行"},
        "lines": {"type": "boolean", "description": "text 要写好几行时写 true"},
        "required": {"type": "boolean", "description": "不填就做不下去的才写 true"},
        "hint": {"type": "string", "description": "空着时框里的提示"}}}}


def inputs(fields: list[dict]) -> list[dict]:
    return [f for f in fields if "label" in f]


def _edge(kind: Kind, f: dict, key: str) -> Any:
    got = _number({}, str(f[key])) if f["type"] == "number" else kind.read({}, str(f[key]))
    if got is None:
        raise ValueError(f"「{f.get('label')}」的 {key} 写得不对")
    return got


def _start(kind: Kind, f: dict, value: Any) -> Any:
    """先填好的内容：和用户填的过同一道检查，读不懂就当没填。"""
    if value in (None, "", []):
        return kind.empty
    said = value if isinstance(value, str) else SEP.join(map(str, value)) if isinstance(value, list) else \
        kind.show(value) if isinstance(value, bool) and f["type"] == "toggle" else str(value)
    got = kind.read(f, said)
    return kind.empty if got is None else got


def clean_fields(raw: list[dict]) -> list[dict]:
    """整理成页面和读回答都认的样子；写错了抛 ValueError。label 就是这一项的名字，不能重。"""
    out: list[dict] = []
    for n, f in enumerate(raw[:FIELDS_MAX], 1):
        kind, label = KINDS.get(str(f.get("type"))), str(f.get("label") or "").strip()
        if kind is None:
            raise ValueError(f"第 {n} 个要填的（{label}）的 type 只能是 {'/'.join(KINDS)}")
        if not label or len(label) > LABEL_MAX or re.search(r"[：:\n]", label) or any(x["label"] == label for x in out):
            raise ValueError(f"第 {n} 个要填的：「{label}」不能当名字：要有、不重、不超过 {LABEL_MAX} 个字")
        one: dict[str, Any] = {"type": str(f["type"]), "label": label}
        if kind.options:
            one["options"] = [str(o) for o in f.get("options") or []][:OPTIONS_MAX]
            if len(one["options"]) < 2:
                raise ValueError(f"「{label}」至少要有两项可选")
        if kind.ranged:
            one.update({k: _edge(kind, f, k) for k in ("min", "max") if f.get(k) not in (None, "")})
            if "min" in one and "max" in one and one["min"] > one["max"]:
                raise ValueError(f"「{label}」的 min 比 max 大")
            if f["type"] == "number" and f.get("step"):
                one["step"] = _edge(kind, f, "step")
        for flag in ("required", "lines"):  # 必填；文字要写好几行的
            if f.get(flag):
                one[flag] = True
        if f.get("hint"):
            one["hint"] = str(f["hint"])[:40]
        one["value"] = _start(kind, one, f.get("value"))
        out.append(one)
    return out


@dataclass(frozen=True)
class Answer:
    action: int | None  # 点了第几个按钮；没点（只改了几项、说了别的）是 None
    values: dict[str, Any] = field(default_factory=dict)  # 改了哪几项
    other: str = ""  # 对不上按钮也对不上哪一项的话


def read(reply: str, actions: list[dict], fields: list[dict]) -> Answer:
    """按钮只认明说的（choice.confirmed）：多带了别的话就不算点了，原话留在 other 里。"""
    by = {f["label"]: f for f in inputs(fields)}
    values: dict[str, Any] = {}
    rest: list[str] = []
    for line in reply.splitlines():
        m = _LINE.fullmatch(line)
        f = by.get(m[1].strip()) if m else None
        got = KINDS[f["type"]].read(f, m[2]) if m and f else None
        if f is None or got is None:
            rest.append(line)
        else:
            values[f["label"]] = got
    said = "\n".join(x for x in rest if x.strip()).strip()
    at = choice.confirmed(said, actions) if said else None
    return Answer(at, values, "" if at is not None else said)


def filled(fields: list[dict], values: dict[str, Any]) -> list[dict]:
    return [{**f, "value": values.get(f["label"], f["value"])} if "label" in f else f for f in fields]


def missing(fields: list[dict]) -> list[str]:
    """必填却还空着的。开关没有空不空。"""
    return [f["label"] for f in inputs(fields) if f.get("required") and f["type"] != "toggle" and f["value"] in ("", None, [])]


def values_of(fields: list[dict]) -> dict[str, Any]:
    return {f["label"]: f["value"] for f in inputs(fields)}


def as_lines(fields: list[dict]) -> str:
    """没有页面的地方（聊天软件）：现在填的是什么、怎么改。"""
    fields = inputs(fields)
    rows = [f"{f['label']}：{KINDS[f['type']].show(f['value']) or '（没写）'}"
            + ("（必填）" if f.get("required") else "")
            + (f"（可选 {SEP.join(f['options'])}）" if "options" in f else "") for f in fields]
    return "\n".join([*rows, f"要改就照「{fields[0]['label']}：…」回一行"]) if rows else ""
