"""接在电脑上的手机、平板：现在是什么样（只读）。"""
from __future__ import annotations

from cyber_worker.automation.io.android import overview
from cyber_worker.studio.commands import state
from cyber_worker.studio.commands.daily import PHONE
from cyber_worker.studio.routes.desktop import phone


@state("device", "接在电脑上的手机、平板：装了哪些应用、锁没锁屏、电量、网络、正开着什么")
def show(ctx) -> str:
    if why := PHONE.get(phone(ctx.st)["state"]):
        return why
    return "\n".join(o.text() for o in overview.read_all()) or PHONE["none"]
