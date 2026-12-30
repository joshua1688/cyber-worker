"""人格：个性七条、口头禅 / 兴趣 / 雷区 / 不理的人、名字。改了在人格页修炼记录里写一句，撤销只放回改的那几项。"""
from __future__ import annotations

import base64
import copy
import datetime
import io
import re
from collections.abc import Callable

from cyber_worker.studio.commands import Done, command, state

# 个性七条：键 → 名字、五档的两个字（和人格页 persona.js STAT_TIERS 一样）
STATS = {
    "talk": ("话量", ["寡言", "话少", "正常", "话多", "话痨"]),
    "lively": ("活泼", ["冷淡", "平淡", "正常", "活泼", "闹腾"]),
    "emoji": ("表情", ["不用", "偶尔", "有时", "常用", "狂用"]),
    "humor": ("幽默", ["正经", "少逗", "正常", "风趣", "逗比"]),
    "reach": ("主动", ["高冷", "被动", "正常", "主动", "黏人"]),
    "grit": ("勤奋", ["躺平", "偷懒", "正常", "勤快", "死磕"]),
    "temper": ("脾气", ["温顺", "温和", "正常", "暴躁", "反骨"]),
}
LISTS = {"quirks": "口头禅", "likes": "兴趣", "skips": "不爱看", "noTopics": "雷区", "noPeople": "不理的人"}


