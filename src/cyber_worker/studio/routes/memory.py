"""人格页 › 记忆：它记得的关于你的事、它用软件学会的，能看、能删；新学到的你点「留下」才用。"""

from __future__ import annotations

import json
import re
from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.adapters.skill_store import SkillStore
from cyber_worker.config import save_value
from cyber_worker.engine.lessons import LessonBook, known
from cyber_worker.engine.things import KINDS, ThingBook, how

router = APIRouter(prefix="/api/memory")
CATEGORY = "@"  # 经验存储里，大类的经验用「@大类名」做键，和具体程序分开


class Fact(BaseModel):
    content: str


class Lesson(BaseModel):
    situation: str
    action: str


class Kind(BaseModel):
    category: str


class ThingEdit(BaseModel):
    kind: str | None = None
    name: str | None = None


class Switches(BaseModel):
    remember: bool | None = None
    learn: bool | None = None


_SKILLS: SkillStore | None = None


def _skills() -> SkillStore:
    global _SKILLS
    if _SKILLS is None:
        _SKILLS = SkillStore()
    return _SKILLS


def _kinds(app, programs) -> list[dict]:
    """每个用过的程序按哪一类的做法操作：有自己技能的定死了，其余的（问过模型或按名字猜的）用户能改。"""
    skills, store = _skills(), app.class_store
    out = []
    for name in sorted(set(programs) | set(store.names() if store else ())):
        own = skills.match(name)
        if own:
            out.append({"program": name, "category": own[0].extends, "fixed": True})
            continue
        saved = (store.load(name) or [{}])[0] if store else {}
        key = saved.get("category", "")
        if key not in skills.categories:
            key = (c.key if (c := skills.category_of(name)) else "")
        out.append({"program": name, "category": key, "by_user": saved.get("by") == "user", "fixed": False})
    return out


def _app(request: Request):
    return request.app.state.studio.app


def _stores(request: Request):
    app = _app(request)
    if app.memory_store is None or app.lesson_store is None or app.proposal_store is None:
        raise HTTPException(503, "这里没有接记忆")
    return app.memory_store, app.lesson_store, app.proposal_store


@router.get("")
def everything(request: Request):
    memory, lessons, proposals = _stores(request)
    cfg = _app(request).config.assistant
    learned = [{"program": p, "i": i, **x} for p in lessons.names() if not p.startswith(CATEGORY)
               for i, x in enumerate(lessons.load(p))]
    kept = [{"category": p[1:], "i": i, **x} for p in lessons.names() if p.startswith(CATEGORY)
            for i, x in enumerate(lessons.load(p))]
    pending = [{"category": c, "i": i, **x} for c in proposals.names() for i, x in enumerate(proposals.load(c))]
    things = _things(request)
    return {"remember": cfg.remember, "learn": cfg.learn,
            "about": [{"i": i, "kind": x.get("kind", "fact"), "content": x.get("content", ""), "quote": x.get("quote", ""),
                       "at": x.get("at", "")} for i, x in enumerate(memory.load())],
            "lessons": learned, "kept": kept, "pending": pending,
            "things": things, "thing_kinds": [{"kind": k, "how": v} for k, v in KINDS.items()],
            "apps": _kinds(_app(request), [x["program"] for x in learned] + [t["program"] for t in things]),
            "records": _records(request),
            "categories": [_category(k) for k in _skills().categories]}


# 游戏的纪录：名字、怎么写出来。顺序就是记忆窗口里「纪录」一组的顺序
RECORDS = (("best", "最高纪录", lambda v: f"{v} 分"),
           ("longest", "一局最久", lambda v: f"{v // 60} 分 {v % 60} 秒" if v >= 60 else f"{v} 秒"),
           ("streak", "最多连拿", lambda v: f"{v} 次"), ("rounds", "玩过", lambda v: f"{v} 局"))


