"""助手窗本身（每一页右下角那个）：打开、收起、聊天窗里的卡片按钮。"""
from __future__ import annotations

from cyber_worker.studio.commands import Done, command, page_command, route

page_command("assistant.open", "打开助手窗（页面上「让助手新建」这类按钮），提示语放进输入框", agent=False, params={
    "properties": {"hint": {"type": "string", "description": "输入框里的灰字提示"}}})


@command("action.undo", "撤销助手刚改的一处（聊天里「设置改了」卡片上的「撤销」）", agent=False, params={
    "properties": {"id": {"type": "string", "description": "那张卡片的编号"}}, "required": ["id"]})
def undo(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import persona
    route(persona.undo, a["id"], ctx.request)
    return Done([], "撤销了")


# ---------- 聊天里「下载的文件」卡片 ----------
FILE = {"properties": {"id": {"type": "string", "description": "下载那一行的编号"}}, "required": ["id"]}


@command("file.open", "用默认程序打开助手下好的一个文件", agent=False, params=FILE)
def file_open(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import files
    route(files.open_file, ctx.request, a["id"])
    return Done([], "打开了")


@command("file.reveal", "在文件夹里显示助手下好的一个文件", agent=False, params=FILE)
def file_reveal(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import files
    route(files.reveal_file, ctx.request, a["id"])
    return Done([], "在文件夹里打开了")


@command("file.stop", "停下正在下的一个文件", agent=False, params=FILE)
def file_stop(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import files
    route(files.stop, ctx.request, a["id"])
    return Done([], "停下了")


@command("file.retry", "没下成的文件再下一次", agent=False, params=FILE)
def file_retry(ctx, a: dict) -> Done:
    import asyncio

    from cyber_worker.studio.routes import files
    row = asyncio.run(files.retry(ctx.request, a["id"]))  # 路由是异步的（要等浏览器接手）；命令在工作线程里跑
    return Done([], "又开始下了", data=row)


# ---------- 聊天记录 ----------
def _idle(ctx) -> str | None:
    return "等手上的活干完再清" if ctx.st.live.busy() else None


@command("chat.clear", "清空助手窗里的聊天记录（记忆和学会的本事不动）", agent=False, when=_idle)
def chat_clear(ctx, a: dict) -> Done:
    if not ctx.st.live.clear_chat():
        raise ValueError("等手上的活干完再清")
    ctx.st.hub.publish({"type": "chat_cleared"})
    return Done([], "聊天记录清空了")


@command("chat.clear_undo", "撤销刚才的清空聊天记录", agent=False)
def chat_clear_undo(ctx, a: dict) -> Done:
    if not ctx.st.live.clear_undo():
        raise ValueError("没有能撤销的")
    ctx.st.hub.publish({"type": "chat_restored"})
    return Done([], "聊天记录放回来了")
