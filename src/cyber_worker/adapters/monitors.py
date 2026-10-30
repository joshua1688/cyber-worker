"""监控的设置和落地：每个监控是应用目录下的 monitors/<编号>.yaml；信号靠截图比对（不动鼠标），
读靠跑它的流程拿「读取」步骤读到的东西：要动鼠标的进执行器排队，只读不动的（一直开着的窗口）直接读。
决策层通过 engine/ports/monitor.WatchPort 用它。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import numpy as np
import yaml
from pydantic import BaseModel, Field

from cyber_worker.adapters.loader import load_packs
from cyber_worker.engine.ports.monitor import MonitorSpec, Piece, Reading, WaitReport
from cyber_worker.flow.io.base import CalibrationError, ScreenIO
from cyber_worker.flow.locator.text import volatile
from cyber_worker.flow.runner import RunResult, RunStatus
from cyber_worker.flow.schema import Flow, Window
from cyber_worker.flow.screenshot.storage import read_image, write_image
from cyber_worker.flow.vision.detect import changed_pixels

# 信号那一块变了多少个像素（缩到一半以后）才算变了：一两个字、一个未读数红点都过得去，光标闪一下（十来个）不算。
# 按个数不按比例：框得大的时候，多一行字只占一点点，按比例就看不出来了
SIGNAL_PIXELS = 40
DIR = "monitors"


class Region(BaseModel):
    x: float  # 读的流程的主窗口里，点
    y: float
    w: float = Field(gt=0)
    h: float = Field(gt=0)


class MonitorConfig(BaseModel):
    name: str = Field(min_length=1)  # 「周末徒步群 · 新消息」
    flow: str = Field(min_length=1)  # 用哪个流程去读（flows/ 下的文件名，不带 .yaml）
    inputs: dict[str, str] = {}  # 填进流程的变量
    signal: Region | None = None  # 框了一块：变了才去读；没有就定时去读
    signal_window: Window | None = None  # 提示在别的窗口（不是读的流程的主窗口）：只截它来看
    every_minutes: int = Field(120, ge=5, le=24 * 60)
    every_seconds: int | None = Field(None, ge=10, le=600)  # 「一直读」：只给只读不动的流程（一直开着的窗口）
    paused: bool = False
    to_llm: bool = False  # 新内容交给大模型（接上大模型以后用；现在不显示）


def monitor_path(platform_dir: Path, mid: str) -> Path:
    return platform_dir / DIR / f"{mid}.yaml"


def load_monitor(path: Path) -> MonitorConfig:
    return MonitorConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def save_monitor(platform_dir: Path, mid: str, cfg: MonitorConfig) -> Path:
    path = monitor_path(platform_dir, mid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(cfg.model_dump(mode="json", exclude_defaults=True), allow_unicode=True,
                                   sort_keys=False), encoding="utf-8")
    return path


def new_id(platform_dir: Path, name: str) -> str:
    """文件名：从名字来（中文也行），去掉不能放进文件名的字，重了加 -2。"""
    base = re.sub(r'[\\/:*?"<>|#%&\s·.]+', "-", name).strip("-") or "monitor"
    mid, n = base, 2
    while monitor_path(platform_dir, mid).exists():
        mid, n = f"{base}-{n}", n + 1
    return mid


def list_monitors(platforms_dir: Path) -> list[tuple[str, str, MonitorConfig]]:
    """所有应用的监控：(应用, 编号, 设置)。读不出来的跳过。"""
    out = []
    for app in sorted(p.name for p in platforms_dir.glob("*") if (p / DIR).is_dir()) if platforms_dir.is_dir() else []:
        for path in sorted((platforms_dir / app / DIR).glob("*.yaml")):
            try:
                out.append((app, path.stem, load_monitor(path)))
            except Exception:  # noqa: BLE001, S112 —— 一个读不出来，别的照样盯
                continue
    return out


# (应用, 流程, 变量, 空跑, 等你停手几秒（None = 设置里的）, 报还要等多久) → 结果
RunFlow = Callable[[str, Flow, dict[str, str], bool, float | None, WaitReport | None], RunResult]


class ScreenWatch:
    """WatchPort 的实现。io 只用来截图（找窗口、不切前台）；读交给 run（执行器排队）。"""

    def __init__(self, platforms_dir: Path, io: ScreenIO, run: RunFlow, signal_dir: Path,
                 idle_remaining: Callable[[], float] = lambda: 0.0) -> None:
        self.platforms_dir = platforms_dir
        self.io = io
        self.run = run
        self.signal_dir = signal_dir
        self.idle_remaining = idle_remaining  # 还要等你停手几秒（执行器按设置里的「空闲多久后继续」算）

    def idle_wait(self, m: MonitorSpec) -> float:
        _, _, flow = self._config(m.key)
        return 0.0 if flow is None or flow.read_only else self.idle_remaining()  # 只截图的不用等

    def _config(self, key: str) -> tuple[str, MonitorConfig, Flow | None]:
        app, mid = key.split("/", 1)
        cfg = load_monitor(monitor_path(self.platforms_dir / app, mid))
        pack = load_packs(self.platforms_dir).get(app)
        path = next((p for p in pack.flow_paths() if p.stem == cfg.flow), None) if pack else None
        return app, cfg, Flow.load(path) if path else None

    def monitors(self) -> list[MonitorSpec]:
        out = []
        for app, mid, cfg in list_monitors(self.platforms_dir):
            out.append(MonitorSpec(f"{app}/{mid}", app, cfg.name, cfg.flow, cfg.inputs, cfg.signal is not None,
                                   cfg.every_minutes, cfg.paused, cfg.every_seconds))
        return out

    def _signal_shot(self, key: str) -> np.ndarray | None:
        _, cfg, flow = self._config(key)
        if cfg.signal is None or flow is None:
            return None
        try:
            geo = (self.io.locate_window(cfg.signal_window) if cfg.signal_window
                   else self.io.locate_window(flow.window, avoid=flow.other_titles(None)))
            shot = self.io.capture(geo)
        except CalibrationError:  # 窗口没开、最小化了：看不到信号，等它出来
            return None
        r, s = cfg.signal, geo.scale
        crop = shot[int(r.y * s):int((r.y + r.h) * s), int(r.x * s):int((r.x + r.w) * s)]
        return crop if crop.size else None

    def _baseline(self, key: str) -> Path:
        return self.signal_dir / f"{key}.png"

    def signal_changed(self, m: MonitorSpec) -> bool:
        now = self._signal_shot(m.key)
        if now is None:
            return False
        base = self._baseline(m.key)
        return not base.exists() or changed_pixels(read_image(base), now) >= SIGNAL_PIXELS

    def settle(self, m: MonitorSpec) -> None:
        now = self._signal_shot(m.key)
        if now is not None:
            write_image(self._baseline(m.key), now)

    def read(self, m: MonitorSpec, idle: float | None = None, on_wait: WaitReport | None = None) -> Reading:
        app, cfg, flow = self._config(m.key)
        if flow is None:
            return Reading(False, f"监控用的流程「{cfg.flow}」已经不在了（删掉了或改了名）：在监控设置里重新选一个")
        if any(getattr(s, "sends", False) for s in flow.steps):
            return Reading(False, f"流程「{flow.name}」会发送东西，监控不能用：换一个不会发送的流程")
        r = self.run(app, flow, cfg.inputs, False, idle, on_wait)
        if r.status is not RunStatus.OK:
            return Reading(False, r.reason or "没检查成", r.run_id)
        if not r.reads:
            return Reading(False, f"流程「{flow.name}」里没有「读取」步骤：在它最后加一个「读取」，框出要监控的地方", r.run_id)
        pieces = [Piece(b.kind, b.text) for read in r.reads for b in read.blocks
                  if b.kind == "image" or not volatile(b.text)]  # 时间、日期每次都变，对齐时只会捣乱
        return Reading(True, run_id=r.run_id, new_at=r.reads[0].new_at, pieces=pieces)