def _records(request: Request) -> dict[str, list[dict]]:
    """每个游戏的纪录（游戏控制器每局打完存在 knowledge/<游戏>.observe.json）：记忆窗口里那个游戏表格最上面的「纪录」一组。"""
    know = _app(request).config.paths.user_data / "game" / "knowledge"
    out = {}
    for f in know.glob("*.observe.json") if know.is_dir() else ():
        try:
            recs = json.loads(f.read_text()).get("records") or {}
        except (OSError, ValueError):
            continue
        rows = [{"label": label, "value": show(int(recs[k]["v"])), "at": recs[k].get("at", "")}
                for k, label, show in RECORDS if (recs.get(k) or {}).get("v")]
        if rows:
            out[f.name.removesuffix(".observe.json")] = rows
    return out


def _book(request: Request) -> ThingBook | None:
    store = _app(request).thing_store
    return ThingBook(store) if store is not None else None


def _things(request: Request) -> list[dict]:
    """画面上的东西：每条带上灰字说明；样子按碰过多少排，第一张最清楚 / 最常见。"""
    book = _book(request)
    if book is None:
        return []
    out = []
    for p in book.programs():
        for x in book.items(p):
            looks = [{k: v for k, v in lk.items() if k != "memo"}  # 底层控制器自己的统计不给页面
                     for lk in sorted(x.get("looks", []), key=lambda lk: -lk.get("n", 0))]
            out.append({"program": p, **x, "looks": looks, "how": how(x)})
    return out


def _thing_call(request: Request, fn, *args):
    book = _book(request)
    if book is None:
        raise HTTPException(503, "这里没有接记忆")
    try:
        fn(book, *args)
    except KeyError:
        raise HTTPException(404, "没有这一条，可能已经删了") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return everything(request)


@router.put("/things/{program:path}/{thing_id}")
def edit_thing(program: str, thing_id: str, body: ThingEdit, request: Request):
    """你改的说了算：改类别以后程序不会再拿亲身经历把它改回去。"""
    def go(book):
        if body.kind is not None:
            book.set_kind(program, thing_id, body.kind)
        if body.name is not None:
            book.rename(program, thing_id, body.name)
    return _thing_call(request, go)


@router.delete("/things/{program:path}/{thing_id}")
def drop_thing(program: str, thing_id: str, request: Request):
    return _thing_call(request, lambda b: b.delete(program, thing_id))


@router.post("/things/{program:path}/{thing_id}/split")
def split_thing(program: str, thing_id: str, sig: str, request: Request):
    """一家里某一种样子单独拿出来，自成一行。"""
    return _thing_call(request, lambda b: b.split(program, thing_id, sig))


def _category(key: str) -> dict:
    """一个分类：中文名、父级（侧栏画成树）、本事按哪几组分（表格的分组顺序）。"""
    skills = _skills()
    c = skills.categories[key]
    return {"key": key, "title": skills.title_of(key), "parent": c.extends if c.extends in skills.categories else "",
            "fields": list(c.lesson_fields)}


@router.patch("")
def switches(body: Switches, request: Request):
    app = _app(request)
    for key in ("remember", "learn"):
        value = getattr(body, key)
        if value is None:
            continue
        setattr(app.config.assistant, key, value)
        if app.config_path:
            save_value(app.config_path, "assistant", key, value)
    return everything(request)


def _drop(store, key: str, i: int) -> None:
    items = store.load(key)
    if not 0 <= i < len(items):
        raise HTTPException(404, "没有这一条，可能已经删了")
    store.save([x for n, x in enumerate(items) if n != i], key)


@router.post("/about")
def tell(body: Fact, request: Request):
    """人格页里直接告诉它一件事（「＋ 告诉它一件事」）：和你在助手里说的一样记下。"""
    memory, _, _ = _stores(request)
    text = body.content.strip()[:200]
    if not text:
        raise HTTPException(400, "写点什么再记")
    if any(x.get("content") == text for x in memory.load()):
        raise HTTPException(400, "这件事已经记着了")
    memory.save([*memory.load(), {"kind": "fact", "content": text, "quote": text, "at": date.today().isoformat()}])
    return everything(request)


@router.delete("/about")
def forget_all(request: Request):
    memory, _, _ = _stores(request)
    memory.save([])
    return everything(request)


@router.put("/about/{i}")
def reword_fact(i: int, body: Fact, request: Request):
    """改一件它记得的事的字。"""
    memory, _, _ = _stores(request)
    items = memory.load()
    if not 0 <= i < len(items):
        raise HTTPException(404, "没有这一条，可能已经删了")
    text = body.content.strip()[:200]
    if not text:
        raise HTTPException(400, "写点什么再保存")
    items[i] = {**items[i], "content": text, "updated": date.today().isoformat()}
    memory.save(items)
    return everything(request)


