"""连手机的命令：出配对二维码、移除配过对的手机。"""
from __future__ import annotations

from cyber_worker.studio.commands import Done, command, page_command, state
from cyber_worker.studio.phone_access import PAIR_TTL
from cyber_worker.studio.qr_svg import qr_svg


@command("phone.pair", "出一个新的配对二维码（助手窗 ⋯ › 连手机）", agent=False)
def pair(ctx, a: dict) -> Done:
    url = ctx.st.phones.invite()
    if url is None:
        raise ValueError("这台电脑没连上 Wi-Fi 或网线，连上以后再试")
    return Done([], "用手机扫一下", data={"svg": qr_svg(url), "seconds": int(PAIR_TTL)})


page_command("phone.link", "连手机：在电脑的工作室页面上弹出二维码，用户拿手机扫了就能在手机上跟助手聊天、派活"
             "（「我要连手机」「手机怎么连电脑」；要用他的手机做事是 open 加 borrow，不是这个）", instant=True,
             done="二维码在电脑上的工作室页面里弹出来了，手机和电脑连同一个 Wi-Fi，用手机相机扫一下")


@state("phones", "连过这台电脑的手机")
def phones(ctx) -> str:
    return "\n".join(f"- {p.name}" for p in ctx.st.phones.book.all()) or "还没有连过手机"


@command("phone.remove", "移除一台连过的手机：它马上断开，要重新扫码才能再连", risk="delete", params={
    "properties": {"name": {"type": "string", "description": "手机的名字"},
                   "id": {"type": "string", "description": "页面按钮用的编号，不知道就不写"}}})
def remove(ctx, a: dict) -> Done:
    access = ctx.st.phones
    found = [p for p in access.book.all() if p.id == a.get("id") or (a.get("name") and p.name == a["name"])]
    if len(found) != 1:
        raise ValueError("有几台同名的手机，到助手窗 ⋯ › 连手机 里移除" if found else "没有这台手机")
    phone = access.remove(found[0].id)
    return Done([{"label": "连过的手机", "before": found[0].name, "after": ""}], f"「{found[0].name}」移除了",
                undo=(lambda: access.put_back(phone)) if phone else None)
