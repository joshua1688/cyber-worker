"""在画面上动手：点、打字、按键、滚动、拖、悬停、等画面停稳、开程序"""

from __future__ import annotations

import datetime
import random
import re
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace

import numpy as np

from cyber_worker.automation import glide
from cyber_worker.automation.act import human
from cyber_worker.automation.agent import paging
from cyber_worker.automation.agent.background_io import (
    MOVE_TIME,
)
from cyber_worker.automation.agent.base import (
    Driver,
    LiveError,
    ProgramInUse,
    Recorded,
    Rect,
)
from cyber_worker.automation.agent.clock_span import SEEK_HINT, by_clock, jumbled
from cyber_worker.automation.agent.common import (
    DRAG_HOLD,
    HOLD_NOTE,
    NEW_TEXT_CHARS,
    NEW_TEXTS,
    PRESS_GAP,
    REPEAT_PROGRESS,
    SETTLE,
    SUBMIT_LIKE,
    Sub,
    flipped,
    human_drag,
    landing_box,
    new_texts,
    on_screen,
    plain_key,
    states_of,
    submits,
)
from cyber_worker.automation.agent.guards import skim
from cyber_worker.automation.agent.guards.consent import consent_held
from cyber_worker.automation.agent.guards.progress import WAIT_MAX
from cyber_worker.automation.agent.recording import (
    Recording,
)
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.secrets import (
    SECRET_REF,
)
from cyber_worker.automation.agent.state import (
    Run,
    Step,
)
from cyber_worker.automation.agent.tools import confirm_pick, console, pulse, touch_gestures
from cyber_worker.automation.agent.tools.read import (
    END_MARK,
    KEY_GAP,
    SETTLE_POLL,
    card_progress,
)
from cyber_worker.automation.agent.tools.web import (
    READ_MAX,
)
from cyber_worker.automation.observation import scroll_words
from cyber_worker.engine import planner
from cyber_worker.engine.planner.tools import traits
from cyber_worker.engine.planner.tools.screen import IN_USE

AIM_SLACK = 6.0  # 点：要去的地方离光标上次去的那块这么近，算已经在那儿了
GLIDE_KEYS = 40  # 游过去的路线发给页面几个点


EDGE = 24.0  # 程序窗口在虚拟屏上四周至少留这么多点：整个窗口都看得见
STANDARD = (960.0, 620.0)  # 借来的窗口改成这么大（点）：游戏控制器练出来时的画面大小（游戏区约 800 像素宽）


TYPE_GAP = 0.06  # 打字时两个字符之间


TYPE_MAX = 1.5  # 一段字的打字动画最多这么久：再长就打快点，只是看着，不影响对错


QUIT_NOTE = "做完程序就退出了，多半是这一下让它关的。画面看不到了，不要再点，按这件事本来会怎样判断做没做成"


EDGE_LOADS = 20  # 一下滚到头时，最多等这么多批「加载更多」


EDGE_NAMES = {"down": "滚到底", "up": "滚到顶", "left": "滚到最左", "right": "滚到最右"}
# 手机 / 平板上没有滚轮，是手指在划：步骤名照手指走的方向写（往下看 = 手指往上划）
SWIPE_NAMES = {"down": "往上划", "up": "往下划", "left": "往右划", "right": "往左划"}
FINGER_NAMES = {"up": "往上划", "down": "往下划", "left": "往左划", "right": "往右划"}  # swipe：方向就是手指走的方向
SWIPE_EDGE_NAMES = {"down": "划到底", "up": "划到顶", "left": "划到最左", "right": "划到最右"}


EDGE_AMOUNT = 1000  # 存成工作流时「滚到底」记成滚这么多格：回放时一样到底


# 清空、复位一类的按钮：点了没变化，是本来就是空的（计算器已经是 0 再按「全部清除」），等于做到了，连点不用停
_RESET = re.compile(r"(?:全部)?清除|清空|重置|复位|AC|C|CE|Clear(?: All)?|Reset", re.I)


ALREADY_CLEAR = "画面没有变化：本来就是空的，等于已经清好了，接着往下做"


BLIND = "读不到画面上的控件，不知道有没有按上"  # 前后两次都读不到：不能说成「没变化」


WATCH_QUIET = 0.25  # 收得到变化通知时：稳定以后再等这么久没有新变化，才算这一下的结果出完了


ACTIVE_MAX = 3.0  # 动手后字还没变、画面却还在动（加载新网页）：最多等这么久


LOAD_SETTLE = 8.0  # 动手后网页还在加载：最多再等这么久让它加载完


WATCH = 2.5  # 界面变了以后再盯多久（连着两次一样就提前停）：一闪就没的提示也看得到


UNTIL_MAX = 1800.0  # 提前到了等开始：最多等这么多秒，再久该用定时任务


TOGGLE_ON, TOGGLE_OFF = "（已选）", "（没选）"  # 勾选框的状态写在字后面，步骤名和比较时不算
SELECTED_MARK = "（选中）"  # 一排、一列里现在选中的那个


def unmark(text: str) -> str:
    return text.removesuffix(TOGGLE_ON).removesuffix(TOGGLE_OFF).removesuffix(SELECTED_MARK)


def _same_thing(label: str) -> str:
    """比较是不是同一个东西：框里的字、勾选状态本来就会变。"""
    return "输入框" if label.startswith("输入框") else unmark(label)


def target_moved(args: dict, planned: dict, now: dict) -> str:
    """模型决定时看到的控件现在还是不是它。列表滚动、重新排序后，同一个位置可能已经是别的东西（点错人比不点更糟）。"""
    for key in ("target", "to"):
        ref = str(args.get(key) or "")
        if ref not in planned:  # 按字写的目标，到时候按字找
            continue
        was, is_now = planned[ref], now.get(ref)
        if is_now is None or _same_thing(was) != _same_thing(is_now):
            shown = f"现在是「{is_now}」" if is_now is not None else "已经不在画面上了"
            return f"操作 {ref}（{was}）失败：界面变了，它{shown}。看当前画面重新决定"
    return ""


