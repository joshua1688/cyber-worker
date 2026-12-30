"""学会的本事、画面上的东西、记忆的开关：按说的话找到那一条再改、删，都能撤销。"""
from __future__ import annotations

from cyber_worker.engine import fuzzy
from cyber_worker.studio.commands import Done, command, route, state
from cyber_worker.studio.commands.memory import kept_of, put_back, store_of

WORDS = {"type": "string", "description": "那一条里的几个字（先查 lessons）"}
PROGRAM = {"type": "string", "description": "哪个应用（程序名），几个应用里都有时写"}
THING = {"type": "string", "description": "那样东西的名字（先查 things）"}


def _memory(ctx) -> dict:
    from cyber_worker.studio.routes import memory
    return route(memory.everything, ctx.request)


def _told(ctx) -> None:
    ctx.st.hub.publish({"type": "memory"})  # 记忆窗开着就跟着重画


@state("lessons", "学会的本事")
def show_lessons(ctx) -> str:
    got = _memory(ctx)
    rows = [(x["program"], x) for x in got["lessons"]] + [(x["category"], x) for x in got["kept"]]
    return "\n".join(f"- {where}（{'停用，' if x.get('off') else ''}遇到：{x.get('situation', '')}）→ {x.get('action', '')}"
                     for where, x in rows) or "还没学会什么"


@state("things", "记着的画面上的东西（游戏里的各样东西是什么、怎么对待）")
def show_things(ctx) -> str:
    return "\n".join(f"- {x.get('name') or '没名字'}（{x['program']}，{x['kind']}）：{x['how']}"
                     for x in _memory(ctx)["things"]) or "还没记着画面上的东西"


def _lesson(ctx, a: dict) -> tuple[str, int, dict]:
    """（存在哪个名下, 第几条, 那一条）。"""
    words, program = str(a.get("words") or "").strip(), str(a.get("program") or "").strip()
    store = ctx.st.app.lesson_store
    if store is None:
        raise ValueError("这里没有接记忆")
    rows = [(p, i, x) for p in store.names() if not program or program in p for i, x in enumerate(store.load(p))]
    hits = [r for r in rows if words and words in f"{r[2].get('situation', '')} {r[2].get('action', '')}"]
    if len(hits) != 1:
        shown = "；".join(f"{p}：{x.get('situation', '')} → {x.get('action', '')}" for p, _, x in hits[:4])
        raise ValueError(f"有好几条对得上：{shown}。words 写长一点，分不出就 ask_user" if hits
                         else f"没找到带「{words}」的本事（先查 lessons）")
    return hits[0]


@command("lesson.forget", "忘掉学会的一条本事（做法不对、不想要了），能撤销", params={
    "properties": {"words": WORDS, "program": PROGRAM}, "required": ["words"]})