@router.delete("/about/{i}")
def forget(i: int, request: Request):
    memory, _, _ = _stores(request)
    _drop(memory, "", i)
    return everything(request)


@router.delete("/lessons/{program:path}/{i}")
def unlearn(program: str, i: int, request: Request):
    _, lessons, _ = _stores(request)
    _drop(lessons, program, i)
    return everything(request)


@router.put("/lessons/{program:path}/{i}")
def reword(program: str, i: int, body: Lesson, request: Request):
    """改一条经验的字：只改「遇到什么」「怎么做」，验证次数这些留着。"""
    _, lessons, _ = _stores(request)
    items = lessons.load(program)
    if not 0 <= i < len(items):
        raise HTTPException(404, "没有这一条，可能已经删了")
    situation, action = body.situation.strip()[:200], body.action.strip()[:200]
    if not situation or not action:
        raise HTTPException(400, "「遇到什么」和「怎么做」都要写")
    items[i] = {**items[i], "situation": situation, "action": action, "updated": date.today().isoformat()}
    lessons.save(items, program)
    return everything(request)


@router.put("/apps/{program:path}")
def reclassify(program: str, body: Kind, request: Request):
    """用户改一个程序的归类：以后打开它就照这一类的做法，不再按名字猜。"""
    app = _app(request)
    if app.class_store is None:
        raise HTTPException(503, "这里没有接记忆")
    if body.category not in _skills().categories:
        raise HTTPException(400, "没有这一类")
    if _skills().match(program):
        raise HTTPException(400, "这个软件有自己的说明，归类改不了")
    app.class_store.save([{"category": body.category, "by": "user"}], program)
    return everything(request)


@router.delete("/apps/{program:path}")
def forget_app(program: str, request: Request):
    """删掉一个应用的全部记忆：学会的经验、画面上的东西、游戏控制器存下的经历（每一步的记录、世界模型），
    连同它的归类，于是它从记忆列表里消失；以后再用到它会重新归类。
    经验和东西的旧内容留在修改历史里；经历文件挪进回收站。"""
    _, lessons, _ = _stores(request)
    lessons.delete(program)
    book = _book(request)
    if book is not None:
        book.forget_all(program)
    if _app(request).class_store is not None:
        _app(request).class_store.delete(program)
    know = _app(request).config.paths.user_data / "game" / "knowledge"
    files = [f for f in know.glob("*") if f.name.startswith(program + ".")] if know.is_dir() else []
    if files:
        safe = re.sub(r"[^\w-]+", "_", program)[:60]  # 网址这类名字里有斜杠：文件夹名只留安全的字
        trash = _app(request).config.paths.user_data / ".trash" / f"game-{safe}-{datetime.now():%Y%m%d-%H%M%S}"
        trash.mkdir(parents=True, exist_ok=True)
        for f in files:
            f.rename(trash / f.name)
    return everything(request)


@router.post("/pending/{category}/{i}/keep")
def keep(category: str, i: int, request: Request):
    """留下：写进这一类的经验，以后这一类的软件都会照着做。"""
    _, lessons, proposals = _stores(request)
    items = proposals.load(category)
    if not 0 <= i < len(items):
        raise HTTPException(404, "没有这一条，可能已经处理过了")
    item = items[i]
    key, book = CATEGORY + category, LessonBook(lessons)
    entry = {k: item[k] for k in ("situation", "action") if k in item} | {"confirmed": len(item.get("programs", [])) or 1}
    if known(entry, book.items(key)):  # 大类里已经有情况相近的一条：合并（加一次验证），不重复记
        book.add(key, [entry])
    else:
        lessons.save([*lessons.load(key), entry], key)
    proposals.save([x for n, x in enumerate(items) if n != i], category)
    return everything(request)


@router.delete("/pending/{category}/{i}")
def reject(category: str, i: int, request: Request):
    _, _, proposals = _stores(request)
    _drop(proposals, category, i)
    return everything(request)