def relocated(args: dict, planned: dict, now: dict) -> tuple[dict, dict]:
    """有的程序每动一下就把控件整个重画，编号全换了，可东西还在原处（棋盘的格子、手里的牌）。
    原来的编号不在了、画面上又只有一个和它同名的，就是它：换成新编号接着做，不算界面变了。
    同名的有好几个就分不清是哪一个，照旧不做。返回（改过的参数, 改过的画面记录）。"""
    for key in ("target", "to"):
        ref = str(args.get(key) or "")
        if ref not in planned or ref in now or not _same_thing(planned[ref]).strip():
            continue
        same = [r for r, label in now.items() if _same_thing(label) == _same_thing(planned[ref])]
        if len(same) == 1:
            args, planned = {**args, key: same[0]}, {**planned, same[0]: now[same[0]]}
    return args, planned


NOT_FOUND = "这台电脑上没找到"  # 打开程序失败里只有这一种该换个叫法再试（其余的照实说）


# 不用屏幕的工具：留着的虚拟屏不因为它们打开直播窗
# 后退 / 前进 / 刷新：各浏览器、Finder 都认的快捷键
NAV_KEYS = {"go_back": ("后退", "cmd+["), "go_forward": ("前进", "cmd+]"), "reload": ("刷新", "cmd+r")}


ENTER_FROM = 0.07  # 光标第一次进触屏时，从离设备画面多远的地方出发（按画面宽算）
SCREEN_GENERAL = {*NAV_KEYS, "list_tabs", "switch_tab", "close_tab", "get_dropdown_options", "select_option", "hold_key"}


def centred(screen: Rect, w: float, h: float) -> tuple[float, float]:
    """窗口在虚拟屏上居中的左上角；比屏幕还大的那一边贴着留边的位置（尽量多露出来）。"""
    sx, sy, sw, sh = screen
    return sx + max(EDGE, (sw - w) / 2), sy + max(EDGE, (sh - h) / 2)


def standard_size(driver: Driver, screen: Rect) -> None:
    """借来的窗口：先搬上虚拟屏（不在你的屏幕上改大小），再改成和助手自己的浏览器一样大（STANDARD），
    画面里的东西和平时一样大；还回去时放回原来的大小。虚拟屏放不下就缩到放得下；不让改大小就照原样。"""
    driver.move_to(screen[0] + EDGE, screen[1] + EDGE)
    w = min(STANDARD[0], screen[2] - 2 * EDGE)
    h = min(STANDARD[1], screen[3] - 2 * EDGE)
    try:
        driver.resize(w, h)
    except LiveError:
        pass


RESIZE_SETTLE = 0.4  # 摆好以后等这么久再量一次：有的窗口改完大小会自己按比例再调（投屏窗口保持平板的宽高比）


def place(driver: Driver, screen: Rect) -> Rect:
    """打开的程序摆到虚拟屏正中，整个窗口都在画面里。放得下：一步搬到正中。
    放不下：先搬上虚拟屏（不在你的屏幕上改大小），缩到放得下，再居中；不让缩就贴着左上角，尽量多露出来。
    摆完窗口自己又改了大小（保持宽高比的窗口）：按新大小再居中一次。"""
    rect = _place(driver, screen)
    time.sleep(RESIZE_SETTLE)
    now = driver.frame()
    if now is not None and (abs(now[2] - rect[2]) > 2 or abs(now[3] - rect[3]) > 2) \
            and now[2] <= screen[2] - 2 * EDGE and now[3] <= screen[3] - 2 * EDGE:
        rect = driver.move_to(*centred(screen, now[2], now[3]))
    return rect


def _place(driver: Driver, screen: Rect) -> Rect:
    room_w, room_h = screen[2] - 2 * EDGE, screen[3] - 2 * EDGE
    now = driver.frame()
    if now is not None and now[2] <= room_w and now[3] <= room_h:
        return driver.move_to(*centred(screen, now[2], now[3]))
    rect = driver.move_to(screen[0] + EDGE, screen[1] + EDGE)
    if rect[2] <= room_w and rect[3] <= room_h:
        return driver.move_to(*centred(screen, rect[2], rect[3]))
    try:
        rect = driver.resize(min(rect[2], room_w), min(rect[3], room_h))
    except LiveError:
        return rect  # 不让改大小：留在左上角
    return driver.move_to(*centred(screen, rect[2], rect[3]))


TONES = (("红字", 0, 18), ("橙字", 18, 40), ("绿字", 70, 170), ("红字", 330, 360))  # 色相范围（度）→ 叫法；蓝、灰的不说


def tone_of(driver, ref: str) -> str:
    """这段字是什么颜色：截它那一块，离背景色最远的那些像素当成字，看色相。只说红、橙、绿（出错 / 提醒 / 成功常用的），
    看不出、灰黑白、蓝的都不说。"""
    try:
        rect, geo = driver.rect(ref), driver.geometry()
        if rect is None:
            return ""
        img = driver.capture()
        k = geo.scale or 1.0
        x0, y0 = max(0, int((rect[0] - geo.x) * k)), max(0, int((rect[1] - geo.y) * k))
        part = img[y0:y0 + max(1, int(rect[3] * k)), x0:x0 + max(1, int(rect[2] * k)), :3].reshape(-1, 3).astype(float)
    except Exception:  # noqa: BLE001 —— 颜色只是参考，取不到就不说
        return ""
    if len(part) < 20:
        return ""
    far = np.linalg.norm(part - np.median(part, axis=0), axis=1)
    ink = part[far >= np.percentile(far, 85)]  # 离背景色最远的一成五：字
    b, g, r = ink.mean(axis=0) / 255  # 截图是 BGR
    hi, lo = max(r, g, b), min(r, g, b)
    if hi - lo < 0.25:  # 灰、黑、白
        return ""
    h = (60 * ((g - b) / (hi - lo)) % 360 if hi == r else 60 * ((b - r) / (hi - lo)) + 120 if hi == g
         else 60 * ((r - g) / (hi - lo)) + 240)
    return next((name for name, a, z in TONES if a <= h < z), "")


_OPEN_VERB = re.compile(r"^(?:请|帮我|你)?(?:打开|启动|用|在|去|进)+")


def said_names(target: str, said: list[str]) -> list[str]:
    """用户原话里包含这个名字的更长的叫法（「打开练习扫雷」里的「练习扫雷」）：模型缩短了名字时照原话再开一次。"""
    name = target.strip()
    if len(name) < 2:
        return []
    out: list[str] = []
    for text in said:
        for piece in re.findall(rf"[^\s，。,.、；;：:！!？?「」\"']*{re.escape(name)}[^\s，。,.、；;：:！!？?「」\"']*", text):
            piece = _OPEN_VERB.sub("", piece)
            piece = re.split(r"(?:里|上|中)(?:的|把|，|$)", piece)[0]
            if piece != name and name in piece and piece not in out:
                out.append(piece)
    return out

