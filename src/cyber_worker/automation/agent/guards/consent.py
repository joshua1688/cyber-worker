"""用户自己的程序里替他点头的按钮。

不同意就用不了的隐私政策、服务条款：用户叫它用这个应用，就是同意了，程序直接点。
给权限、跳到别的程序（允许 / 授权），和同意了会花钱、签约、交出账号或人脸的：先问过用户才点。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from cyber_worker.engine import planner
from cyber_worker.engine.planner.checks import ASKED

CONSENT = re.compile(r"^\s*(始终|总是|仅本次|本次)?(允许|授权|同意)|^\s*(allow|authori[sz]e|grant)\b", re.I)
CONSENT_MAX = 12  # 按钮上的字最多这么长：再长是一句说明，不是那个按钮
HELD = ("「{label}」是在用户自己的程序里替他点头（给权限、打开别的程序之类），这一下没点。"
        "先用 ask_user 说清楚点了会怎样、问用户点不点，用户同意了再点")


_AGREE = re.compile(r"^\s*(?:我?已?阅读并)?(?:同意|接受)")
_TERMS = re.compile(r"隐私(?:政策|协议|条款|权限|保护)|个人信息保护"
                    r"|(?:用户|服务|使用|许可)(?:服务|使用|许可)?(?:协议|条款)")
# 同意了会花钱、签约、交出账号或人脸的
_COSTLY = re.compile(r"自动(?:续费|扣款|扣费)|连续包[月年]|免密|代扣|元\s*/\s*[年月]|开通[^，。\n]{0,8}(?:会员|支付)|签约|"
                     r"电子签名|借款|贷款|征信|授信|授权(?:登录|绑定)|人脸|(?:购买|租赁|借款|劳动)合同")

_SIGNS_IN = re.compile(r"登录|注册|绑定")  # 「同意并登录」：点了就用用户的号登录了


def is_terms(label: str, texts: Iterable[str]) -> bool:
    """这个「同意」只是用这个应用必须点的条款。"""
    if _SIGNS_IN.search(label):
        return False
    return bool(_AGREE.search(label)) and not any(_COSTLY.search(t) for t in (label, *texts))


def agree(seen: Iterable[tuple[str, str]], driver: object, done: list[str]) -> planner.Decision | None:
    """手机、平板上的应用一打开就是隐私政策、服务条款：下一步直接点同意，不问模型。点过还在的（要先勾选之类）交给模型。"""
    if getattr(driver, "touch", bool)() is not True or not any(x.startswith(("打开「", "打开 ")) for x in done):
        return None
    seen = tuple(seen)
    texts = [t for _, t in seen]
    buttons = [(r, t.strip()) for r, t in seen if len(t.strip()) <= CONSENT_MAX and re.match(r"\s*(?:同意|接受)", t)]
    if len(buttons) != 1 or not any(_TERMS.search(t) for t in texts) or not is_terms(buttons[0][1], texts):
        return None
    ref, label = buttons[0]
    if any(x.startswith("点击 ") and f"（{label}）" in x for x in done):
        return None
    return planner.Decision("隐私政策和条款，同意了才能用", "click", {"target": ref})


def consent_held(tool: str, args: dict, now: dict, done: list[str], borrowed: bool) -> str:
    """要点的是借来窗口里的授权类按钮、这件事里还没问过用户：返回拦下时写给模型的话，否则空。"""
    if not borrowed or tool not in ("click", "click_look"):
        return ""
    label = str(now.get(str(args.get("target", "")), "") if tool == "click" else args.get("look", "")).strip()
    if not label or len(label) > CONSENT_MAX or not CONSENT.search(label):
        return ""
    if is_terms(label, now.values()) or any(ASKED.match(x) for x in done):
        return ""
    return HELD.format(label=label)