def forget_lesson(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    program, i, x = _lesson(ctx, a)
    kept = kept_of(ctx, (ctx.st.app.lesson_store, program))
    route(memory.unlearn, program, i, ctx.request)
    _told(ctx)
    return Done([{"label": "忘掉一条本事", "before": f"{x.get('situation', '')} → {x.get('action', '')}", "after": ""}],
                "忘掉了这一条", lambda: put_back(ctx, kept))


@command("lesson.edit", "改学会的一条本事：遇到什么、怎么做", params={"properties": {
    "words": WORDS, "program": PROGRAM, "situation": {"type": "string", "description": "改成：遇到什么"},
    "action": {"type": "string", "description": "改成：怎么做"}}, "required": ["words"]})
def edit_lesson(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    program, i, x = _lesson(ctx, a)
    new = {k: str(a.get(k) or x.get(k) or "") for k in ("situation", "action")}
    kept = kept_of(ctx, (ctx.st.app.lesson_store, program))
    route(memory.reword, program, i, memory.Lesson(**new), ctx.request)
    _told(ctx)
    return Done([{"label": "改一条本事", "before": f"{x.get('situation', '')} → {x.get('action', '')}",
                  "after": f"{new['situation']} → {new['action']}"}], "改好了", lambda: put_back(ctx, kept))


def _thing(ctx, a: dict) -> dict:
    name, program = str(a.get("name") or "").strip(), str(a.get("program") or "").strip()
    rows = [x for x in _memory(ctx)["things"] if not program or program in x["program"]]
    hits = [x for x in rows if x.get("name") == name] or [x for x in rows if name and name in (x.get("name") or "")]
    if len(hits) != 1:
        near = fuzzy.hint(name, fuzzy.rank(name, [x.get("name") or "" for x in rows], limit=3))
        raise ValueError(f"没记着「{name}」" + (f"。{near}" if near else "（先查 things）") if not hits else
                         "有好几样对得上：" + "、".join(f"{x['program']} 的{x['name']}" for x in hits[:5]) + "，写上 program")
    return hits[0]


@command("thing.edit", "改画面上一样东西：叫什么、是哪一类（用户说了算，程序不会改回去）", params={"properties": {
    "name": THING, "program": PROGRAM, "title": {"type": "string", "description": "改叫什么"},
    "kind": {"type": "string", "enum": ["奖励", "障碍", "危险", "敌人", "没用的"]}}, "required": ["name"]})
def edit_thing(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    x = _thing(ctx, a)
    if not a.get("title") and not a.get("kind"):
        raise ValueError("title（改叫什么）、kind（哪一类）至少写一个")
    kept = kept_of(ctx, (ctx.st.app.thing_store, x["program"]))
    route(memory.edit_thing, x["program"], x["id"], memory.ThingEdit(kind=a.get("kind"), name=a.get("title")), ctx.request)
    _told(ctx)
    return Done([{"label": f"{x['program']} 画面上的东西", "before": f"{x['name']}（{x['kind']}）",
                  "after": f"{a.get('title') or x['name']}（{a.get('kind') or x['kind']}）"}],
                "改好了", lambda: put_back(ctx, kept))


@command("thing.forget", "不再记画面上的一样东西，能撤销", params={"properties": {"name": THING, "program": PROGRAM},
                                                          "required": ["name"]})
def forget_thing(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    x = _thing(ctx, a)
    kept = kept_of(ctx, (ctx.st.app.thing_store, x["program"]))
    route(memory.drop_thing, x["program"], x["id"], ctx.request)
    _told(ctx)
    return Done([{"label": f"{x['program']} 画面上的东西", "before": x["name"], "after": ""}], f"不记「{x['name']}」了",
                lambda: put_back(ctx, kept))


@command("memory.edit", "把记着的一件事改个说法", params={"properties": {
    "value": {"type": "string", "description": "记着的那句，或其中几个字（先查 memory）"},
    "new": {"type": "string", "description": "改成什么"}}, "required": ["value", "new"]})
def edit_fact(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    store = store_of(ctx)
    items = store.load()
    hits = [i for i, x in enumerate(items) if x.get("content") == a["value"]] \
        or [i for i, x in enumerate(items) if a["value"] in x.get("content", "")]
    if len(hits) != 1:
        raise ValueError("没记着这件事（先查 memory）" if not hits else "有好几件对得上，value 写长一点")
    kept = kept_of(ctx, (store, ""))
    route(memory.reword_fact, hits[0], memory.Fact(content=a["new"]), ctx.request)
    _told(ctx)
    return Done([{"label": "记忆", "before": items[hits[0]]["content"], "after": a["new"]}], "改好了",
                lambda: put_back(ctx, kept))


SWITCHES = {"remember": "记住关于用户的事", "learn": "学做事的经验"}


@command("memory.switch", "开关：以后还要不要自动记住用户说的事、自动学做事的经验", params={"properties": {
    "what": {"type": "string", "enum": list(SWITCHES), "enumNames": list(SWITCHES.values())},
    "on": {"type": "boolean", "description": "true 开，false 关"}}, "required": ["what", "on"]})
def switch(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import memory
    what, on = a["what"], a["on"]
    old = bool(getattr(ctx.st.app.config.assistant, what))
    if old == on:
        return Done([], f"「{SWITCHES[what]}」本来就{'开着' if on else '关着'}")

    def flip(v: bool) -> None:
        route(memory.switches, memory.Switches(**{what: v}), ctx.request)
        _told(ctx)
    flip(on)
    return Done([{"label": SWITCHES[what], "before": "开" if old else "关", "after": "开" if on else "关"}],
                f"「{SWITCHES[what]}」{'打开' if on else '关掉'}了", lambda: flip(old))
