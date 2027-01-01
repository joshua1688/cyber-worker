"""几个工具都用的小函数：画面上的新字、屏幕坐标换算、像人一样拖。"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass

import numpy as np

from cyber_worker.automation.agent.base import (
    Rect,
)

PRESS_GAP = 0.15  # 按完一下留点时间，看得清


NEW_TEXTS = 3  # 一步做完，新出现的字最多记几段
LOST_TEXTS = 5  # 没有新字、只少了这么几段：说出少了哪几段（删掉、恢复、归档的那一条）
LOST_CHARS = 40  # 不见了的字每段最多写多长


NEW_TEXT_CHARS = 24  # 太长的不算（是整段内容，不是结果）


SETTLE = 0.6  # 操作完最多等这么久看界面变不变；一变就走


# 列画面时写在名字里的状态：勾选圈勾没勾、勾选框选没选、按钮灰没灰
_STATE = re.compile(r"^(?P<what>.*?)(?:，|（)(?P<state>勾上了|没勾|已选|没选|灰的)(?=[，）])")


def states_of(texts: Iterable[str]) -> dict[str, str]:
    """{是哪个: 什么状态}。圈后面带的字每次认得不太一样，不算在「是哪个」里。"""
    found = (_STATE.match(t.strip()) for t in texts if t)
    return {m["what"].replace("（", "").strip(): m["state"] for m in found if m}


def flipped(before: Iterable[str], after: Iterable[str]) -> list[str]:
    """这一下之后哪几个的状态变了：「勾选圈第 2 行 勾上了」。圆点、对勾很小，按整个画面的像素比看不出来。"""
    old, new = states_of(before), states_of(after)
    out = [f"{k} {v}" for k, v in new.items() if k in old and old[k] != v]
    texts = {t.strip() for t in after if t}
    return out + [f"{k} 现在能按了" for k, v in old.items() if v == "灰的" and k not in new and k in texts]


def left(eta) -> str:
    """还要多久，给人看的：还要 12 秒 / 还要 3 分钟；算不出给空。"""
    if not isinstance(eta, int | float) or eta <= 0:
        return ""
    return f"还要 {int(eta)} 秒" if eta < 60 else f"还要 {-(-int(eta) // 60)} 分钟"


GRAB_SHARE = 0.2  # 拖到这么多（按时间）时看一眼：要动的东西跟着动了没有（没动 = 没按在能拖的东西上）


POLL_EVERY = 4  # 边拖边等变化（until）时，每发这么多下看一眼画面


DRAG_HOLD = 0.25  # 拖到位后停一下再松手


def human_drag(driver, sleep, x: float, y: float, dx: float, dy: float, steps: int | None = None,
               seconds: float = 0.0, grabbed: Callable[[], bool | None] | None = None,
               until: Callable[[], bool] | None = None) -> tuple[float, float] | None:
    """按着鼠标从 (x, y) 挪 (dx, dy)，走人手的轨迹（human.swipe_path：略带弧度、先快后慢、一路带点手抖，终点准确到位）；
    给了 seconds 就按这么久发完（和直播窗里光标游过去的时间一样，看到的就是实际拖的）。
    grabbed：走到 GRAB_SHARE 时问一次，要动的东西没跟着动（False）就在当下松手，返回 None（没按在能拖的东西上）。
    until：拖过一半以后边拖边隔几下问一次，True 就在当下停住（不停手地试探：一看到变化就收住），返回停在哪；
    前一半不问：按下那一下按钮自己变色也算变化，太早收手就量不出它往哪边动。
    steps 是老参数，不再用（每下的间隔按触屏 / 鼠标的报点频率）。返回停在哪。"""
    import random

    from cyber_worker.automation.act import human
    path = human.swipe_path((x, y), (x + dx, y + dy), random.Random())
    total = sum(dt for _, _, dt in path)
    scale = seconds / total if seconds and total else 1.0
    check = max(1, round(len(path) * GRAB_SHARE))
    for i, (px, py, dt) in enumerate(path, start=1):
        driver.mouse_event("drag", px, py)
        sleep(dt * scale)
        if grabbed is not None and i == check and grabbed() is False:
            driver.mouse_event("up", px, py)
            return None
        if until is not None and len(path) // 2 <= i < len(path) and i % POLL_EVERY == 0 and until():
            return px, py
    return x + dx, y + dy


def shot(driver) -> np.ndarray | None:
    with suppress(Exception):
        return driver.capture()
    return None


def sharp(driver) -> np.ndarray | None:
    """投屏的手机、平板从设备上直接截的原图（整个窗口，比窗口截图清楚）；电脑上的窗口没有。"""
    with suppress(Exception):
        return driver.sharp_capture()
    return None


def same_part(fine: np.ndarray | None, img: np.ndarray, part: np.ndarray, x0: int, y0: int) -> np.ndarray:
    """窗口截图 img 上从 (x0, y0) 裁的那一块，在原图 fine 上的同一块；没有原图就是它自己。"""
    if fine is None:
        return part
    kx, ky = fine.shape[1] / img.shape[1], fine.shape[0] / img.shape[0]
    got = fine[int(y0 * ky):int((y0 + part.shape[0]) * ky), int(x0 * kx):int((x0 + part.shape[1]) * kx)]
    return got if got.size else part


def on_screen(screen: Rect, x: float, y: float) -> tuple[float, float]:
    """屏幕上的点 → 直播画面上的位置（0–1）。"""
    sx, sy, sw, sh = screen
    return ((x - sx) / sw, (y - sy) / sh)


LANDING = 8.0  # 落点当成这么大的一小块（点）


def landing_box(driver, ref: str) -> Rect | None:
    """点这个控件时光标要去的那一小块：驱动挑好的落点（按下去也是那一点）。驱动不挑落点的，就是整个控件。"""
    landing = getattr(driver, "landing", None)
    if landing is None:
        return getattr(driver, "tap_rect", driver.rect)(ref)
    x, y = landing(ref)
    return x - LANDING / 2, y - LANDING / 2, LANDING, LANDING


def new_texts(before: dict, after: dict, flashes: dict | None = None) -> str:
    """这一步做完画面上新出现的短字（计算器显示的结果、弹出的提示）：一串连着做时，中间每一步的结果也看得到，不用停下来看。
    flashes：这一步之后冒出来过的字（字 → {color, gone}）：标上颜色（红字多半是出错），一闪就没了的单独说。"""
    flashes = flashes or {}
    old = set(before.values())
    fresh = [t.strip() for t in after.values() if t and t.strip() and t not in old and len(t.strip()) <= NEW_TEXT_CHARS]
    tag = lambda t: f"{t}（{flashes[t]['color']}）" if flashes.get(t, {}).get("color") else t  # noqa: E731
    fresh = [tag(t) for t in list(dict.fromkeys(fresh))[:NEW_TEXTS]]
    gone = [f"「{t}」" + (f"（{i['color']}）" if i.get("color") else "") for t, i in flashes.items() if i.get("gone")][:NEW_TEXTS]
    now = {t.strip() for t in after.values() if t}
    was = dict.fromkeys(x.strip() for x in before.values() if x) if after else {}
    lost = [t for t in was if t not in now and says_something(t)]
    left = f"（不见了：{'、'.join(t[:LOST_CHARS] for t in lost)}）" if not fresh and 0 < len(lost) <= LOST_TEXTS else ""
    return (f"（新出现：{'、'.join(fresh)}）" if fresh else left) + (f"（一闪就没了：{'、'.join(gone)}）" if gone else "")


VIEWED_MAX = 12000  # 看过的内容最多留多少字给模型
BLOCK_CHARS = 4000  # 这么长的一段算整块长文（日志、命令输出、整篇文章），不占上面的名额
BLOCKS_MAX = 40000  # 整块长文一共最多留多少字
CLIPPED = "…（没显示完）"  # 截断的字后面都带这个记号，读的结果和交差前核对都认它


def off_screen(viewed: dict[str, None], screen) -> tuple[str, ...]:
    """当前画面已经有的不用再说一遍；太多时留最新的，省得模型越读越慢。"""
    now = {text.strip() for _, text in screen}
    kept: list[str] = []
    room, blocks = VIEWED_MAX, BLOCKS_MAX
    for text in reversed([t for t in viewed if t not in now]):
        if len(text) >= BLOCK_CHARS:
            if len(text) > blocks:  # 放不下的留开头，写明没显示完
                text = text[:blocks] + CLIPPED if blocks >= BLOCK_CHARS else ""
            blocks -= len(text)
        else:
            room -= len(text)
            text = text if room >= 0 else ""
        if text:
            kept.append(text)
    return tuple(reversed(kept))


COVERED = "（被挡住，点不到）"  # 控件被压住时写在名字后面


def says_something(text: str) -> bool:
    """这段字要记：两个字以上，或者单独一个汉字、数字（材料「盐」、评分「9」）。单个字母、符号多是图标。"""
    return len(text) >= 2 or "\u4e00" <= text <= "\u9fff" or text.isdigit()


def remember_viewed(viewed: dict[str, None], screen) -> None:
    """记下这件事里看过的字（按看到的先后，重复的不记）。"""
    for _, text in screen:
        text = text.removesuffix(COVERED).strip()  # 能不能点只和当时那一屏有关
        if says_something(text):
            viewed.setdefault(text)


NOT_PLAIN = {"enter", "return", "回车", "esc", "escape"}


HOLD_NOTE = "要发出去之前，用户又说了话：这一步先没做。先看用户补充的话，按新的要求重新决定"


REPEAT_PROGRESS = 5  # 一口气做这么多步以上，卡片上才写「第 i / n 步」


FIND_INLINE = 5  # find 找到这么多处以上，就把每一处的字直接交给模型


FIND_SHOW = 300  # find 一次最多交回多少处


ATTACH_HINT = "要把这些原样给用户：finish 写 attach: \"found\"，result 只写一两句说明，程序把找到的全部原文附在后面，不用你抄"


def device_used(driver) -> dict[str, str]:
    """这件事用着手机、平板：是哪一台、什么系统，记进运行记录；没用是空的。"""
    with suppress(Exception):  # 线刚拔掉之类：记不上不影响这件事
        if driver is not None and driver.touch() is True:
            return {"device": " ".join(x for x in (driver.device_label(), driver.device_system()) if x)}
    return {}


def window_share(driver, screen: Rect | None) -> list[float] | None:
    """正在用的窗口占这块屏的哪一块（左、上、宽、高，0–1，屏外的裁掉）；没有窗口、读不到是 None。"""
    rect = None
    with suppress(Exception):  # 窗口刚关掉之类
        rect = driver.frame()
    if not rect or not screen or screen[2] <= 0 or screen[3] <= 0:
        return None
    left, top = max(0.0, (rect[0] - screen[0]) / screen[2]), max(0.0, (rect[1] - screen[1]) / screen[3])
    right = min(1.0, (rect[0] + rect[2] - screen[0]) / screen[2])
    bottom = min(1.0, (rect[1] + rect[3] - screen[1]) / screen[3])
    if right - left < 0.05 or bottom - top < 0.05:
        return None
    return [round(x, 4) for x in (left, top, right - left, bottom - top)]


def submits(one: dict, seen: dict) -> bool:
    """这一步会把东西发出去 / 提交出去：点「发送」「发表」这类按钮，或按回车。"""
    if not isinstance(one, dict):
        return False
    args = one.get("args") or {}
    if one.get("tool") == "press_key":
        return str(args.get("key", "")).strip().casefold() in NOT_PLAIN - {"esc", "escape"}
    if one.get("tool") != "click":
        return False
    target = str(args.get("target", ""))
    return bool(SUBMIT_LIKE.search(seen.get(target, target)))


def plain_key(one: dict) -> bool:
    """连按时可以不等画面的键：组合键可能是复制粘贴，回车可能发出去，都要看结果。"""
    if not isinstance(one, dict) or one.get("tool") != "press_key":
        return False
    key = str((one.get("args") or {}).get("key", "")).strip().casefold()
    return bool(key) and key not in NOT_PLAIN and ("+" not in key or key == "+")


@dataclass
class Sub:
    """一次多步里的一步。"""

    tool: str
    args: dict
    think: str
    quick: bool = False  # 连按里不是最后一下：只按，不等画面


SUBMIT_LIKE = re.compile(r"发送|发布|发表|提交|注册|报名|领取|保存|好友|下单|确定|确认|send|submit", re.I)
