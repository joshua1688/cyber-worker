"""帮手（worker）：一件事自己的状态。助手（总管）同时可以有几个帮手在干活，各有各的收件箱、停止信号、后台任务、虚拟屏。

聊天记录、排队的话、人格这些是大家共用的，在 LiveRunner 上，不在这里。"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from cyber_worker.engine.links import find_links


@dataclass
class Worker:
    id: str  # w1、w2……
    kind: str = "desktop"  # desktop：在虚拟屏上操作程序；game：实时游戏
    short: str = ""  # 帮手栏上的简称（≤4 个字）
    title: str = ""  # 全名：鼠标停上去看得到
    icon: str = ""
    run: Any = None  # 这件事（live.Run）
    inbox: queue.Queue = field(default_factory=queue.Queue)  # 干活时用户对它说的话
    cancel: threading.Event = field(default_factory=threading.Event)
    stopping: bool = False  # 你叫它停了：先把「好，这就停」说完再真停，这段时间不再接话
    jobs: dict = field(default_factory=dict)  # 后台任务（job registry）：id → live.Job
    notices: list[str] = field(default_factory=list)  # 后台任务的完成通知，交给模型前先攒着
    job_seq: int = 0
    programs: set[str] = field(default_factory=set)  # 它占着的程序：两个帮手不同时操作一个程序
    map: Any = None  # 这件事里程序记的地图（walking.Map）
    step_began: float = 0.0
    acting: tuple[float, int] | None = None  # 正在动手的这一步：从什么时候开始、当时已经做了几件事
    glider: Any = None  # 光标现在在哪、朝哪（glide.Glider）
    aimed: Any = None  # 光标上次去的那块（屏幕坐标 Rect）：下一下还在这块里就不再游
    last_activity: float = field(default_factory=time.monotonic)
    frame: bytes | None = None  # 它那块虚拟屏最新的一帧（每个帮手一块屏，窗口不会互相挡住）
    frame_version: int = 0
    ended_at: float = 0.0
    side: bool = False  # 派它时已经有别的帮手在干活（另派的小窗）：做完先留着，看过再并回去
    seen: bool = False  # 做完以后你看过它的结果（做完时正看着，或者后来点进来看了）
    merged: bool = False  # 看过、又点去别的窗口了：并回主助手的完整记录，帮手栏里不再留它
    hold_until: float = 0.0  # 你在聊天软件里说「回电脑前再弄」：正在问的问题等到这时候（比平常久）
    auto_short: bool = True  # 简称不是总管起的（先是种类名，再是按任务名起的）：知道在玩什么游戏后换成游戏名
    named: bool = False  # 已经按任务名起过简称（总管不用再起）
    shows: bool = True  # 有没有画面：后台做事、不用虚拟屏的（视频帮手）没有，留着的屏上的旧画面不给它
    scene: Any = None  # 它自己的直播场景（录像用；broadcast 的场景源）：录像时才开，这件事结束就关
    scene_starting: bool = False
    sound: Any = None  # 屏幕上程序放的声音（按程序抓）：送进它的录像和推流，这件事结束就停
    own_sound: set[int] = field(default_factory=set)  # 别的路自己在收声音的程序（游戏）：总的那条不重复收
    driver: Any = None  # 它用的程序操作（MacApp）：别的帮手要用它留着没在用的程序时，叫它关掉
    secrets: dict = field(default_factory=dict)  # 用户给的保密内容：代号 → {value, kind, bundle, host}；只在这件事里、只在内存


_POLITE = ("麻烦你", "麻烦", "帮我", "帮忙", "给我", "请你", "请", "你去", "你")
SHORT_MAX = 4


def short_of(text: str) -> str:
    """帮手栏上的简称：这句话去掉客气话和链接，取前几个字；只有链接就叫「链接」（不拿 http 当名字）。"""
    t = text.strip()
    for start, end, _ in reversed(find_links(t)):
        t = f"{t[:start]} {t[end:]}"
    t = t.strip()
    if not t and text.strip():
        return "链接"
    for word in _POLITE:
        if t.startswith(word):
            t = t[len(word):]
            break
    kept = "".join(c for c in t if c.isalnum())
    return kept[:SHORT_MAX] or text.strip()[:SHORT_MAX]
