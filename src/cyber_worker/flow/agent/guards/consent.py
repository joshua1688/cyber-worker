"""借来的是用户自己的程序：里面的「允许 / 授权 / 同意」是替用户拿主意（给权限、跳到别的程序），先问过用户才点。"""

from __future__ import annotations

import re

from cyber_worker.engine.planner.checks import ASKED

CONSENT = re.compile(r"^\s*(始终|总是|仅本次|本次)?(允许|授权|同意)|^\s*(allow|authori[sz]e|grant)\b", re.I)
CONSENT_MAX = 12  # 按钮上的字最多这么长：再长是一句说明，不是那个按钮
HELD = ("「{label}」是在用户自己的程序里替他点头（给权限、打开别的程序之类），这一下没点。"
        "先用 ask_user 说清楚点了会怎样、问用户点不点，用户同意了再点")


def consent_held(tool: str, args: dict, now: dict, done: list[str], borrowed: bool) -> str:
    """要点的是借来窗口里的授权类按钮、这件事里还没问过用户：返回拦下时写给模型的话，否则空。"""
    if not borrowed or tool not in ("click", "click_look"):
        return ""
    label = str(now.get(str(args.get("target", "")), "") if tool == "click" else args.get("look", "")).strip()
    if not label or len(label) > CONSENT_MAX or not CONSENT.search(label):
        return ""
    if any(ASKED.match(x) for x in done):
        return ""
    return HELD.format(label=label)