# 设备上原来开着的应用自己也会写「正在连接」：说明投屏这一头已经好了
CONNECTED = ("（投屏已经连好，画面就是设备上现在的样子；上面写着正在连接、加载的，说的是那个应用自己。"
             "要用哪个应用，下一步直接用 device 的 open_app 打开，不用等，也不用先关掉现在这个）")


class ScreenTools:
    """LiveRunner 的一部分（mixin）：在画面上动手：点、打字、按键、滚动、拖、悬停、等画面停稳、开程序"""
    hand_of: Callable[[], human.HandProfile] | None = None  # 这个助手的手感（打字快慢、手稳不稳）：工作室按人格给
    chatty: Callable[[str], bool] | None = None  # 这个程序是聊天软件（风控严，要像真人打字）：工作室按技能的「对象」给
    _hand_rng = random.Random()

    @property
    def hand(self) -> human.HandProfile:
        try:
            return self.hand_of() if self.hand_of is not None else human.DEFAULT
        except Exception:  # noqa: BLE001 - 读不到人格：用中间的手感
            return human.DEFAULT

    def _human_pace(self, driver) -> bool:
        """聊天软件照真人的速度打字（风控盯得紧）；别的地方照旧快。"""
        try:
            return bool(self.chatty and self.chatty(driver.app_name()))
        except Exception:  # noqa: BLE001 - 认不出是哪个程序：照旧快
            return False

    def _type_text(self, step, driver, filled: str, shown: str, purpose: str = "") -> None:
        """一段字打进去，怎么打看在做什么：
        publish（帖子、朋友圈、文章）整段放；talk（聊天、评论）按人的节奏打，再长也打
        （键和键之间、词和标点后面、中文两三个字一组上屏）；没说的看长短和程序。"""
        if hasattr(type(driver), "hand"):
            driver.hand = self.hand
        device = getattr(driver, "pastes_only", lambda: False)()
        whole = getattr(driver, "takes_whole", lambda: False)()
        if purpose == "talk":
            pace = True
        else:
            pace = self._human_pace(driver) and purpose != "publish"
            if whole and (purpose == "publish" or human.is_long(filled) or (device and not pace)) and (device or filled == shown):
                self._check()
                driver.insert_text(filled, self._check)
                self._typed(step, shown, driver)
                return
        if not pace:
            gap = min(TYPE_GAP, TYPE_MAX / max(len(filled), 1))
            for ch, look in zip(filled, shown, strict=True):
                self._check()
                driver.type_char(ch)
                self._typed(step, look, driver)
                self._sleep(gap)
            return
        i = 0
        for piece, wait in human.typing_plan(filled, self._hand_rng, self.hand):
            self._check()
            self._sleep(wait)
            for part in [piece] if device else piece:  # 设备上一组字一起上屏，和输入法选词一样
                driver.type_char(part)
                self._typed(step, shown[i:i + len(part)], driver)
                i += len(part)

    def _settled(self, driver: Driver, seen: dict) -> bool:
        """等界面变：等满还没变返回 True。变了就再盯一小会儿（直到连着两次一样，最多 WATCH），
        把这段时间里冒出来过的字都记下（_flashes：字 → 颜色、最后还在不在），一闪就没的提示（「请求失败，请重试」）也不漏。"""
        self._flashes = {}
        if pulse.steady(driver, self._sleep, self._cancel.is_set):  # 字没变的可能还在等网络：接着照画面等
            self._after = dict(driver.elements())
            if self._after != seen:
                return False
        nxt, began = getattr(driver, "next_change", None), time.monotonic()
        heard = nxt(SETTLE) if nxt is not None else None
        if heard is not None:
            return self._settled_by_events(driver, seen, heard, began + SETTLE)
        left = SETTLE
        while left > 0:
            now = dict(driver.elements())
            if now != seen:
                self._watch(driver, seen, now)
                return False
            self._sleep(SETTLE_POLL)
            left -= SETTLE_POLL
        now = dict(driver.elements())
        self._after = now
        return now == seen

    def _settled_by_events(self, driver: Driver, seen: dict, heard: bool, first_by: float) -> bool:
        """程序自己报变化时（事件驱动）：每来一阵、安静下来才读一次画面，不再每 0.1 秒重读整个窗口。
        这几次读到过的新字照样记进 _flashes（一闪就没的提示不漏）；网页还在加载就等它加载完（LOAD_SETTLE 封顶），
        模型拿到的是稳定的画面，不用自己再说「等一下」。等满 SETTLE 没来通知，也照样读一次比（有的变化不发通知）。"""
        old = set(seen.values())
        flashes: dict[str, dict] = {}
        now = dict(driver.elements())
        loading = getattr(driver, "loading", lambda: False)
        # 字还没变：看画面是不是还在动（业界判断稳定的办法 quiescence，不按固定时间）。头一阵变化常是无关的
        # （焦点框、按下的样子）；点链接后新网页要等网络，期间浏览器的进度条、一块块出来的内容都是变化：
        # 还在加载、还在动就接着等（最多 ACTIVE_MAX），安静 WATCH_QUIET 字还没变，才算这一下画面确实没变
        busy_by = time.monotonic() + ACTIVE_MAX
        while now == seen and time.monotonic() < busy_by and not self._cancel.is_set():
            left = busy_by - time.monotonic()
            if loading():
                driver.next_change(min(left, LOAD_SETTLE))
            elif not driver.next_change(min(left, max(first_by - time.monotonic(), WATCH_QUIET))):
                break
            now = dict(driver.elements())
        if now == seen:
            self._after = now
            return True
        end = time.monotonic() + WATCH
        load_end = time.monotonic() + LOAD_SETTLE
        while True:
            for ref, text in now.items():
                text = (text or "").strip()
                if text and text not in old and len(text) <= NEW_TEXT_CHARS and text not in flashes \
                        and len(flashes) < NEW_TEXTS * 2:
                    flashes[text] = {"color": tone_of(driver, ref)}
            if self._cancel.is_set():
                break
            if loading() and time.monotonic() < load_end:  # 网页还在加载：等下一阵变化（加载完也是一个通知）
                driver.next_change(max(0.0, load_end - time.monotonic()))
            elif time.monotonic() >= end or not driver.next_change(WATCH_QUIET):
                break
            now = dict(driver.elements())
        still = {(t or "").strip() for t in now.values()}
        for text, info in flashes.items():
            info["gone"] = text not in still
        self._after, self._flashes = now, flashes
        return now == seen

    def _watch(self, driver: Driver, seen: dict, now: dict) -> None:
        old = set(seen.values())
        flashes: dict[str, dict] = {}
        steady, waited, last = 0, 0.0, now
        while True:
            for ref, text in last.items():
                text = (text or "").strip()
                if text and text not in old and len(text) <= NEW_TEXT_CHARS and text not in flashes \
                        and len(flashes) < NEW_TEXTS * 2:
                    flashes[text] = {"color": tone_of(driver, ref)}
            if steady >= 2 or waited >= WATCH:
                break
            self._sleep(SETTLE_POLL)
            waited += SETTLE_POLL
            nxt = dict(driver.elements())
            steady = steady + 1 if nxt == last else 0
            last = nxt
        still = {(t or "").strip() for t in last.values()}
        for text, info in flashes.items():
            info["gone"] = text not in still
        self._after, self._flashes = last, flashes

    def _open_program(self, run: Run, target: str, think: str, done: list[str], held: dict, stop: threading.Event,
                      driver, screen, ready, borrow: bool = False, window: str = "", again: bool = False,
                      new: bool = False) -> tuple:
        """打开程序或网址，搬到虚拟屏上。borrow：不自己开，借用户开着的那个窗口（window = 标题里的字）；
        again：自己开的程序关掉重新打开（停在结束画面、没有重新开始的按钮时）；new：用户正开着它，另开一份自己用。"""
        shape = "借用 {} 的窗口" if borrow else "新开一个 {}" if new else "重新打开 {}" if again else "打开 {}"
        verb = shape.format
        step = self._begin(run, verb(target), think)
        left = ""  # 借来的设备还有什么要用户先做（设了锁屏密码）

        def go(name: str) -> None:
            if again and driver is not None:
                if not hasattr(driver, "reopen"):
                    raise LiveError("这个系统上还不能关掉重开程序")
                driver.reopen(name)
                return
            if hasattr(driver, "dress_screen"):
                driver.dress_screen = screen  # 投屏要自己开时：一开就摆在这块屏的最终位置、带着外壳；读长内容时按它拉高
            if new:
                if not hasattr(driver, "open_copy"):
                    raise LiveError("这个系统上还不能另开一份程序")
                driver.open_copy(name)
                return
            if not borrow:
                driver.open(name)
                return
            if not hasattr(driver, "borrow"):
                raise LiveError("这个系统上还不能借用户开着的窗口")
            driver.borrow(name, window)

        try:
            self._claim(target, driver)
            if driver is None:
                display, driver = self._tools(held)  # 先记下：打开失败时下一步还能再开，收尾也关得到
                screen = self._show(run, held, stop, display, driver)
            try:
                go(target)
            except LiveError as first:
                full = said_names(target, [run.text, *run.said])  # 用户说「练习扫雷」，模型只写了「扫雷」
                if not full or not str(first).startswith(NOT_FOUND):  # 找到了但开不了（已经开着等）：照实说，不换名字
                    raise
                try:
                    go(full[0])
                except LiveError as again:  # 更长的叫法也没有：照原来的名字说（后面跟着的多半是要做的事，不是名字）
                    raise (first if str(again).startswith(NOT_FOUND) else again) from None
                target = full[0]
                step.name = verb(target)
            if borrow and getattr(driver, "touch", lambda: False)():
                if real := getattr(driver, "device_label", lambda: "")():
                    step.name = verb(real)  # 手机还是平板、叫什么，从设备上真实读出来
                driver.dress(screen)  # 设备有自己的摆法（菜单栏和输入条之间）和外壳，不再居中
                left = getattr(driver, "unlock_device", lambda: "")()  # 锁着、黑着：先点亮解开
            else:
                if borrow:
                    standard_size(driver, screen)
                place(driver, screen)
            ready = True
            self._program_sound()  # 屏幕上程序的声音进录像和推流（已经在收：名单自己跟上）
            with self._lock:
                self._w.programs.add(target)
            self._touch()
            self._sleep(PRESS_GAP)
            on_device = borrow and getattr(driver, "touch", lambda: False)()
            done.append(step.name + (f"（{left}）" if left else CONNECTED if on_device else ""))
        except ProgramInUse:
            step.name = f"{target} 你正开着，换个办法"
            self._touch()
            done.append(IN_USE.format(target=target))
        except LiveError as e:
            step.failed, step.think = True, str(e)  # 思考链上直接写为什么失败
            self._touch()
            # 借窗口失败不写成「打开 … 失败」：那样会被当成「刚才打不开」拦住，带上 window 再借一次也不让
            done.append(f"{verb(target)} 失败：{e}")
        return driver, screen, ready

    def _act(self, run: Run, d, driver: Driver, screen: Rect, variables: dict, done: list[str], planned: dict,
             rec: Recording | None) -> None:
        """动手前再看一眼：模型决定时看到的那个控件变了，就不做，让它看新的画面重新决定。"""
        if hasattr(type(driver), "hand"):
            driver.hand = self.hand  # 点的落点散多开按这个助手的手感
        if d.tool == "press_key" and self._map is not None:  # 按方向键：程序记下走到了哪
            before = [t for _, t in driver.elements()]
            self._act_now(run, d, driver, screen, variables, done, planned, rec)
            self._map.pressed(str(d.args.get("key", "")), before, [t for _, t in driver.elements()])
            return
        self._act_now(run, d, driver, screen, variables, done, planned, rec)

    def _act_now(self, run: Run, d, driver: Driver, screen: Rect, variables: dict, done: list[str], planned: dict,
                 rec: Recording | None) -> None:
        if console.handled(self, run, d, driver, variables, done, rec):
            return
        if getattr(d, "quick", False):  # 连按不看控件，也不等反应：这一串的最后一下才看结果
            self._tap(run, d, driver, done, rec)
            return
        now = dict(driver.elements())
        if held := consent_held(d.tool, d.args, now, done, bool(getattr(driver, "using_borrowed", lambda: False)())):
            done.append(held)
            self._touch()
            return
        args, planned = relocated(d.args, planned, now)
        if args is not d.args:
            d = replace(d, args=args)
        moved = target_moved(d.args, planned, now)
        if moved:
            done.append(moved)
            self._touch()
            return
        want = str(d.args.get("target", ""))
        ref = next((r for r, t in now.items() if want in (r, t)), want)
        label = now.get(ref, "")
        if d.tool == "click" and confirm_pick.unnamed(label) and self._human_pace(driver) and (
                held := confirm_pick.held_icon(getattr(self, "is_it", None), driver, ref, label,
                                               str(d.args.get("name") or d.think or run.text))):
            done.append(held)
            self._touch()
            return
        if d.tool == "stroke":
            done.append(self._stroke(run, d, driver, screen, now))
            self._touch()
            return
        if d.tool in SCREEN_GENERAL:
            done.append(self._general(run, d, driver, now))
            self._touch()
            return
        self._agent_step(run, d, driver, screen, variables, done, now, rec)

    def _general(self, run: Run, d, driver: Driver, seen: dict) -> str:
        """业界通用的操作：后退前进刷新、标签页、下拉框、按住键。程序替它做完，回一句结果。"""
        a, tool = d.args, d.tool
        target = str(a.get("target") or "")
        ref = next((r for r, t in seen.items() if target in (r, t)), None) if target else None
        label = seen.get(ref, target) if ref else ""
        if tool in NAV_KEYS:
            name, key = NAV_KEYS[tool]
            self._begin(run, name, d.think, "key")
            try:
                driver.press_key(key)
            except LiveError as e:
                return f"{name} 失败：{e}"
            return name + self._nav_result(driver, seen, tool)
        names = {"list_tabs": "看有哪些标签页", "switch_tab": f"切到标签页「{a.get('tab', '')}」",
                 "close_tab": f"关掉标签页{'「' + str(a.get('tab')) + '」' if a.get('tab') else ''}",
                 "get_dropdown_options": f"看下拉框「{label}」有哪些选项",
                 "select_option": f"下拉框「{label}」选「{a.get('option', '')}」",
                 "hold_key": f"按住 {a.get('key', '')} {a.get('seconds', '')} 秒"}
        self._begin(run, names[tool], d.think, "key" if tool == "hold_key" else None)
        act = getattr(driver, tool if tool != "get_dropdown_options" else "dropdown_options", None)
        if act is None:
            return f"{names[tool]} 失败：这个程序里做不了"
        if tool in ("get_dropdown_options", "select_option") and ref is None:
            return f"{names[tool]} 失败：画面上没有「{target}」，target 写下拉框的编号"
        try:
            if tool == "list_tabs":
                tabs = act()
                if not tabs:
                    return "这个窗口没有标签页"
                return "标签页：" + "；".join(f"{i}. {t}{'（正在看）' if on else ''}" for i, (t, on) in enumerate(tabs, 1))
            if tool == "switch_tab":
                act(str(a.get("tab", "")))
            elif tool == "close_tab":
                act(str(a.get("tab") or ""))
            elif tool == "get_dropdown_options":
                return f"下拉框「{label}」的选项：" + "、".join(act(ref))
            elif tool == "select_option":
                return f"下拉框「{label}」选了「{act(ref, str(a.get('option', '')))}」"
            else:
                act(str(a.get("key", "")), float(a.get("seconds") or 1))
        except (LiveError, ValueError, TypeError) as e:
            return f"{names[tool]} 失败：{e}"
        return names[tool]

    def _nav_result(self, driver: Driver, seen: dict, tool: str) -> str:
        """后退 / 前进 / 刷新以后等画面换好，说清换没换：不等就往下走，模型看到的还是旧页，会以为没生效再退一次。"""
        same = self._settled(driver, seen)
        if getattr(driver, "touch", lambda: False)():
            looked = getattr(driver, "looks_changed", lambda: None)()
            if looked is not None:
                same = not looked
        if same:  # 刷新出来的常和原来一样，不算没生效
            return "" if tool == "reload" else "（画面没有变化）"
        note = getattr(driver, "change_note", lambda: "")()
        return (f"（{note}）" if note else "") + new_texts(seen, getattr(self, "_after", {}), getattr(self, "_flashes", {}))

    def _wait_until(self, until: str) -> str:
        """提前到了，停在要操作的地方等到几点（HH:MM 或 HH:MM:SS，今天的）。用户说话、点停马上回来。"""
        at = datetime.time.fromisoformat(until.zfill(5))
        left = (datetime.datetime.combine(datetime.date.today(), at) - datetime.datetime.now()).total_seconds()
        if left <= 0:
            return f"现在已经过了 {until}，没等"
        if left > UNTIL_MAX:
            return (f"没等：离 {until} 还有 {left / 60:.0f} 分钟，太久了。用 app_do 的 schedule.add "
                    "定一个提前 5 到 10 分钟的任务，这次先结束")
        end = time.monotonic() + left
        while (left := end - time.monotonic()) > 0:
            self._check()
            if not self._inbox.empty():
                return f"等 {until} 的时候用户说话了，先停下来看他说什么，还差 {left:.0f} 秒"
            self._sleep(min(0.2, left))
        return f"等到了 {until}"

    def _tap(self, run: Run, d, driver: Driver, done: list[str], rec: Recording | None) -> None:
        key = str(d.args.get("key", ""))
        step = self._begin(run, f"按 {key}", d.think, "key")
        self._check()
        try:
            driver.tap(key)
        except LiveError as e:
            step.failed, step.think = True, str(e)
            self._touch()
            done.append(f"按 {key} 失败：{e}")
            return
        step.hit = True
        self._touch()
        self._sleep(KEY_GAP)
        done.append(f"按 {key}")
        if rec:  # 按键回放不靠画面认位置，不用为它再截一张
            shot = rec.steps[-1].shot if rec.steps else rec.before(driver)
            if shot is not None:
                rec.steps.append(Recorded(step.name, shot, key=key.casefold()))

    def _agent_step(self, run: Run, d, driver: Driver, screen: Rect, variables: dict, done: list[str], seen: dict,
                    rec: Recording | None = None) -> None:
        a = d.args
        if d.tool == "click":
            ref = str(a.get("target", ""))
            ref = next((r for r, t in seen.items() if ref in (r, t)), ref)
            label = unmark(seen.get(ref, ref)).rstrip("：")
            label = label.split("：")[0] if label.startswith(("输入框", "命令行")) else label  # 框里的字每次不同，不进步骤名
            button, count, hold = str(a.get("button") or "left"), int(a.get("count") or 1), float(a.get("hold") or 0)
            mods = tuple(str(m) for m in a.get("modifiers") or ())
            verb = "+".join(mods) + "+" if mods else ""
            verb += "长按" if hold else "右键点" if button == "right" else "双击" if count == 2 else "点"
            step = self._begin(run, f"{verb}「{label}」", d.think, "click")
            what = f"{'点击' if verb == '点' else verb} {ref}（{label}）"
        elif d.tool in ("hover", "drag"):
            ref = str(a.get("target", ""))
            ref = next((r for r, t in seen.items() if ref in (r, t)), ref)
            to = next((r for r, t in seen.items() if str(a.get("to", "")) in (r, t)), str(a.get("to", "")))
            label = seen.get(ref, ref)
            name = f"把鼠标停在「{label}」" if d.tool == "hover" else f"拖动「{label}」到「{seen.get(to, to)}」"
            step = self._begin(run, name, d.think)
            what = f"{'悬停' if d.tool == 'hover' else '拖动'} {ref}（{label}）"
        elif d.tool == "type":
            text = str(a.get("text", ""))
            if isinstance(a.get("inputs"), dict):  # 用户中途改了内容：变量换成新的（一次连做几步时也一样）
                variables.update({k: str(v) for k, v in a["inputs"].items() if k in variables})
            step = self._begin(run, f"输入 {self._fill(text, variables)}", d.think)
            what = f"输入 {text}"
        elif d.tool == "read":
            step = self._begin(run, "读画面上的字", d.think)
            if self._read_text is None:
                step.failed, step.think = True, "这里读不了字"
                done.append("读画面失败：这里读不了字")
                return
            shot = driver.capture()
            text = self._read_text(shot)
            done.append(f"读画面上的字，读到：\n{planner.as_data(text[:READ_MAX])}" if text else "读画面上的字，什么也没读到")
            if rec:
                rec.before(driver)
                rec.gesture(step.name, shot, "read", None)
            self._touch()
            return
        elif d.tool == "press_key":
            step = self._begin(run, f"按 {a.get('key', '')}", d.think, "key")
            what = f"按 {a.get('key', '')}"
        elif d.tool == "scroll":
            if a.get("direction") == "down" and not a.get("edge") and a.get("to") is None \
                    and skim.started_midway(done, spot := getattr(driver, "place_note", str)(),
                                            run.text if getattr(driver, "touch", bool)() else ""):
                a = {"direction": "up", "edge": True}
            edge, place = bool(a.get("edge")), planner.fraction(a.get("to")) if a.get("to") is not None else None
            way = str(a.get("direction", ""))
            touch = getattr(driver, "touch", lambda: False)()
            if touch:
                name = (f"划到 {round(place * 100)}% 处" if place is not None
                        else SWIPE_EDGE_NAMES.get(way, "划动") if edge else SWIPE_NAMES.get(way, "划动"))
            else:
                name = (f"滚到 {round(place * 100)}% 处" if place is not None
                        else EDGE_NAMES.get(way, "滚动") if edge else "滚动")
            step = self._begin(run, name, d.think, "scroll")
            what = name if place is not None else f"滚动 {a.get('direction', '')}{'到尽头' if edge else ''}"
            if touch and place is None and not edge:
                what += f"（手指{name}）"  # 方向说的是看哪边的内容，手指走的正好相反
            if a is not d.args:
                what += f"（{skim.MIDWAY if spot else skim.FROM_TOP}）"
        elif d.tool == "swipe":
            name = FINGER_NAMES[str(a["direction"])]
            step = self._begin(run, name, d.think, "scroll")
            what = f"手指{name}"
        elif d.tool in touch_gestures.NAMES:
            name = touch_gestures.NAMES[d.tool](a)
            step, what = self._begin(run, name, d.think), name
        else:  # wait
            if a.get("until"):
                self._begin(run, f"等到 {a['until']}", d.think)
                done.append(self._wait_until(str(a["until"])))
                return
            step = self._begin(run, "等一下", d.think)
            seconds = min(float(a.get("seconds") or 1), WAIT_MAX)
            self._sleep(seconds)
            done.append("等了一下")
            if rec:
                rec.waits(step.name, seconds)
            return
        reveal = getattr(driver, "reveal", None)
        if reveal is not None and d.tool in ("click", "hover", "drag") and ref:
            reveal(ref)  # 动手前先滚进画面：光标、录像和你看到的都在它身上
        shot = rec.before(driver) if rec else None
        moved: bool | None = None
        paged = paging.watch(driver, d.tool, a, self._sleep, run.text)
        try:
            if d.tool == "click":
                driver_rect = getattr(driver, "tap_rect", driver.rect)(ref)
                self._sleep(self._mark(step, screen, landing_box(driver, ref)))
                self._check()
                if button == "left" and count == 1 and not hold and not mods:
                    driver.click(ref)
                else:
                    driver.click_with(ref, button, count, hold, mods)
                step.hit = True
            elif d.tool in ("hover", "drag"):
                driver_rect, to_rect = driver.rect(ref), driver.rect(to)
                self._sleep(self._mark(step, screen, landing_box(driver, ref) if d.tool == "hover" else driver_rect))
                self._check()
                if d.tool == "hover":
                    driver.hover(ref)
                    self._sleep(1.0)  # 等提示、菜单出来
                elif hasattr(driver, "mouse_event") and driver_rect and to_rect:
                    # 按住、光标在直播窗里沿着拖的路游过去，事件按同样的时间发（看到的就是实际拖的）
                    sx, sy = driver_rect[0] + driver_rect[2] / 2, driver_rect[1] + driver_rect[3] / 2
                    tx, ty = to_rect[0] + to_rect[2] / 2, to_rect[1] + to_rect[3] / 2
                    driver.mouse_event("down", sx, sy)
                    step.action, step.drag = "drag", on_screen(screen, sx, sy)
                    took = self._mark(step, screen, to_rect)
                    human_drag(driver, self._sleep, sx, sy, tx - sx, ty - sy, seconds=took)
                    self._sleep(DRAG_HOLD)
                    driver.mouse_event("up", tx, ty)
                    step.hit = True
                else:
                    driver.drag(ref, to)
            elif d.tool == "type":
                plain = self._fill(text, variables)
                filled, shown = self._unseal(plain, driver)  # 保密内容：真值只在这里换进去，显示成圆点
                if a.get("append") and hasattr(driver, "keep_text"):
                    driver.keep_text()
                run.unfilled = run.unfilled or human.is_long(filled)  # 放完整了才算数：没放好时不许点发布
                self._type_text(step, driver, filled, shown, str(a.get("purpose") or ""))
                wrong = driver.read_back(filled)
                if wrong is not None:
                    raise LiveError("框里的字和要输入的对不上" if filled != plain else f"框里现在是「{wrong}」，和要输入的对不上")
                if human.is_long(filled):
                    run.unfilled = False
            elif d.tool == "press_key":
                driver.press_key(str(a.get("key", "")))
                step.hit = True
            elif d.tool == "swipe":
                if not hasattr(driver, "finger_swipe"):
                    raise LiveError("swipe 是手指划屏，只在手机 / 平板上能用；电脑上的窗口用 scroll")
                start, far = a.get("from"), a.get("distance")
                driver.finger_swipe(str(a["direction"]), (start[0] / 1000, start[1] / 1000) if start else None,
                                    far / 1000 if far else None)
                step.hit = True
            elif d.tool in touch_gestures.NAMES:
                what += touch_gestures.perform(d.tool, a, driver, seen)
                step.hit = True
            else:
                target = str(a.get("target", "")) or None
                if target and (known := paging.scroll_target(seen, target)) is None:
                    what += f"（画面上没有「{target}」或不止一处，没按它滚，滚的是整块内容）"
                target = known if target else None
                driver_rect = driver.rect(target) if target else None
                to_edge, to_place = getattr(driver, "scroll_edge", None), getattr(driver, "scroll_to", None)
                if place is not None and to_place is not None:
                    if not to_place(str(a.get("direction", "down")), place, target):
                        raise LiveError("这块内容没有能拖的滚动条，按屏 scroll 或用 find")
                elif a.get("edge") and to_edge is not None:
                    def landed(step=step) -> None:
                        step.hit = True  # 一跳过去就出声，不等后面加载新内容
                    way = str(a.get("direction", "down"))
                    ended = to_edge(way, target, landed)
                    for _ in range(EDGE_LOADS):  # 到头时页面写着「正在加载」：等它加载完再到头，不把半截当成全部
                        if not self._wait_loading(driver):
                            break
                        ended = to_edge(way, target, None)
                    if ended:
                        what += f"（{END_MARK}）"
                    moved = getattr(driver, "scroll_moved", None)
                else:
                    driver.scroll(str(a.get("direction", "down")), int(a.get("amount") or 5), target)
                    moved = getattr(driver, "scroll_moved", None)
                step.hit = True
        except LiveError as e:
            step.failed, step.think = True, str(e)
            self._touch()
            done.append(f"{what} 失败：{e}")
            return
        self._touch()
        gone = getattr(driver, "gone", lambda: False)
        if gone():
            done.append(f"{what}：{QUIT_NOTE}")
            return
        same = self._settled(driver, seen)
        if moved is not None:  # 截图认出来的画面：认出的东西差不多一样也可能滚了，按截图看的为准
            same = not moved
        if getattr(driver, "touch", lambda: False)():  # 投屏的手机 / 平板：窗口里没有控件可比，按动手前后的画面比
            looked = getattr(driver, "looks_changed", lambda: None)()
            if looked is not None:
                turned = [] if looked else flipped(seen.values(), getattr(self, "_after", {}).values())
                same = not looked and not turned
                what += f"（{'、'.join(turned[:NEW_TEXTS])}）" if turned else ""
        if gone():  # 有的程序过一会儿才退出
            done.append(f"{what}：{QUIT_NOTE}")
            return
        if d.tool == "scroll" and not same:  # 滚完照滚动条说滚到了哪（到没到底由程序看，不让模型猜）
            with suppress(Exception):
                at = driver.scroll_fraction(str(a.get("direction", "down")), target)
                if at is not None:
                    what += f"（滚到了：{scroll_words(at)}）"
        if paged is not None:
            before = run.pages.most
            what += paged(run.pages)
            if run.pages.most > before:
                what += paging.in_passing(run.text)
            self._touch()
        if same and d.tool == "scroll":  # 滚不动了：这个方向的内容到头了，不是没按上
            done.append(f"{what}（{END_MARK}：再往这边滚也不会有新内容）")
        elif same and not seen:  # 前后两次都读不到控件：看不出变没变，照实说（不然模型以为没按上，会重来）
            done.append(f"{what}（{BLIND}）")
        elif same and d.tool == "click" and _RESET.fullmatch(label.strip()):
            done.append(f"{what}（{ALREADY_CLEAR}）")
        else:
            note = "" if same else getattr(driver, "change_note", lambda: "")()  # 弹出了什么、网页加载完了……
            if same and d.tool == "click" and "勾上了" in states_of([label]).values():
                what += "（它本来就是勾上的，不用再点）"
            elif same and d.tool == "click" and label.endswith(SELECTED_MARK):
                what += "（它本来就是选中的，不用再点：现在显示的就是它的内容）"
            done.append(f"{what}（画面没有变化）" if same
                        else what + (f"（{note}）" if note else "")
                        + new_texts(seen, getattr(self, "_after", {}), getattr(self, "_flashes", {})))
        if d.tool in ("scroll", "swipe") and not same \
                and not any(SEEK_HINT in x for x in done) and not jumbled(seen.values()) \
                and by_clock(getattr(self, "_after", {}).values()):
            done[-1] += SEEK_HINT
        # 没起作用的不录：回放时不该再做一遍。提交一类的按钮例外：成功了常常没有提示，不录它工作流就少了最要紧的一步
        if rec and shot is not None and d.tool == "scroll" and planner.fraction(a.get("to")) is not None:
            pass  # 滚到某个位置是按这次的内容估的，回放时内容长短不同，不存
        elif rec and shot is not None and (not same or (d.tool == "click" and SUBMIT_LIKE.search(label or ""))):
            if d.tool == "click" and (button != "left" or count != 1 or hold or mods):
                rec.gesture(step.name, shot, "click", driver_rect, button=button, count=count, hold=hold, modifiers=list(mods))
            elif d.tool in ("hover", "drag"):
                rec.gesture(step.name, shot, d.tool, driver_rect, to_rect if d.tool == "drag" else None)
            elif d.tool == "scroll":
                rec.gesture(step.name, shot, "scroll", driver_rect, direction=str(a.get("direction", "down")),
                            amount=EDGE_AMOUNT if a.get("edge") else int(a.get("amount") or 5))
            elif d.tool == "click":
                # 输入框按位置点：里面的字每次都不一样，一大块空白按图也认不出来
                rec.click(step.name, shot, driver_rect, by_image=not label.startswith("输入框"))
            elif d.tool == "type":
                if SECRET_REF.search(text):  # 填了保密内容：这次不存成工作流（存下来也填不了，真值不留）
                    rec.mixed = True
                rec.steps.append(Recorded(f"输入 {text}", shot, text=text))
            elif d.tool == "press_key":
                rec.steps.append(Recorded(step.name, shot, key=str(a.get("key", "")).casefold()))

    @staticmethod
    def _fill(text: str, variables: dict) -> str:
        for k, v in variables.items():
            text = text.replace(f"{{{k}}}", v)
        return text

    def _keyed(self, step: Step, key: str) -> None:
        with self._lock:
            step.keys.append(key)
            self.version += 1

    def _typed(self, step: Step, ch: str, driver: Driver | None = None) -> None:
        """又打出来几个字；driver 报得出输入光标在哪，就记到这一步里，标签跟着它走。"""
        run, r = self._w.run, getattr(driver, "caret_rect", lambda: None)()
        at = on_screen(run.screen, r[0], r[1]) if r and run is not None and run.screen else None
        with self._lock:
            step.typed += ch
            step.caret = (*at, at[1] + r[3] / run.screen[3]) if at else None
            self.version += 1

    def _mark(self, step: Step, screen: Rect, r: Rect | None) -> float:
        """标出这一步要去的地方；开着「显示操作效果」时算好光标游过去的路线一起交给页面。返回到位前要等几秒。"""
        if r is None:
            return 0.0
        sx, sy, sw, sh = screen
        wait, keys = MOVE_TIME, None
        touch = getattr(self._w.driver, "touch_area", lambda: None)()
        if self._motion():
            here = (r[0] - sx + r[2] / 2, r[1] - sy + r[3] / 2)
            g = self._glider
            if g is None or g.bounds != (0.0, 0.0, float(sw), float(sh)):
                g = self._glider = glide.Glider((0.0, 0.0, float(sw), float(sh)))
            if g.pos is None:  # 刚出现：从目标左下一点游进来
                m = glide.MARGIN
                x, y = here[0] - sw * 0.04, here[1] + sh * 0.05
                if touch is not None:  # 手机、平板：从设备旁边游进画面（过边时由光标变成触点）
                    x = touch[0] - sx - sw * ENTER_FROM
                g.pos = (min(max(x, m), sw - m), min(max(y, m), sh - m))
            route = g.to(here)
            keys = [(x / sw, y / sh, round(t, 3)) for x, y, t in route.keyframes(GLIDE_KEYS)]
            wait = route.duration
        if self._w.run is not None and hasattr(self._w.driver, "frame"):  # 动手之前页面就要知道窗口在哪，不等下一次看画面
            self._window_box(self._w.run, self._w.driver, screen)
        with self._lock:
            step.box = ((r[0] - sx) / sw, (r[1] - sy) / sh, r[2] / sw, r[3] / sh)
            step.at = (step.box[0] + step.box[2] / 2, step.box[1] + step.box[3] / 2)
            step.glide = keys
            step.touch = ((touch[0] - sx) / sw, (touch[1] - sy) / sh, touch[2] / sw, touch[3] / sh) if touch else None
            self._w.aimed = r
            self.version += 1
        return wait

    def _go_to(self, run: Run, r: Rect, glide_there: bool = True) -> None:
        """驱动要点、滚、拖了（MacApp.before_op）：光标先游到那块、等到位。已经在这块里（模型那一步刚标过）不再游。
        glide_there False：拖完松手，光标本来就跟着到了这里，只记下位置。"""
        screen, w = run.screen, self._w
        if screen is None or not run.steps or r is None:
            return
        cx, cy = r[0] + r[2] / 2, r[1] + r[3] / 2
        a = w.aimed
        if a is not None and (a[0] - AIM_SLACK <= cx <= a[0] + a[2] + AIM_SLACK
                              and a[1] - AIM_SLACK <= cy <= a[1] + a[3] + AIM_SLACK):
            return
        if not glide_there:
            w.aimed = r
            if w.glider is not None:
                w.glider.jumped((cx - screen[0], cy - screen[1]))
            return
        self._sleep(self._mark(run.steps[-1], screen, r))
        self._check()


