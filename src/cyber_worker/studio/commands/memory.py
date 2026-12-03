"""记忆：记住 / 忘掉一件关于用户的事。"""
from __future__ import annotations

import datetime

from cyber_worker.studio.commands import Done, command, state


def store_of(ctx):
    store = ctx.st.app.memory_store
    if store is None:
        raise ValueError("这里没有接记忆")
    return store


@state("memory", "记忆")
def show(ctx) -> str:
    return "\n".join(f"- {x['content']}" for x in store_of(ctx).load()) or "还没记住什么"


@command("memory.add", "记住一件关于用户的事", params={
    "properties": {"value": {"type": "string", "description": "一句话"}}, "required": ["value"]})
def remember(ctx, a: dict) -> Done:
    text = str(a.get("value") or "").strip()[:200]
    if not text:
        raise ValueError("value 写要记住的那句话")
    store = store_of(ctx)
    items = store.load()
    if any(x.get("content") == text for x in items):
        return Done([], f"已经记着「{text}」了")
    store.save([*items, {"kind": "fact", "content": text, "quote": text, "at": datetime.date.today().isoformat()}])
    return Done([{"label": "记住", "before": "", "after": text}], f"记住了：{text}",
                lambda: store.save([x for x in store.load() if x.get("content") != text]))


@command("memory.forget", "忘掉一件记着的事", params={
    "properties": {"value": {"type": "string", "description": "记着的那句，或其中几个字"}}, "required": ["value"]})
def forget(ctx, a: dict) -> Done:
    text = str(a.get("value") or "").strip()
    store = store_of(ctx)
    items = store.load()
    hit = next((x for x in items if x.get("content") == text), None) or \
        next((x for x in items if text and text in x.get("content", "")), None)
    if hit is None:
        return Done([], f"没记着「{text}」这件事")
    store.save([x for x in items if x is not hit])
    return Done([{"label": "忘掉", "before": hit["content"], "after": ""}], f"忘掉了：{hit['content']}",
                lambda: store.save([*store.load(), hit]))


# ---------- 人格页「记忆」窗里的按钮：后台照路由做，回整份记忆（页面拿来重画） ----------
def _memory_call(fn, *args) -> Done:
    from cyber_worker.studio.commands import route
    return Done([], "改好了", data=route(fn, *args) or {})


INDEX = {"type": "integer", "description": "第几条（页面上用的）"}
PROGRAM = {"type": "string", "description": "哪个应用（程序名）"}
THING = {"type": "string", "description": "画面上那样东西的编号"}


@command("memory.delete", "删掉「关于你」里的一条（按位置，页面上用；助手用 memory.forget）", risk="delete", agent=False,
         params={"properties": {"i": INDEX}, "required": ["i"]})
def delete_fact(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    return _memory_call(memory.forget, a["i"], ctx.request)


@command("lesson.delete", "删掉学会的一条本事（按位置，页面上用）", risk="delete", agent=False,
         params={"properties": {"program": PROGRAM, "i": INDEX}, "required": ["program", "i"]})
def delete_lesson(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    return _memory_call(memory.unlearn, a["program"], a["i"], ctx.request)


@command("lesson.keep", "新学到、等你定的一条本事：留下（写进这一类软件的经验）", agent=False, params={
    "properties": {"category": {"type": "string", "description": "哪一类软件"}, "i": INDEX}, "required": ["category", "i"]})
def keep_lesson(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    return _memory_call(memory.keep, a["category"], a["i"], ctx.request)


@command("lesson.reject", "新学到、等你定的一条本事：不要", agent=False, params={
    "properties": {"category": {"type": "string", "description": "哪一类软件"}, "i": INDEX}, "required": ["category", "i"]})
def reject_lesson(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    return _memory_call(memory.reject, a["category"], a["i"], ctx.request)


@command("thing.delete", "删掉记着的画面上的一样东西", risk="delete", agent=False,
         params={"properties": {"program": PROGRAM, "id": THING}, "required": ["program", "id"]})
def delete_thing(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    return _memory_call(memory.drop_thing, a["program"], a["id"], ctx.request)


@command("thing.kind", "改画面上一样东西的类别（奖励 / 障碍 / 危险 / 敌人 / 没用的）；你改的说了算", agent=False, params={
    "properties": {"program": PROGRAM, "id": THING, "kind": {"type": "string", "description": "新的类别"}},
    "required": ["program", "id", "kind"]})
def thing_kind(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    return _memory_call(memory.edit_thing, a["program"], a["id"], memory.ThingEdit(kind=a["kind"]), ctx.request)


@command("thing.split", "把画面上一样东西里的某一种样子单独拿出来，自成一行", agent=False, params={
    "properties": {"program": PROGRAM, "id": THING, "sig": {"type": "string", "description": "那一种样子的编号"}},
    "required": ["program", "id", "sig"]})
def split_thing(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    return _memory_call(memory.split_thing, a["program"], a["id"], a["sig"], ctx.request)


@command("memory.forget_app", "删掉一个应用的全部记忆（学会的本事、画面上的东西、游戏里攒下的经历）", risk="delete",
         params={"properties": {"program": {"type": "string", "description": "应用（程序名，人格页记忆里列着的）"}},
                 "required": ["program"]})
def forget_app(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    return _memory_call(memory.forget_app, a["program"], ctx.request)
