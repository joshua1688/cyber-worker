"""直播窗的命令：我来操作 / 交还、并排 / 居中 / 全屏 / 收起、开播 / 停播。"""
from __future__ import annotations

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.io.android import mirror
from cyber_worker.studio.commands import Done, command
from cyber_worker.studio.routes import stream


def _working(ctx) -> str | None:
    return None if ctx.st.live.busy() else "助手现在没在干活，没有窗口可以交给你"


def _taken(ctx) -> str | None:
    snap = ctx.st.live.state() or {}
    return None if snap.get("taken") or any((w.get("run") or {}).get("taken") for w in snap.get("workers") or []) \
        else "现在没有交给你操作的窗口"


WORKER = {"properties": {"worker": {"type": "string", "description": "哪个帮手，不写 = 正看着的那个"}}}


@command("live.take", "我来操作：助手正在用的窗口挪到用户的屏幕上，助手停手（在画面上按键的后台活比如玩游戏也暂停），"
         "等用户交还。用户想自己来、自己玩一下时用", when=_working, instant=True, params=WORKER)
def take(ctx, a: dict) -> Done:
    try:
        name = ctx.st.live.take_over(a.get("worker", ""))
    except LiveError as e:
        raise ValueError(str(e)) from e
    return Done([], f"「{name}」挪到你的屏幕上了，你来，弄完说一声或者点「你在操作」交还" if name else "已经是你在操作了")


@command("live.give_back", "交还给助手：用户操作完了，窗口挪回去，助手看一眼现在的样子接着做", when=_taken, instant=True,
         params=WORKER)
def give_back(ctx, a: dict) -> Done:
    if not ctx.st.live.hand_back(a.get("worker", "")):
        raise ValueError("现在没有交给你操作的窗口")
    return Done([], "好，我接着来")


def _borrowing(ctx) -> str | None:
    return None if ctx.st.live.has_borrowed() else "直播窗里没有借你的窗口"


@command("live.return_borrowed", "把借用户的窗口还回去：从直播窗放回用户的屏幕，程序不关。用户说「还给我」「放回来」"
         "「窗口还我」时用", when=_borrowing, instant=True)
def return_borrowed(ctx, a: dict) -> Done:
    names = ctx.st.live.return_borrowed()
    if not names:
        raise ValueError("直播窗里没有借你的窗口")
    closed = [n.removesuffix(mirror.CLOSED) for n in dict.fromkeys(names) if n.endswith(mirror.CLOSED)]
    back = [n for n in dict.fromkeys(names) if not n.endswith(mirror.CLOSED)]
    said = [f"「{'、'.join(back)}」放回你的屏幕了"] if back else []
    said += [f"「{'、'.join(closed)}」的投屏关了，设备屏幕亮回来了"] if closed else []
    return Done([], "；".join(said))


@command("live.view", "直播窗怎么摆", scope="page", instant=True, params={
    "properties": {"size": {"type": "string", "enum": ["side", "center", "full", "exit_full", "hide", "show"],
                            "enumNames": ["放旁边（并排小窗）", "居中", "全屏", "退出全屏", "收起", "打开"]}},
    "required": ["size"]})
def view(ctx, a: dict) -> Done:
    return Done([], ctx.page("live.view", a) or "好了")


@command("stream.start", "开播：把直播画面推到直播平台（公开出去）。用户明说要开播才用，拿不准先问", risk="public")
def go_live(ctx, a: dict) -> Done:
    if stream.is_live(ctx.st):
        return Done([], "已经在直播了")
    stream.go_live(ctx.st)
    ctx.st.hub.publish({"type": "stream_go", "on": True})
    return Done([], "开播了")


@command("stream.stop", "停播", instant=True)
def stop_live(ctx, a: dict) -> Done:
    if not stream.is_live(ctx.st):
        return Done([], "现在没在直播")
    stream.stop_live(ctx.st)
    ctx.st.hub.publish({"type": "stream_go", "on": False})
    return Done([], "停播了")