@tool("steps", window=True)
def _do_steps(rt, c: Turn) -> None:
    """一次决定好几步，中间不再问模型：错了就停，把情况交回去。"""
    run, done = c.run, c.done
    planned, areas = dict(c.seen), {}
    batch = c.args.get("list") or []  # 不限步数：失败、点了没反应、用户插话、急停都会停下
    for i, one in enumerate(batch):
        if submits(one, planned) and not rt._inbox.empty():
            done.append(HOLD_NOTE)
            break
        if c.typed_check(one):
            break
        if len(batch) >= REPEAT_PROGRESS and not run.pages.most:  # 在一页页翻时卡片写翻到第几个，比第几步有用
            rt._progress(run, card_progress(f"第 {i + 1} / {len(batch)} 步", done=i, total=len(batch)))
        sub = Sub(str(one.get("tool", "")), one.get("args") or {}, c.d.think,
                   i + 1 < len(batch) and plain_key(one) and plain_key(batch[i + 1]))
        if c.rec is not None and not traits.of(sub.tool).replayable:
            c.rec.unreplayable = True  # 连着做里有当场看画面、描线的：存成工作流回放不了
        if sub.tool == "click_look":  # 按看到的点也能连着做（「依次点击：足球、甜甜圈、蝴蝶」）
            done.append(rt._click_look(run, sub, c.driver, c.screen, areas))
        elif sub.tool == "screenshot":  # 几张图一口气截完（一条条带图的内容）
            done.append(rt._screenshot(run, sub, c.driver))
        else:
            rt._act(run, sub, c.driver, c.screen, c.variables, done, planned, c.recording)
        if "没找到这样的东西" in done[-1]:
            break
        # 点了没反应就停下重新看；点进输入框本来就看不出变化，接着往里打字
        into_field = "（输入框" in done[-1].split("（画面没有变化）")[0]
        if (done[-1].endswith(("（画面没有变化）", f"（{BLIND}）")) and sub.tool == "click" and not into_field) \
                or "失败" in done[-1]:
            break
