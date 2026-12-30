"""用户说了在哪儿看，助手中途换了办法（没点进去、改上网搜）：回答后面照实说一句，由程序写，不靠模型记得说。"""
from __future__ import annotations

import re
from collections.abc import Sequence

from cyber_worker.engine.planner.app_first import picked_web
from cyber_worker.engine.planner.checks import FETCHED, SEARCHED

_SAID = re.compile(r"上网|网上|网页|搜到|搜索")  # 回答里自己说过了
_ON_DEVICE = re.compile(r"(?:手机|平板)(?:上|里)")
_OPENED = re.compile(r"^(?:重新)?打开「([^」]+)」")


def _looked_up(done: Sequence[str]) -> bool:
    """上网搜到、读到了东西（没成的不算）。"""
    return any((x.startswith(SEARCHED) and " 条结果" in x) or (x.startswith(FETCHED) and " 失败" not in x[:200]) for x in done)


def told(request: str, answer: str, done: Sequence[str]) -> str:
    """要补的一句；没换办法、用户自己让上网查的、回答里说过的是空的。"""
    if picked_web(request) or _SAID.search(answer) or not _ON_DEVICE.search(request):
        return ""
    apps = [m[1] for x in done if (m := _OPENED.match(x)) and "失败" not in x[:40]]
    asked = next((a for a in apps if a.rsplit(" ", 1)[-1] in request), "")
    if not _looked_up(done):
        return ""
    if not asked:
        return "这次没有在你说的那台设备上看，上面的内容是上网查的。"
    return f"上面有一部分是上网查的，不是在「{asked}」里看的。"
