"""助手窗本身（每一页右下角那个）：打开、收起、聊天窗里的卡片按钮。"""
from __future__ import annotations

from cyber_worker.engine import fuzzy
from cyber_worker.studio.commands import Done, command, page_command, route

page_command("assistant.open", "打开助手窗（页面上「让助手新建」这类按钮），提示语放进输入框", agent=False, params={
    "properties": {"hint": {"type": "string", "description": "输入框里的灰字提示"}}})


page_command("assistant.window", "打开或收起助手窗（右下角这个聊天窗）", instant=True, params={"properties": {
    "open": {"type": "boolean", "description": "true 打开，false 收起"}}, "required": ["open"]})


page_command("voice.talk", "开始或挂断语音对话（一直听着、来回说，随时能打断；用户说「我们语音聊」「挂了吧」）",
             instant=True, params={"properties": {
    "on": {"type": "boolean", "description": "true 开始，false 挂断"}}, "required": ["on"]})


@command("action.undo", "撤销刚才在这个软件里改的、删的、清掉的一处（用户说「撤销」「改回去」「刚才那个不要了」）", params={
    "properties": {"id": {"type": "string", "description": "页面上用的编号；不写 = 最近一处"}}})
def undo(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import persona
    last, _ = ctx.latest()
    cid = a.get("id") or last
    if not cid:
        raise ValueError("没有能撤销的：还没改过什么，或者工作室重启过")
    what = ctx.changed.get(cid, "")
    route(persona.undo, cid, ctx.request)
    return Done([], f"撤销了：{what}" if what and not a.get("id") else "撤销了")


@command("worker.focus", "几个帮手同时在干活时，换成看其中一个（直播窗、进度换成它的）", instant=True, params={"properties": {
    "name": {"type": "string", "description": "帮手的名字，或它在做的事里的几个字"}}, "required": ["name"]})
def focus(ctx, a: dict) -> Done:
    rows = [(w["id"], " ".join([w["short"], w["title"], (w["run"] or {}).get("objective") or ""]), w["short"] or w["title"])
            for w in (ctx.st.live.state() or {}).get("workers") or []]
    hits = [r for r in rows if a["name"].strip() and a["name"].strip() in r[1]]
    if len(hits) != 1:
        raise ValueError("帮手有：" + "、".join(str(r[2]) for r in rows) if rows else "现在没有帮手在干活")
    ctx.st.live.focus(hits[0][0])
    return Done([], f"换成看「{hits[0][2]}」了")


# ---------- 聊天里「下载的文件」卡片 ----------
UNDONE = ("failed", "stopped")  # 能再下一次的
FILE = {"properties": {"name": {"type": "string", "description": "文件名或其中几个字；不写 = 最近下的那个"},
                       "id": {"type": "string", "description": "页面上用的编号，不用写"}}}


def _file(ctx, a: dict, *status: str) -> str:
    """说的是哪个文件：页面给编号；助手给名字，在聊天里的下载卡片上找（新的先看）。status：只要这些状态的。"""
    if a.get("id"):
        return str(a["id"])
    rows = [r for r in ctx.st.live.file_rows() if not status or r.get("status") in status]
    name = str(a.get("name") or "").strip()
    hits = [r for r in rows if name in str(r.get("name") or "")] if name else rows[:1]
    if not hits:
        near = fuzzy.hint(name, fuzzy.rank(name, [str(r.get("name") or "") for r in rows], limit=3)) if name else ""
        raise ValueError(f"聊天里下载的文件没有对得上的{'：' + near if near else ''}")
    if len({r["id"] for r in hits}) > 1 and not any(r.get("name") == name for r in hits):
        raise ValueError("有好几个对得上：" + "、".join(str(r.get("name")) for r in hits[:5]) + "，分不出就 ask_user")
    return str(next((r for r in hits if r.get("name") == name), hits[0])["id"])


@command("file.open", "用默认程序打开助手下好的一个文件", params=FILE)
def file_open(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import files
    route(files.open_file, ctx.request, _file(ctx, a, "done"))
    return Done([], "打开了")


@command("file.reveal", "在文件夹里显示助手下好的一个文件", params=FILE)
def file_reveal(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import files
    route(files.reveal_file, ctx.request, _file(ctx, a, "done"))
    return Done([], "在文件夹里打开了")


@command("file.stop", "停下正在下的一个文件", params=FILE)
def file_stop(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import files
    route(files.stop, ctx.request, _file(ctx, a, "going"))
    return Done([], "停下了")


@command("file.retry", "没下成的文件再下一次", params=FILE)
def file_retry(ctx, a: dict) -> Done:
    import asyncio

    from cyber_worker.studio.routes import files
    row = asyncio.run(files.retry(ctx.request, _file(ctx, a, *UNDONE)))  # 路由是异步的（要等浏览器接手）；命令在工作线程里跑
    return Done([], "又开始下了", data=row)


# ---------- 聊天记录 ----------
BUSY = "还有别的活在做，等做完再清"
CLEARED = "chat"  # 清空在撤销清单里的编号：只留最近一次


def _restore(ctx) -> None:
    """放回清掉的聊天记录；助手自己在做的，等它交差以后再放（不然正画着的这一轮会被重画冲掉）。"""
    def go() -> None:
        if ctx.st.live.clear_undo():
            ctx.st.hub.publish({"type": "chat_restored"})
    if not ctx.st.live.can_restore_chat():
        raise ValueError("没有能放回来的聊天记录")
    if not ctx.st.live.at_end(go):
        go()


@command("chat.clear", "清空聊天记录（这个聊天窗里说过的话都清掉，能撤销；记忆和学会的本事不动）", instant=True)
def chat_clear(ctx, a: dict) -> Done:
    live = ctx.st.live
    if live.others_busy():
        raise ValueError(BUSY)

    def go(force: bool = True) -> bool:
        if not live.clear_chat(force):
            return False
        ctx.remember(CLEARED, "清空聊天记录", lambda: _restore(ctx))
        ctx.st.hub.publish({"type": "chat_cleared"})
        return True
    if live.at_end(go):  # 助手自己清：先把「好，清了」说出来，交差以后再清
        return Done([], "你这句回答说完就清，直接交差：回一句「好，清了」，不用再做别的")
    if not go(force=False):
        raise ValueError(BUSY)
    return Done([], "聊天记录清空了")


@command("chat.clear_undo", "把刚清空的聊天记录放回来（撤销清空）")
def chat_clear_undo(ctx, a: dict) -> Done:
    _restore(ctx)
    ctx.changes.pop(CLEARED, None)
    return Done([], "聊天记录放回来了")
