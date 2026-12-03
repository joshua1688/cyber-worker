"""审核：等你确认的回复，发出去 / 不回。"""
from __future__ import annotations

import re

from cyber_worker.studio.commands import Done, command, state


def review_of(ctx):
    review = getattr(ctx.st, "review", None)
    if review is None:
        raise ValueError("这里没有接审核")
    return review


@state("review", "审核里等着的")
def show(ctx) -> str:
    items = review_of(ctx).queue.items(("pending",))
    return "\n".join(f"- #{i.id} 给「{i.to}」：{i.draft}" + (f"（对方说「{i.said}」）" if i.said else "")
                     for i in items) or "没有等审核的"


def pending(ctx, a: dict):
    review = review_of(ctx)
    try:
        item = review.queue.get(int(a.get("id")))  # type: ignore[arg-type]
    except (TypeError, ValueError) as e:
        raise ValueError("写审核那条的编号 id（先查 review）") from e
    if item is None:
        raise ValueError("审核里没有这一条")
    if item.status != "pending":
        raise ValueError("这一条已经处理过了")
    return review, item


ID = {"type": "integer", "description": "那一条的编号（先查 review）"}


@command("review.send", "把审核里的一条发出去。只发用户点了名的那条（说了编号或对方名字）；"
         "说「都发了」这类笼统的，先 ask_user 把要发的列出来", risk="send", params={
             "properties": {"id": ID, "text": {"type": "string", "description": "用户改过的字，不改不写"}},
             "required": ["id"]})
def send(ctx, a: dict) -> Done:
    review, item = pending(ctx, a)
    said = ctx.said
    who = item.to.split(" · ")[-1].strip()
    named = (re.search(rf"(?:#|第|^|\D){item.id}(?:条|号|\D|$)", said) or (who and who in said) or item.to in said)
    if not named and not ctx.clicked:  # 用户没点名这一条：是模型自己挑的，不能替他发（页面上点的就是点了名）
        raise ValueError(f"用户没说要发第 {item.id} 条（给「{item.to}」）：先用 ask_user 把要发的列出来，用户点了再发")
    text = str(a.get("text") or "").strip() or item.draft
    review.approve(item.id, text)
    return Done([{"label": "发出去", "before": "", "after": f"给「{item.to}」：{text}"}],
                f"第 {item.id} 条已确认发送（给「{item.to}」：{text}），后台马上交给助手去发")


@command("review.skip", "审核里的一条不回", params={"properties": {
    "id": ID, "reason": {"type": "string", "description": "不该回 / 不像我 / 跳过，默认跳过"}}, "required": ["id"]})
def skip(ctx, a: dict) -> Done:
    review, item = pending(ctx, a)
    reason = str(a.get("reason") or "跳过")
    review.reject(item.id, reason)
    return Done([{"label": "不回", "before": "", "after": f"给「{item.to}」的那条（{reason}）"}],
                f"第 {item.id} 条不回了（{reason}）",
                lambda: review.queue.update(item.id, status="pending", reason="", decided_at=""))
