"""替用户建一个盯着某段聊天的监控（代聊开始时用）：不用录制，看一眼开着的窗口就能建好。

先找单独开着的、标题里有对方名字的聊天窗口：读它不用动鼠标，你用电脑时也照读；
没有就用这个程序的主窗口，读之前按名字点开和她的聊天（等你停手才动鼠标）。
读哪一块：窗口里最宽、又有字的那一栏（聊天区），和编辑器里「默认框」一样。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from cyber_worker.automation.io.base import ScreenIO, WindowInfo, pick_window
from cyber_worker.automation.schema import AutoRun, Read, Window, Workflow
from cyber_worker.automation.vision.read import suggest_region

TITLE_BAR = 28  # 标题栏大概这么高（点）：不读
HEADER = 32  # 聊天区上面那条写着对方名字的栏：框从它下面开始，不贴着现在最上面那句（聊天少时新消息会往上长）
INPUT_AREA = 150  # 聊天窗口最下面写字的那一块大约多高：不框进来
HEAD_SHARE = 0.16  # 手机上应用的标题栏在屏幕最上面这一截里（状态栏也算在内）
UNDER_TITLE = 12  # 名字下面留这么多 dp 才开始读
ABOVE_NAV = 0.95  # 读到这里为止，下面是系统导航栏
ALIASES = {"微信": "wechat", "企业微信": "wecom", "钉钉": "dingtalk", "飞书": "lark", "qq": "qq"}  # 说的名字 → 进程名


class SetupError(ValueError):
    """建不了：消息里写了为什么、怎么办。"""


@dataclass(frozen=True)
class Built:
    workflow: Workflow
    shot: np.ndarray  # 建的时候那一帧：存成参考图，编辑器里能看到框在哪
    own_window: bool  # 单独的聊天窗口（读的时候不动鼠标）
    saw_her: bool  # 建的时候画面上就是和她的聊天（不是的话框的位置是照别的页面估的）


def same_app(said: str, process: str) -> bool:
    a, b = said.strip().casefold(), process.strip().casefold().removesuffix(".exe")
    a = ALIASES.get(a, a)
    return bool(a) and (a == b or a in b or b in a)


def windows_of(io: ScreenIO, app: str) -> list[WindowInfo]:
    return [w for w in io.list_windows() if same_app(app, w.app) and not w.minimized]


def pick(wins: list[WindowInfo], who: str, app: str) -> tuple[WindowInfo, bool]:
    """单独开着的她的聊天窗口优先；不然是主窗口：标题就是程序名的，没有就挑最大的
    （微信里开着的小程序也算微信的窗口，不能拿错）。"""
    own = [w for w in wins if who and who in w.title]
    if own:
        return own[0], True
    named = [w for w in wins if w.title and same_app(app, w.title)] or wins
    chosen = pick_window([(w, w.title, w.width, w.height) for w in named], (10**5, 10**5))
    return chosen, False  # type: ignore[return-value]


def build_on_device(locate: Callable, capture: Callable, read: Callable[[np.ndarray], list], target, who: str,
                    name: str) -> Built:
    """手机 / 平板上的聊天：target 是哪个应用（android.screen.DeviceApp）。画面上要正开着和她的聊天：
    名字在最上面那条，从它下面到屏幕底都读。"""
    window = Window(app=target.name, device=target.serial, package=target.package, width=1, height=1)
    geo = locate(window)
    shot = capture(geo)
    top = int(shot.shape[0] * HEAD_SHARE)
    title = next((b for b in read(shot[:top]) if who in b.text), None)
    if title is None:
        raise SetupError(f"{target.kind}的「{target.name}」里现在开着的不是和「{who}」的聊天："
                         f"先用 open（borrow: true）借来{target.kind}，"
                         f"在「{target.name}」里点开和对方的聊天，再做一次 wingman.start")
    y = round((title.y + title.h) / geo.scale + UNDER_TITLE, 1)
    step = Read(id="s01", x=0, y=y, w=round(geo.width, 1), h=round(geo.height * ABOVE_NAV - y, 1), find=who)
    window = window.model_copy(update={"width": round(geo.width), "height": round(geo.height), "scale": geo.scale})
    workflow = Workflow(name=name, description=f"盯着{target.kind}上和{who}的聊天，有新消息就拿去代聊", window=window,
                        steps=[step],
                auto=AutoRun(when="signal", every_minutes=30, every_seconds=30))
    return Built(workflow, shot, True, True)


def build(io: ScreenIO, read: Callable[[np.ndarray], list], app: str, who: str, name: str) -> Built:
    wins = windows_of(io, app)
    if not wins:
        open_apps = "、".join(sorted({w.app for w in io.list_windows()})) or "没有"
        raise SetupError(f"没找到「{app}」开着的窗口：让用户先把{app}打开（别最小化），再说一次。现在开着的程序：{open_apps}")
    info, own = pick(wins, who, app)
    window = Window(app=info.app, title=info.title if own else None, width=info.width, height=info.height)
    geo = io.locate_window(window)
    shot = io.capture(geo)
    window = window.model_copy(update={"scale": geo.scale})
    boxes = read(shot)
    region = suggest_region(shot, geo.scale, read, top=TITLE_BAR)
    if region is None:
        raise SetupError(f"「{info.title or info.app}」里没认出字，不知道聊天在哪一块：让用户把和「{who}」的聊天打开再说一次")
    x, y, w, h = region
    top = TITLE_BAR + HEADER
    if y > top:
        y, h = top, h + (y - top)
    h = max(h, geo.height - INPUT_AREA - y)  # 聊得还少、下面空着：新消息会往下长，一直框到输入框上面
    saw = own or any(who in b.text for b in boxes)
    step = Read(id="s01", x=x, y=y, w=w, h=h, find=None if own else who)
    workflow = Workflow(name=name, description=f"盯着和{who}的聊天，有新消息就拿去代聊", window=window, steps=[step],
                auto=AutoRun(when="signal", every_minutes=30, every_seconds=30))
    return Built(workflow, shot, own, saw)
