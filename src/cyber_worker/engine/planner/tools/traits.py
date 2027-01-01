"""工具的能力声明（self-describing tools）：每个工具自己写明会不会动屏幕、能不能放进连着做、能不能存进工作流……

主循环、守卫、检查要的工具名单（`STEP_TOOLS`、`BATCH_TOOLS`、`JOB_TOOLS`、`OFF_SCREEN` ……）都由这张表算出来，
不再各写一份：加一个新工具只在这里写一行，漏写了 `tests/test_tool_traits.py` 会报出来。
没写的项按保守的默认值（fail-safe default）：当作要在屏幕上做、不能连着做、不能存、后台任务时不能用。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Traits:
    screen: bool = True  # 要用虚拟显示器（第一次用时才开直播窗、开始录像）；False = 后台、聊天、查询这类
    step: bool = False  # 能记进工作流、回放（新建工作流时用得上）
    batch: bool = False  # 能放进 steps 一口气连着做（键盘、鼠标这类动作）
    acts: bool = False  # 真的在画面上动手：结果和打算对不上要提醒，算「第几次尝试」
    rereads: bool = False  # 动手前要重新读一遍画面、核对编号还指着原来的控件
    during_job: bool = False  # 后台任务在跑时也能用
    replayable: bool = True  # 记进工作流以后能原样回放（当场看画面定位置的、描线的不能）
    resumable: bool = False  # 工作室重启打断了，再做一遍也不会多出什么（只读的、有现成结果就直接用的）


_OFF = Traits(screen=False)
_STEP = Traits(step=True)  # 能记进工作流、但不算在画面上动手（读、找、开标签页列表）
_HAND = Traits(step=True, batch=True, acts=True)  # 键盘鼠标动作
_PRESS = Traits(step=True, batch=True, acts=True, rereads=True)  # 按到某个控件上的：动手前核对编号
_JOB = Traits(screen=False, during_job=True, resumable=True)
_SAFE = Traits(screen=False, resumable=True)  # 不用屏幕、重做也没事


TRAITS: dict[str, Traits] = {
    # 屏幕上的键盘鼠标动作
    "click": _PRESS, "type": _PRESS, "press_key": _PRESS, "select_option": _PRESS, "drag": _PRESS,
    "hover": _HAND, "scroll": _HAND, "wait": _HAND, "hold_key": _HAND,
    "swipe": Traits(step=True, batch=True, acts=True, replayable=False),  # 从哪划、划多远按当场的画面定
    "gesture": Traits(step=True, batch=True, acts=True, rereads=True, replayable=False),  # 按当场的画面定
    "adjust_picker": Traits(step=True, batch=True, acts=True, rereads=True, replayable=False),  # 按当场的读数拨
    "device": Traits(step=True, batch=True, acts=True, replayable=False),  # 只对借进来的手机 / 平板
    "go_back": _HAND, "go_forward": _HAND, "reload": _HAND, "switch_tab": _HAND,
    "stroke": Traits(step=True, batch=True, acts=True, replayable=False),
    "click_look": Traits(batch=True, acts=True, rereads=True, replayable=False),
    "drag_look": Traits(acts=True, rereads=True, replayable=False),
    "sweep_look": Traits(acts=True, rereads=True, replayable=False),
    "hover_look": Traits(replayable=False),  # 只是停着看，数是当场的
    "steps": Traits(acts=True, rereads=True),
    # 屏幕上读、找、跑小工具（能记进工作流）
    "read": _STEP, "find": _STEP, "read_all": _STEP, "extract": _STEP, "wait_for": Traits(step=True, batch=True),
    "list_tabs": _STEP, "close_tab": _STEP, "get_dropdown_options": _STEP,
    "grid": _STEP, "route": _STEP, "walk": _STEP, "play_game": _STEP, "open": _STEP,
    "play_cards": Traits(step=True, replayable=False),
    # 屏幕上的其他事
    "zoom": Traits(), "screenshot": Traits(batch=True, replayable=False), "download_file": Traits(),
    "count_look": Traits(replayable=False),
    "chat_along": Traits(acts=True, replayable=False),  # 聊什么是当场的
    "listen": Traits(acts=True, rereads=True, replayable=False),
    "choose_file": Traits(acts=True, replayable=False),  # 选哪个文件是这次的内容，下次不一样
    "scroll_to_item": Traits(acts=True, replayable=False),  # 位置是这次读出来的，下次内容不一样
    "reuse_workflow": Traits(), "create_workflow": Traits(), "save_workflow": Traits(), "use_skill": Traits(resumable=True),
    # 不用屏幕的
    "finish": _SAFE, "fail": _SAFE, "to_review": _OFF, "show": _SAFE,
    "app_query": _SAFE, "app_do": _OFF, "mcp_call": _OFF, "run_agent": _OFF, "calc": _SAFE,
    "net_list": _OFF, "net_get": _OFF, "net_save": _OFF,
    "net_more": _OFF, "net_replay": Traits(screen=False, replayable=False),
    "click_capture": Traits(acts=True, rereads=True, replayable=False),
    "read_clipboard": _OFF, "write_clipboard": _OFF,
    "see_image": _SAFE, "glance": _OFF, "capture_desktop": _OFF,
    "web_search": _SAFE, "read_result": _SAFE, "web_fetch": _SAFE, "web_list": _SAFE,
    "video_download": _SAFE, "video_brief": _SAFE, "video_edit": _OFF, "video_find": _SAFE,
    "subtitle_stack": _OFF,
    "list_files": _SAFE, "read_file": _SAFE,
    "save_file": Traits(screen=False, replayable=False), "convert_files": Traits(screen=False, replayable=False),
    "move_files": Traits(screen=False, replayable=False),
    "find_app": _SAFE, "install_app": Traits(screen=False, replayable=False),
    "to_tablet": Traits(screen=False, replayable=False),  # 放哪个文件是这次的内容
    "ask_user": _JOB, "wait_agent": _JOB, "job_kill": _JOB,
}

DEFAULT = Traits()


def of(tool: str) -> Traits:
    """一个工具的能力；表里没有的（写错的名字）按保守的默认值。"""
    return TRAITS.get(tool, DEFAULT)


def having(**want: bool) -> frozenset[str]:
    """能力符合的工具名，如 having(batch=True)。"""
    return frozenset(name for name, t in TRAITS.items() if all(getattr(t, k) == v for k, v in want.items()))
