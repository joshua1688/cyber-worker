"""人格页 › 记忆 › 每个游戏的「规则」一组：看、改（engine/rulebook）。

两处来源合成同一种样子：
  - 规则本（打牌这类按规则模块玩的游戏，玩的时候写进来）；
  - 实时游戏开局看懂的玩法（game/knowledge/<游戏>.observe.json 里的目标、移动键、重来键）。
    这类先合进规则本（你改过的留着），你改的再写回那个文件，游戏控制器下次开局就照着用。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.engine.rulebook import RuleBook, rule

router = APIRouter(prefix="/api/memory/rules")
DIRS = ("up", "down", "left", "right")
ARROWS = {"up": "↑", "down": "↓", "left": "←", "right": "→"}
FROM_ARROW = {v: k for k, v in ARROWS.items()}


class RuleEdit(BaseModel):
    value: Any = None  # 一句话 / 数 / 开关 / 按键（空格隔开）
    option: str | None = None  # 一排选项里的哪一个（这时 on 是开还是关）
    on: bool | None = None


def book_of(request: Request) -> RuleBook | None:
    store = request.app.state.studio.app.rule_store
    return RuleBook(store) if store is not None else None


def _know(request: Request) -> Path:
    return request.app.state.studio.app.config.paths.user_data / "game" / "knowledge"


def key_word(k: str) -> str:
    return ARROWS.get(k, k.upper() if len(k) == 1 else k)


def key_name(w: str) -> str:
    return FROM_ARROW.get(w, w.lower())


def observed(info: dict) -> list[dict]:
    """实时游戏开局看懂的玩法 → 规则本里的几行。"""
    rows = []
    if goal := str(info.get("goal") or "").strip():
        rows.append(rule("goal", "怎么赢", "text", goal))
    mk = info.get("move_keys") or {}
    if all(mk.get(d) for d in DIRS):
        rows.append(rule("move_keys", "移动键", "keys", [key_word(str(mk[d])) for d in DIRS], order="上 下 左 右"))
    for name, k in (info.get("other_keys") or {}).items():
        if k:
            rows.append(rule(f"key:{name}", f"{name}键", "keys", [key_word(str(k))]))
    return rows


def _observe_files(request: Request) -> dict[str, Path]:
    know = _know(request)
    return {f.name.removesuffix(".observe.json"): f for f in know.glob("*.observe.json")} if know.is_dir() else {}


def _write_back(f: Path, entries: list[dict]) -> None:
    """你改过的写回游戏控制器读的那个文件。"""
    try:
        got = json.loads(f.read_text())
    except (OSError, ValueError):
        return
    info = got.setdefault("info", {})
    before = json.dumps(info, ensure_ascii=False, sort_keys=True)
    for e in entries:
        if e.get("by") != "user":
            continue
        if e["key"] == "goal":
            info["goal"] = e["value"]
        elif e["key"] == "move_keys" and len(e["value"]) == len(DIRS):
            info["move_keys"] = {d: key_name(w) for d, w in zip(DIRS, e["value"], strict=True)}
        elif e["key"].startswith("key:") and e["value"]:
            info.setdefault("other_keys", {})[e["key"][4:]] = key_name(e["value"][0])
    if json.dumps(info, ensure_ascii=False, sort_keys=True) != before:
        f.write_text(json.dumps(got, ensure_ascii=False, indent=1))


def everything(request: Request) -> dict[str, list[dict]]:
    """每个游戏的规则：程序名 → 几行。"""
    book = book_of(request)
    if book is None:
        return {}
    for program, f in _observe_files(request).items():
        try:
            info = json.loads(f.read_text()).get("info") or {}
        except (OSError, ValueError):
            continue
        if rows := observed(info):
            _write_back(f, book.offer(program, rows))
    return {p: book.entries(p) for p in book.programs()}


def forget(request: Request, program: str) -> None:
    book = book_of(request)
    if book is not None:
        book.forget(program)


def change(request: Request, program: str, key: str, body: RuleEdit) -> dict:
    """改一行：你改的说了算，以后程序和模型都不会改回去。返回改之前的那行（撤销用）。"""
    book = book_of(request)
    if book is None:
        raise HTTPException(503, "这里没有接记忆")
    try:
        before = next(e for e in book.entries(program) if e["key"] == key)
        if body.option is not None:
            book.set_option(program, key, body.option, bool(body.on))
        else:
            book.set_value(program, key, body.value)
    except (StopIteration, KeyError):
        raise HTTPException(404, "没有这一条，可能已经删了") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    if f := _observe_files(request).get(program):
        _write_back(f, book.entries(program))
    return json.loads(json.dumps(before))


def restore(request: Request, program: str, entry: dict) -> None:
    """撤销：把那一行放回改之前的样子。"""
    book = book_of(request)
    if book is None:
        return
    items = book.entries(program)
    book.store.save([entry if e["key"] == entry["key"] else e for e in items], program)


@router.put("/{program:path}/{key}")
def edit_rule(program: str, key: str, body: RuleEdit, request: Request):
    from cyber_worker.studio.routes import memory
    change(request, program, key, body)
    return memory.everything(request)


