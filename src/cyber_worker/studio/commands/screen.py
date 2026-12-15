"""这台电脑屏幕的命令：黑屏 / 亮回来（辅助程序 cover/blackout.swift）。"""
from __future__ import annotations

import sys

from cyber_worker.studio import cover
from cyber_worker.studio.commands import Done, command


def _mac(ctx) -> str | None:
    return None if sys.platform == "darwin" else "黑屏现在只有 macOS 上能用"


def _dark(ctx) -> str | None:
    return _mac(ctx) or (None if cover.blackout_running(ctx.st.user_data) else "屏幕现在没黑着")


@command("screen.dark", "黑屏：把这台电脑的所有屏幕调成全黑，别人看不到屏幕上的东西；屏幕其实开着，助手照常干活、录像照常录。"
         "有人动一下鼠标或按任意键就亮回来。用户说黑屏、息屏、关屏幕、别让人看到屏幕这类话时用",
         when=_mac, instant=True)
def dark(ctx, a: dict) -> Done:
    user_data = ctx.st.user_data
    if cover.blackout_running(user_data):
        return Done([], "屏幕已经是黑的了")
    if not cover.blackout_on(user_data):
        raise ValueError("黑屏的辅助程序还没准备好，过半分钟再说一次")
    return Done([], "屏幕黑了，动一下鼠标或按任意键就亮回来", undo=lambda: cover.blackout_off(user_data))


@command("screen.light", "屏幕亮回来：取消黑屏。用户不在电脑前（比如在手机上说）要把屏幕点亮时用",
         when=_dark, instant=True)
def light(ctx, a: dict) -> Done:
    if not cover.blackout_off(ctx.st.user_data):
        raise ValueError("屏幕现在没黑着")
    return Done([], "屏幕亮回来了")