def stat_label(key: str, v: int) -> str:
    return STATS[key][1][(max(1, min(10, int(v))) - 1) // 2]


@state("persona", "人格")
def show(ctx) -> str:
    p = ctx.persona.get()
    if not p:
        return "还没有人格设定（用户没做人格测试）"
    stats = "、".join(f"{name} {stat_label(k, p.get(k, 5))}（{p.get(k, 5)}/10）" for k, (name, _) in STATS.items())
    lists = "；".join(f"{name}：{'、'.join(p.get(k) or []) or '无'}" for k, name in LISTS.items())
    return f"名字：{p.get('name') or '没起'}；个性：{stats}；{lists}"


def persona_or_fail(ctx) -> dict:
    p = ctx.persona.get()
    if not p:
        raise ValueError("还没有人格设定：先去人格页做一下人格测试")
    return p


def save(ctx, p: dict, before: dict, what: str, note: str) -> Callable[[], None]:
    """存人格 + 人格页修炼记录写一句；返回撤销（把改的那几项放回去，不动这期间别的改动）。"""
    line = {"kind": "talk", "what": what, "note": note, "plus": 0, "at": int(datetime.datetime.now().timestamp() * 1000)}
    p["log"] = [line, *(p.get("log") or [])][:20]
    ctx.persona.put(p, "assistant")
    keys = [k for k in set(before) | set(p) if k != "log" and before.get(k) != p.get(k)]

    def undo() -> None:
        now = ctx.persona.get() or {}
        for k in keys:
            if k in before:
                now[k] = before[k]
            else:
                now.pop(k, None)
        now["log"] = [x for x in now.get("log") or [] if x.get("at") != line["at"]]
        ctx.persona.put(now, "assistant")
    return undo


STAT_FIELD = {"type": "string", "enum": list(STATS), "enumNames": [v[0] for v in STATS.values()]}
LIST_FIELD = {"type": "string", "enum": list(LISTS), "enumNames": list(LISTS.values())}


@command("persona.stat", "个性的一条往上或往下调", params={"properties": {
    "field": STAT_FIELD,
    "delta": {"type": "integer", "description": "往上几格，往下写负数，一档两格"},
    "value": {"type": "integer", "description": "直接设成几（1–10）；和 delta 写一个"}}, "required": ["field"]})
def stat(ctx, a: dict) -> Done:
    key = a["field"]
    p = persona_or_fail(ctx)
    before = copy.deepcopy(p)
    old = int(p.get(key, 5))
    if a.get("value") is not None:
        new = int(a["value"])
    elif a.get("delta") is not None:
        new = old + int(a["delta"])
    else:
        raise ValueError("写 delta（往上几格，往下写负数）或 value（1–10）")
    new = max(1, min(10, new))
    name = STATS[key][0]
    if new == old:
        return Done([], f"{name}已经是 {stat_label(key, old)}（{old}/10），没改")
    p[key] = new
    diff = new - old
    undo = save(ctx, p, before, f"你说要改{name}", f"{name} {'+' if diff > 0 else ''}{diff}")
    row = {"label": name, "before": stat_label(key, old), "after": stat_label(key, new)}
    if row["before"] == row["after"]:  # 同一档里挪了一格：写数字
        row["before"], row["after"] = f"{stat_label(key, old)} {old}", f"{stat_label(key, new)} {new}"
    return Done([row], f"{name}：{row['before']} → {row['after']}", undo)


def _list_args(a: dict) -> tuple[str, str]:
    value = str(a.get("value") or "").strip()
    if not value:
        raise ValueError("value 写要加或要删的那一项")
    return a["field"], value[:20]


LIST_PARAMS = {"properties": {"field": LIST_FIELD, "value": {"type": "string", "description": "那一项"}},
               "required": ["field", "value"]}


@command("persona.add", "人格的列表里加一项", params=LIST_PARAMS)
def add(ctx, a: dict) -> Done:
    key, value = _list_args(a)
    p = persona_or_fail(ctx)
    before = copy.deepcopy(p)
    items = list(p.get(key) or [])
    if value in items:
        return Done([], f"{LISTS[key]}里已经有「{value}」")
    p[key] = [*items, value]
    undo = save(ctx, p, before, f"你说加上{LISTS[key]}「{value}」", f"{LISTS[key]} +「{value}」")
    return Done([{"label": LISTS[key], "before": "", "after": f"+ {value}"}], f"{LISTS[key]}加上了「{value}」", undo)


@command("persona.remove", "人格的列表里删一项", params=LIST_PARAMS)
def remove(ctx, a: dict) -> Done:
    key, value = _list_args(a)
    p = persona_or_fail(ctx)
    before = copy.deepcopy(p)
    items = list(p.get(key) or [])
    hit = next((x for x in items if x == value), None) or next((x for x in items if value in x), None)
    if hit is None:
        return Done([], f"{LISTS[key]}里没有「{value}」，现在有：{'、'.join(items) or '无'}")
    p[key] = [x for x in items if x != hit]
    undo = save(ctx, p, before, f"你说去掉{LISTS[key]}「{hit}」", f"{LISTS[key]} −「{hit}」")
    return Done([{"label": LISTS[key], "before": "", "after": f"− {hit}"}], f"{LISTS[key]}去掉了「{hit}」", undo)


@command("persona.name", "改角色的名字", params={"properties": {"value": {"type": "string", "description": "新名字"}},
                                             "required": ["value"]})
def rename(ctx, a: dict) -> Done:
    value = str(a.get("value") or "").strip()[:12]
    if not value:
        raise ValueError("value 写新名字")
    p = persona_or_fail(ctx)
    before = copy.deepcopy(p)
    old = p.get("name") or ""
    if old == value:
        return Done([], f"已经叫「{value}」了")
    p["name"] = value
    undo = save(ctx, p, before, f"你给它改名叫「{value}」", f"名字 {old} → {value}")
    return Done([{"label": "名字", "before": old, "after": value}], f"名字改成了「{value}」", undo)


WHO = {"gender": ("性别", ["男", "女", "不想说"]),  # 和人格页 GENDERS / AGES / KIDS 一样
       "age": ("年龄段", ["18 岁以下", "18–24", "25–34", "35–44", "45 岁以上", "不想说"]),
       "kids": ("有没有孩子", ["有", "没有", "不想说"])}


@command("persona.who", "改角色的性别、年龄段或有没有孩子", params={"properties": {
    "field": {"type": "string", "enum": list(WHO), "enumNames": [v[0] for v in WHO.values()]},
    "value": {"type": "string",
              "description": "性别：男 / 女 / 不想说；年龄段：18 岁以下 / 18–24 / 25–34 / 35–44 / 45 岁以上 / 不想说；"
                             "有没有孩子：有 / 没有 / 不想说"}},
    "required": ["field", "value"]})
def who(ctx, a: dict) -> Done:
    name, allowed = WHO[a["field"]]
    value = str(a.get("value") or "").strip()
    if value not in allowed:
        raise ValueError(f"{name}只能是：{'、'.join(allowed)}")
    p = persona_or_fail(ctx)
    before = copy.deepcopy(p)
    old = p.get(a["field"]) or ""
    if old == value:
        return Done([], f"{name}已经是「{value}」了")
    p[a["field"]] = value
    undo = save(ctx, p, before, f"你说{name}改成「{value}」", f"{name} {old} → {value}")
    return Done([{"label": name, "before": old, "after": value}], f"{name}改成了「{value}」", undo)


# ---------- 人格页上的（打开设定窗、晒图、重新测、换招式） ----------
from cyber_worker.studio.commands import page_command  # noqa: E402

page_command("persona.dialog", "在人格页打开一个设定窗", page="persona", params={"properties": {
    "dialog": {"type": "string", "enum": ["edit", "portrait", "memory", "moves"],
               "enumNames": ["改一块设定", "换形象", "记忆", "招式"]},
    "edit": {"type": "string", "enum": ["who", "voice", "like", "time", "line"],
             "enumNames": ["名字性别年龄孩子", "个性", "兴趣", "作息", "边界"]}},
    "required": ["dialog"]})
page_command("persona.share", "生成角色卡分享图（晒一下）", page="persona")
page_command("persona.share_save", "把角色卡分享图存成图片（浏览器下载）", page="persona", done="存好了")
page_command("persona.share_copy", "把角色卡分享图复制到剪贴板", page="persona", done="复制好了")
page_command("persona.retest", "重新做人格测试（现在的设定会换掉）", page="persona", risk="delete")
page_command("persona.move", "换上一个已经解锁的招式（头像被按住时演的那一招）", page="persona", params={"properties": {
    "move": {"type": "integer", "description": "第几招（从 0 数，人格页招式窗里的顺序）"}}})


def _hours(text: str) -> list[int]:
    """「9-12, 14-24」「22-2」→ 那几个钟点（22-2 跨半夜）。"""
    out: set[int] = set()
    for part in re.split(r"[,，、;；\s]+", text.strip()):
        m = re.fullmatch(r"(\d{1,2})(?::00)?[-–~到](\d{1,2})(?::00)?", part)
        if not m or int(m[1]) > 23 or int(m[2]) > 24:
            raise ValueError("hours 写成「9-12,14-24」这样的时段；整天不在线写 none")
        a, b = int(m[1]), int(m[2])
        out |= set(range(a, b)) if a < b else {*range(a, 24), *range(b)}
    return sorted(out)


def _span(hours: list[int]) -> str:
    runs: list[list[int]] = []
    for h in sorted(hours):
        if runs and runs[-1][1] == h:
            runs[-1][1] = h + 1
        else:
            runs.append([h, h + 1])
    return "、".join(f"{a}–{b} 点" for a, b in runs) or "不在线"


DAYS = {"work": "工作日", "rest": "周末"}


@command("persona.hours", "改作息：哪几个钟点在线（在线时才会主动找用户说话；代聊的自动发也只在这些钟点，"
         "别的时候是免打扰）", params={"properties": {
    "day": {"type": "string", "enum": list(DAYS), "enumNames": list(DAYS.values())},
    "hours": {"type": "string", "description": "如 9-12,14-24；整天不在线写 none"}}, "required": ["day", "hours"]})
def hours(ctx, a: dict) -> Done:
    p = persona_or_fail(ctx)
    before = copy.deepcopy(p)
    new = [] if a["hours"].strip() == "none" else _hours(a["hours"])
    old = list(p.get(a["day"]) or [])
    if old == new:
        return Done([], f"{DAYS[a['day']]}的在线时段本来就是{_span(new)}")
    p[a["day"]] = new
    name = DAYS[a["day"]]
    undo = save(ctx, p, before, f"你说改{name}的作息", f"{name}在线 {_span(new)}")
    return Done([{"label": f"{name}在线", "before": _span(old), "after": _span(new)}], f"{name}在线时段改成{_span(new)}", undo)


PORTRAIT_SIDE = 640  # 和人格页上传形象一样大


@command("persona.portrait", "换形象（头像）：一个表情，或本机的一张图片", params={"properties": {
    "emoji": {"type": "string", "description": "一个表情，如 🐱"},
    "path": {"type": "string", "description": "图片的完整路径；和 emoji 写一个"}}})
def portrait(ctx, a: dict) -> Done:
    from cyber_worker.studio.commands.workflow import local_file
    p = persona_or_fail(ctx)
    before = copy.deepcopy(p)
    if a.get("path"):
        from PIL import Image
        try:
            img = Image.open(io.BytesIO(local_file(a["path"], "图片"))).convert("RGB")
        except OSError as e:
            raise ValueError("这个文件打不开：换一张 PNG 或 JPG 图片") from e
        img.thumbnail((PORTRAIT_SIDE, PORTRAIT_SIDE))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85)
        p["portrait"] = "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()
    else:
        emoji = str(a.get("emoji") or "").strip()
        if not emoji or len(emoji) > 8 or any(c.isalnum() or "\u4e00" <= c <= "\u9fff" for c in emoji):
            raise ValueError("emoji 写一个表情，或者 path 写图片路径")
        p["portrait"] = emoji
    show = lambda v: "图片" if str(v).startswith("data:") else str(v or "🤖")  # noqa: E731
    undo = save(ctx, p, before, "你说换个形象", f"形象换成{show(p['portrait'])}")
    return Done([{"label": "形象", "before": show(before.get("portrait")), "after": show(p["portrait"])}], "形象换好了", undo)
