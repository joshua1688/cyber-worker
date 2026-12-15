"""审核：等你确认的回复，发出去 / 不回。"""
from __future__ import annotations

import datetime
import re
from pathlib import Path

from cyber_worker.engine.review import meta_of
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
JUST = 30 * 60  # 助手刚写好、刚问过你要不要发的那条：多久以内你说「发」就是说它
AFFIRM = re.compile(r"发|可以|行|好|确认|没问题|就这样")


def just_written(review, item, said: str) -> bool:
    """你的话里没点名，但这条是助手刚写好、刚问你的（最新一条），你回的是要发：算点了名。"""
    if item.source != "assistant" or not AFFIRM.search(said):
        return False
    newest = max((i.id for i in review.queue.items(("pending",)) if i.source == "assistant"), default=None)
    try:
        age = (datetime.datetime.now() - datetime.datetime.fromisoformat(item.created_at)).total_seconds()
    except ValueError:
        return False
    return newest == item.id and age <= JUST


@command("review.send", "把审核里的一条发出去。只发用户点了名的那条（说了编号或对方名字）；"
         "说「都发了」这类笼统的，先 ask_user 把要发的列出来", risk="send", params={
             "properties": {"id": ID, "text": {"type": "string", "description": "用户改过的字，不改不写"},
                            "now": {"type": "boolean", "description": "代聊的条目本来要等几分钟再发；用户说现在就发才写 true"},
                            "at": {"type": "string", "description": "定时发：20:00（今天，过了就明天）或 2026-12-11 08:30"}},
             "required": ["id"]})
def send(ctx, a: dict) -> Done:
    review, item = pending(ctx, a)
    said = ctx.said
    who = item.to.split(" · ")[-1].strip()
    named = (re.search(rf"(?:#|第|^|\D){item.id}(?:条|号|\D|$)", said) or (who and who in said) or item.to in said
             or just_written(review, item, said))
    if not named and not ctx.clicked:  # 用户没点名这一条：是模型自己挑的，不能替他发（页面上点的就是点了名）
        raise ValueError(f"用户没说要发第 {item.id} 条（给「{item.to}」）：先用 ask_user 把要发的列出来，用户点了再发")
    text = str(a.get("text") or "").strip() or None
    got = review.approve(item.id, text, at_once=bool(a.get("now")), at=str(a.get("at") or ""))
    text = (got.final or got.draft).strip()
    if got.send_after and a.get("at"):
        when = f"，{got.send_after[5:10].replace('-', '月')}日 {got.send_after[11:16]} 再发"
    else:
        when = f"，{got.send_after[11:16]} 再发（不秒回）" if got.send_after else "，马上另开一件事去发"
    # 这里只是排上了，真发是另一件事：话要说清「还没发出去」，免得交差时说成「发好了」
    return Done([{"label": "发出去", "before": "", "after": f"给「{item.to}」：{text}"}],
                f"第 {item.id} 条确认了，还没发出去{when}，发完了会另外告诉你（给「{item.to}」：{text}）")


@command("review.now", "确认过、还在等几分钟再发的那条（代聊不秒回）：现在就发", risk="send",
         params={"properties": {"id": ID}, "required": ["id"]})
def hurry(ctx, a: dict) -> Done:
    review = getattr(ctx.st, "review", None)
    if review is None:
        raise ValueError("这里没有接审核")
    item = review.hurry(int(a["id"]))
    return Done([], f"第 {item.id} 条（给「{item.to}」）现在就发")


@command("review.skip", "审核里的一条不回", params={"properties": {
    "id": ID, "reason": {"type": "string", "description": "不该回 / 不像我 / 跳过，默认跳过"}}, "required": ["id"]})
def skip(ctx, a: dict) -> Done:
    review, item = pending(ctx, a)
    reason = str(a.get("reason") or "跳过")
    review.reject(item.id, reason)
    return Done([{"label": "不回", "before": "", "after": f"给「{item.to}」的那条（{reason}）"}],
                f"第 {item.id} 条不回了（{reason}）",
                lambda: review.queue.update(item.id, status="pending", reason="", decided_at=""))


@command("review.edit", "审核里没发的那条改一下：字、标题、话题，去掉或调顺序配的图 / 视频", params={"properties": {
    "id": ID, "text": {"type": "string", "description": "改成的正文"},
    "title": {"type": "string", "description": "改成的标题（帖子）"},
    "tags": {"type": "array", "items": {"type": "string"}, "description": "改成的话题，不带 #"},
    "drop": {"type": "integer", "description": "去掉第几个配的图 / 视频（从 0 数）"},
    "move": {"type": "object", "description": "调顺序：把第 from 个挪到第 to 个的位置（都从 0 数），发出去照新顺序",
             "properties": {"from": {"type": "integer"}, "to": {"type": "integer"}}}}, "required": ["id"]})
def edit(ctx, a: dict) -> Done:
    review, item = pending(ctx, a)
    before = meta_of(item)
    media = None
    if a.get("drop") is not None:
        media = list(before.get("media") or [])
        n = int(a["drop"])
        if not 0 <= n < len(media):
            raise ValueError("没有这一个")
        media.pop(n)
    if isinstance(a.get("move"), dict):
        media = list(media if media is not None else before.get("media") or [])
        src, dst = int(a["move"].get("from", -1)), int(a["move"].get("to", -1))
        if not (0 <= src < len(media) and 0 <= dst < len(media)):
            raise ValueError("没有这一个")
        media.insert(dst, media.pop(src))
    tags = a.get("tags")
    got = review.edit(item.id, text=a.get("text"), title=a.get("title"),
                      tags=list(tags) if isinstance(tags, list) else None, media=media)
    old_final, old_meta = item.final, item.meta
    return Done([], f"第 {item.id} 条改好了", lambda: review.queue.update(item.id, final=old_final, meta=old_meta),
                data={"media": meta_of(got).get("media") or []})


@command("review.media_where", "审核那条配的第几个图 / 视频在视频页的哪一栏（卡片上点了跳过去用视频页的播放器放）",
         params={"properties": {"id": ID, "n": {"type": "integer", "description": "第几个配的图 / 视频（从 0 数）"}},
                 "required": ["id"]}, agent=False)
def media_where(ctx, a: dict) -> Done:
    from cyber_worker.flow.agent.tools.post import kind_of, preview_path
    from cyber_worker.flow.media import library
    item = review_of(ctx).queue.get(int(a["id"]))
    path = preview_path(meta_of(item), "media", int(a.get("n") or 0)) if item else None
    if path is None:
        raise ValueError("这个文件不在了")
    path, data = path.resolve(), {"kind": kind_of(path), "tab": "", "id": ""}
    videos = Path(ctx.st.user_data) / "videos"
    for tab, root, folder in (("dl", videos, False), ("cut", library.edits_root(videos), True),
                              ("rec", Path(ctx.st.user_data) / "recordings", False)):
        root = root.resolve()
        if path.is_relative_to(root):  # 视频页的编号：下载的、录像是文件，剪好的是文件夹
            data.update(tab=tab, id=(path.parent if folder else path).relative_to(root).as_posix())
            break
    return Done([], "", data=data)
