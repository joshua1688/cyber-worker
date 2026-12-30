"""给用户看过的卡片写成一句话：进对话历史，也给结果判定看（清单在卡片里时，回答只说「抓了 40 条」）。"""

from __future__ import annotations

from cyber_worker.engine import planner


def shown_cards(cards: list[dict]) -> str:
    """这次给用户看过的卡片，一句话记进对话历史：接着说「把图也加上」「第三个是什么」才知道指的是哪张。"""
    out = []
    for c in cards:
        if c.get("kind") != "show":
            continue
        view = c.get("view")
        items = ([r.get("text") for r in c.get("rows") or []] if view == "list"
                 else [" / ".join(row) for row in c.get("cells") or []] if view == "table"
                 else [g.get("title") for g in c.get("groups") or []] if view == "grid" else [])
        items = [str(x) for x in items if x]
        pics = view in ("grid", "image") or any(r.get("image") or r.get("cover") for r in c.get("rows") or [])
        pics_note = "带图" if pics else "没带图"
        line = f"（给用户看了一张{planner.SHOW_NAMES.get(str(view), '卡片')}「{c.get('heading') or ''}」，{pics_note}"
        if items:
            line += f"，{len(items)} 项：" + "、".join(items[:8]) + ("……" if len(items) > 8 else "")
        out.append(line + "）")
    return "".join("\n" + x for x in out)


_NOT_WORDS = {"type", "kind", "view", "url", "image", "cover", "file", "layout", "ratio", "tone", "lang", "id", "capture"}


def cards_text(cards: list[dict]) -> str:
    """卡片上写给用户看的字，一项一行、表格一行一行带竖线：交差前和回答一起核对。"""
    out: list[str] = []

    def walk(x: object) -> None:
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, dict):
            if isinstance(rows := x.get("rows") or x.get("cells"), list) and rows and all(isinstance(r, list) for r in rows):
                head = [str(c) for c in x.get("columns") or [""] * len(rows[0])]
                out.append("\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
                                      *("| " + " | ".join(map(str, r)) + " |" for r in rows)]) + "\n")
                x = {k: v for k, v in x.items() if k not in ("rows", "cells", "columns")}
            for k, v in x.items():
                if k not in _NOT_WORDS:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk([c for c in cards if c.get("kind") == "show"])
    return "\n".join(out)
