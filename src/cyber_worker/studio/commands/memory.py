"""记忆：记住 / 忘掉一件关于用户的事。"""
from __future__ import annotations

import datetime

from cyber_worker.engine.memory import WRITING
from cyber_worker.studio.commands import Done, command, route, state


def store_of(ctx):
    store = ctx.st.app.memory_store
    if store is None:
        raise ValueError("这里没有接记忆")
    return store


@state("memory", "记忆")
def show(ctx) -> str:
    return "\n".join(f"- {x['content']}" for x in store_of(ctx).load()) or "还没记住什么"


@command("memory.add", "记住一件关于用户的事，或者学来的写作套路", params={
    "properties": {"value": {"type": "string", "description": "一句话"},
                   "kind": {"type": "string", "enum": ["fact", WRITING], "enumNames": ["用户的事", "写作套路"],
                            "description": "学来的评论、文案写法写 writing，以后写评论、发帖会照着用；不写 = 用户的事"}},
    "required": ["value"]})
def remember(ctx, a: dict) -> Done:
    text = str(a.get("value") or "").strip()[:200]
    if not text:
        raise ValueError("value 写要记住的那句话")
    store = store_of(ctx)
    items = store.load()
    if any(x.get("content") == text for x in items):
        return Done([], f"已经记着「{text}」了")
    kind = WRITING if a.get("kind") == WRITING else "fact"
    store.save([*items, {"kind": kind, "content": text, "quote": text, "at": datetime.date.today().isoformat()}])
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


def kept_of(ctx, *pairs) -> list:
    """删之前把这几份记录（store, key）原样存一份。"""
    return [(store, key, store.load(key)) for store, key in pairs if store is not None]


def put_back(ctx, kept: list) -> None:
    for store, key, items in kept:
        if items:
            store.save(items, key)
        else:
            store.delete(key)
    ctx.st.hub.publish({"type": "memory"})  # 记忆窗跟着重画


def _deleted(ctx, fn, args: tuple, kept: list, say: str) -> Done:
    """删一处记忆，提示里能撤销。"""
    got = _memory_call(fn, *args)
    return Done([{"label": say, "before": "", "after": ""}], say, lambda: put_back(ctx, kept), data=got.data)


INDEX = {"type": "integer", "description": "第几条（页面上用的）"}
PROGRAM = {"type": "string", "description": "哪个应用（程序名）"}
THING = {"type": "string", "description": "画面上那样东西的编号"}


@command("memory.delete", "删掉「关于你」里的一条（按位置，页面上用；助手用 memory.forget）", risk="delete", agent=False,
         params={"properties": {"i": INDEX}, "required": ["i"]})
def delete_fact(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    store = ctx.st.app.memory_store
    return _deleted(ctx, memory.forget, (a["i"], ctx.request), kept_of(ctx, (store, "")), "删掉了这一条")


@command("lesson.delete", "删掉学会的一条本事（按位置，页面上用）", risk="delete", agent=False,
         params={"properties": {"program": PROGRAM, "i": INDEX}, "required": ["program", "i"]})
def delete_lesson(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    kept = kept_of(ctx, (ctx.st.app.lesson_store, a["program"]))
    return _deleted(ctx, memory.unlearn, (a["program"], a["i"], ctx.request), kept, "删掉了这一条")


@command("thing.delete", "删掉记着的画面上的一样东西", risk="delete", agent=False,
         params={"properties": {"program": PROGRAM, "id": THING}, "required": ["program", "id"]})
def delete_thing(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    kept = kept_of(ctx, (ctx.st.app.thing_store, a["program"]))
    return _deleted(ctx, memory.drop_thing, (a["program"], a["id"], ctx.request), kept, "删掉了这一样")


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
    app, program = ctx.st.app, a["program"]
    kept = kept_of(ctx, (app.lesson_store, program), (app.thing_store, program), (app.rule_store, program),
                 (app.class_store, program))
    moved = memory.drop_app(program, ctx.request)

    def undo() -> None:
        if moved is not None:  # 游戏攒下的经历文件从回收站挪回来
            trash, know = moved
            know.mkdir(parents=True, exist_ok=True)
            for f in trash.iterdir():
                f.rename(know / f.name)
            trash.rmdir()
        put_back(ctx, kept)
    return Done([{"label": "删掉应用的记忆", "before": program, "after": ""}], f"删掉了「{program}」的记忆", undo,
                data=memory.everything(ctx.request))


RULE = {"type": "string", "description": "哪一条规则的 key（goal、kinds、move_keys…，app_query rules 里有）"}


@state("rules", "每个游戏的规则")
def show_rules(ctx) -> str:
    from cyber_worker.engine.rulebook import RuleBook
    store = ctx.st.app.rule_store
    if store is None:
        return "还没有游戏规则"
    book, lines = RuleBook(store), []
    for p in book.programs():
        lines.append(f"{p}：")
        for e in book.entries(p):
            v = e["value"]
            if e["type"] == "choices":
                v = "开着 " + "、".join(o["name"] for o in v if o.get("on")) + "；关着 " + \
                    ("、".join(o["name"] for o in v if not o.get("on")) or "没有")
            lines.append(f"- {e['key']}（{e['label']}）：{v}")
    return "\n".join(lines) or "还没有游戏规则"


def _rules_change(ctx, program: str, key: str, edit) -> Done:
    from cyber_worker.studio.routes import game_rules, memory
    before = route(game_rules.change, ctx.request, program, key, edit)
    after: dict = next((e for e in (memory.everything(ctx.request).get("rules") or {}).get(program, []) if e["key"] == key), {})
    show = lambda e: e.get("value") if e.get("type") != "choices" else "、".join(o["name"] for o in e["value"] if o.get("on"))  # noqa: E731
    return Done([{"label": f"{program} · {before.get('label', key)}", "before": str(show(before)), "after": str(show(after))}],
                "规则改好了，以后照这个玩", lambda: game_rules.restore(ctx.request, program, before),
                data=memory.everything(ctx.request))


@command("rule.set", "改一个游戏的一条规则（一句话、一个数、开关、按键）；你改的说了算，程序不会改回去", params={
    "properties": {"program": PROGRAM, "key": RULE,
                   "value": {"description": "新的值：一句话 / 数 / true、false / 按键（空格隔开，如「↑ ↓ ← →」）"}},
    "required": ["program", "key", "value"]})
def rule_set(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes.game_rules import RuleEdit
    return _rules_change(ctx, a["program"], a["key"], RuleEdit(value=a["value"]))


@command("rule.option", "打开或关掉一个游戏规则里的一个选项（比如斗地主能不能出「三带二」）", params={
    "properties": {"program": PROGRAM, "key": RULE, "option": {"type": "string", "description": "选项的名字"},
                   "on": {"type": "boolean", "description": "true 打开，false 关掉"}},
    "required": ["program", "key", "option", "on"]})
def rule_option(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes.game_rules import RuleEdit
    return _rules_change(ctx, a["program"], a["key"], RuleEdit(option=a["option"], on=bool(a["on"])))
