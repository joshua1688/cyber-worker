"""几个工具都用的小函数：画面上的新字、屏幕坐标换算、像人一样拖。"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass

import numpy as np

from cyber_worker.flow.agent.base import (
    Rect,
)

PRESS_GAP = 0.15  # 按完一下留点时间，看得清


NEW_TEXTS = 3  # 一步做完，新出现的字最多记几段


NEW_TEXT_CHARS = 24  # 太长的不算（是整段内容，不是结果）


SETTLE = 0.6  # 操作完最多等这么久看界面变不变；一变就走


def left(eta) -> str:
    """还要多久，给人看的：还要 12 秒 / 还要 3 分钟；算不出给空。"""
    if not isinstance(eta, int | float) or eta <= 0:
        return ""
    return f"还要 {int(eta)} 秒" if eta < 60 else f"还要 {-(-int(eta) // 60)} 分钟"


DRAG_STEPS = 24  # 按住拖过去分多少下（像人：先快后慢）


GRAB_CHECK = 5  # 拖到第几下时看一眼：要动的东西跟着动了没有（没动 = 没按在能拖的东西上）


DRAG_HOLD = 0.25  # 拖到位后停一下再松手


def _human_drag(driver, sleep, x: float, y: float, dx: float, dy: float, steps: int = DRAG_STEPS,
                seconds: float = 0.0, grabbed: Callable[[], bool | None] | None = None) -> tuple[float, float] | None:
    """按着鼠标从 (x, y) 挪 (dx, dy)：先快后慢（ease-out），每下一点点抖动，最后一下正好到位；分成 seconds 秒发完
    （和直播窗里光标游过去的时间一样，看到的就是实际拖的）。挪了一小段后问 grabbed：要动的东西没跟着动（False）
    就停下返回 None（没按在能拖的东西上）。返回停在哪。"""
    import random
    gap = max(0.012, seconds / steps) if seconds else 0.025
    for i in range(1, steps + 1):
        t = 1 - (1 - i / steps) ** 3
        wobble = 0.0 if i == steps else random.uniform(-0.6, 0.6)
        driver.mouse_event("drag", x + dx * t, y + dy * t + wobble)
        sleep(gap)
        if grabbed is not None and i == GRAB_CHECK and grabbed() is False:
            return None
    return x + dx, y + dy


def _shot(driver) -> np.ndarray | None:
    with suppress(Exception):
        return driver.capture()
    return None


def _on_screen(screen: Rect, x: float, y: float) -> tuple[float, float]:
    """屏幕上的点 → 直播画面上的位置（0–1）。"""
    sx, sy, sw, sh = screen
    return ((x - sx) / sw, (y - sy) / sh)


def new_texts(before: dict, after: dict, flashes: dict | None = None) -> str:
    """这一步做完画面上新出现的短字（计算器显示的结果、弹出的提示）：一串连着做时，中间每一步的结果也看得到，不用停下来看。
    flashes：这一步之后冒出来过的字（字 → {color, gone}）：标上颜色（红字多半是出错），一闪就没了的单独说。"""
    flashes = flashes or {}
    old = set(before.values())
    fresh = [t.strip() for t in after.values() if t and t.strip() and t not in old and len(t.strip()) <= NEW_TEXT_CHARS]
    tag = lambda t: f"{t}（{flashes[t]['color']}）" if flashes.get(t, {}).get("color") else t  # noqa: E731
    fresh = [tag(t) for t in list(dict.fromkeys(fresh))[:NEW_TEXTS]]
    gone = [f"「{t}」" + (f"（{i['color']}）" if i.get("color") else "") for t, i in flashes.items() if i.get("gone")][:NEW_TEXTS]
    return (f"（新出现：{'、'.join(fresh)}）" if fresh else "") + (f"（一闪就没了：{'、'.join(gone)}）" if gone else "")


VIEWED_MAX = 12000  # 看过的内容最多留多少字给模型


def off_screen(viewed: dict[str, None], screen) -> tuple[str, ...]:
    """当前画面已经有的不用再说一遍；太多时留最新的，省得模型越读越慢。"""
    now = {text.strip() for _, text in screen}
    kept: list[str] = []
    room = VIEWED_MAX
    for text in reversed([t for t in viewed if t not in now]):
        room -= len(text)
        if room < 0:
            break
        kept.append(text)
    return tuple(reversed(kept))


def remember_viewed(viewed: dict[str, None], screen) -> None:
    """记下这件事里看过的字（按看到的先后，重复的不记）。"""
    for _, text in screen:
        if len(text.strip()) >= 2:
            viewed.setdefault(text.strip())


NOT_PLAIN = {"enter", "return", "回车", "esc", "escape"}


HOLD_NOTE = "要发出去之前，用户又说了话：这一步先没做。先看用户补充的话，按新的要求重新决定"


REPEAT_PROGRESS = 5  # 一口气做这么多步以上，卡片上才写「第 i / n 步」


FIND_INLINE = 5  # find 找到这么多处以上，就把每一处的字直接交给模型


FIND_SHOW = 300  # find 一次最多交回多少处


ATTACH_HINT = "要把这些原样给用户：finish 写 attach: \"found\"，result 只写一两句说明，程序把找到的全部原文附在后面，不用你抄"


def _submits(one: dict, seen: dict) -> bool:
    """这一步会把东西发出去 / 提交出去：点「发送」「发表」这类按钮，或按回车。"""
    if not isinstance(one, dict):
        return False
    args = one.get("args") or {}
    if one.get("tool") == "press_key":
        return str(args.get("key", "")).strip().casefold() in NOT_PLAIN - {"esc", "escape"}
    if one.get("tool") != "click":
        return False
    target = str(args.get("target", ""))
    return bool(_SUBMIT_LIKE.search(seen.get(target, target)))


def _plain_key(one: dict) -> bool:
    """连按时可以不等画面的键：组合键可能是复制粘贴，回车可能发出去，都要看结果。"""
    if not isinstance(one, dict) or one.get("tool") != "press_key":
        return False
    key = str((one.get("args") or {}).get("key", "")).strip().casefold()
    return bool(key) and key not in NOT_PLAIN and ("+" not in key or key == "+")


@dataclass
class _Sub:
    """一次多步里的一步。"""

    tool: str
    args: dict
    think: str
    quick: bool = False  # 连按里不是最后一下：只按，不等画面


_SUBMIT_LIKE = re.compile(r"发送|发布|发表|提交|注册|报名|领取|保存|好友|下单|确定|确认|send|submit", re.I)
