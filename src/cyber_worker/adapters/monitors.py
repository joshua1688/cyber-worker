"""监控的落地：带「监控」步骤、开了「自动运行」的流程就是监控（「监控」步骤下面的「自动运行」，存在流程文件的 auto 里）。
盯几个群的，每个群一个监控（键「应用/流程文件名#群名」），各记各读到哪。
有变化时靠截图比对（不动鼠标）：跟着名字找列表里那一行，或者正开着的监控区域；读靠跑流程拿「监控」步骤读到的东西：要动鼠标的进执行器排队，只读不动的（一直开着的窗口）直接读。
决策层通过 engine/ports/monitor.WatchPort 用它。
"""

from __future__ import annotations

import glob
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np

from cyber_worker.adapters.loader import load_packs
from cyber_worker.engine.ports.monitor import MonitorSpec, Piece, Reading, WaitReport
from cyber_worker.flow.io.base import CalibrationError, ScreenIO
from cyber_worker.flow.locator.named import find_name, row_of, title_has, title_strip
from cyber_worker.flow.locator.text import in_points, volatile
from cyber_worker.flow.runner import RunResult, RunStatus
from cyber_worker.flow.schema import Flow, Read
from cyber_worker.flow.screenshot.storage import read_image, write_image
from cyber_worker.flow.vision.detect import changed_pixels
from cyber_worker.flow.vision.ocr import Ocr
from cyber_worker.flow.vision.read import separators
from cyber_worker.flow.vision.window_watch import WindowWatch

# 信号那一块变了多少个像素（缩到一半以后）才算变了：一两个字、一个未读数红点都过得去，光标闪一下（十来个）不算。
# 按个数不按比例：框得大的时候，多一行字只占一点点，按比例就看不出来了
SIGNAL_PIXELS = 40
# 名字那一行小：一个小红点（8 点见方）也要看得出来；整个窗口先粗看一眼，一点没变就不用认字
ROW_PIXELS = 10
FRAME_PIXELS = 6


def monitor_key(app: str, stem: str, target: str | None = None) -> str:
    return f"{app}/{stem}" + (f"#{target}" if target else "")


def parse_key(key: str) -> tuple[str, str, str | None]:
    """「应用/流程文件名#群名」→ (应用, 流程文件名, 群名或 None)。"""
    app, rest = key.split("/", 1)
    stem, _, target = rest.partition("#")
    return app, stem, target or None


def watchable(flow: Flow) -> bool:
    """能自动运行：有「监控」步骤，又不会发送（自动跑的流程不能替你发东西）。"""
    return any(isinstance(s, Read) for s in flow.steps) and not any(getattr(s, "sends", False) for s in flow.steps)


def flow_specs(app: str, stem: str, flow: Flow) -> list[MonitorSpec]:
    """这个流程的监控：没开自动运行、不能自动运行的没有；盯几个群就几个。"""
    auto = flow.auto
    if auto is None or not watchable(flow):
        return []
    targets: list[str | None] = list(auto.targets) if auto.var else [None]
    live = auto.when == "live" and flow.read_only  # 「一直」只给不动鼠标的流程
    return [MonitorSpec(monitor_key(app, stem, t), app, flow.name + (f" · {t}" if t else ""), stem,
                        {auto.var: t} if auto.var and t else {}, auto.when == "signal",
                        auto.every_minutes, not auto.on, auto.every_seconds if live else None)
            for t in targets]


def all_specs(platforms_dir: Path) -> list[MonitorSpec]:
    out = []
    for app, pack in sorted(load_packs(platforms_dir).items()):
        for path in pack.flow_paths():
            try:
                out += flow_specs(app, path.stem, Flow.load(path))
            except Exception:  # noqa: BLE001, S112 —— 一个读不出来，别的照样盯
                continue
    return out


# (应用, 流程, 变量, 空跑, 等你停手几秒（None = 设置里的）, 报还要等多久) → 结果
RunFlow = Callable[[str, Flow, dict[str, str], bool, float | None, WaitReport | None], RunResult]


class ScreenWatch:
    """WatchPort 的实现。io 只用来截图（找窗口、不切前台）；读交给 run（执行器排队）。"""

    def __init__(self, platforms_dir: Path, io: ScreenIO, run: RunFlow, signal_dir: Path,
                 idle_remaining: Callable[[], float] = lambda: 0.0, ocr: Ocr | None = None,
                 window_watch: WindowWatch | None = None) -> None:
        self.platforms_dir = platforms_dir
        self.ocr = ocr  # 跟着名字找那一行、看标题是不是它；没有就只比监控区域
        self._frames: dict[str, np.ndarray] = {}  # 上一次看到的整个窗口：没变就不用认字
        self.io = io
        self.run = run
        self.signal_dir = signal_dir
        self.idle_remaining = idle_remaining  # 还要等你停手几秒（执行器按设置里的「空闲多久后继续」算）
        # 按区域订阅画面变化：关心的那块没变就不用截图比；变了（或者盯不了）照旧截图比
        self.window_watch = window_watch
        self.wake = window_watch.wake if window_watch is not None else None

    def monitors(self) -> list[MonitorSpec]:
        specs = all_specs(self.platforms_dir)
        if self.window_watch is not None:  # 删了、暂停了、不是「画面变化」的：那一路画面关掉
            self.window_watch.keep_only({m.key for m in specs if m.signal and not m.paused})
        return specs

    def _watched(self, key: str) -> bool | None:
        """按订阅看关心的那块变过没有：没变 False、变了 True、盯不了 None。第一次开始盯时返回 None（先截图比一次）。"""
        ww = self.window_watch
        if ww is None:
            return None
        got = ww.state(key)
        if got is not None:
            return got
        target = self._target(key)
        if target is not None:
            ww.ensure(key, *target)  # 开始盯：开流之前变过的看不到，这一次照旧截图比
        return None

    def _target(self, key: str):
        """要盯的窗口和那一块（窗口里的点）：固定提示位置 → 那块；跟着名字找的 → 整个窗口（名字那行会上下挪）；否则监控区域。"""
        _, flow = self._flow(key)
        read = next((s for s in flow.steps if isinstance(s, Read)), None) if flow else None
        if flow is None or flow.auto is None or read is None:
            return None
        auto = flow.auto
        win = auto.signal_win if auto.signal else read.win
        try:
            geo = self.io.locate_window(flow.window_for(win), avoid=flow.other_titles(win))
        except (CalibrationError, ValueError):
            return None
        if auto.signal:
            r = auto.signal
            return geo, (r.x, r.y, r.w, r.h)
        named = parse_key(key)[2] or (read.find if read.find and "{" not in read.find else None)
        return geo, (None if named else (read.x, read.y, read.w, read.h))

    def _flow(self, key: str) -> tuple[str, Flow | None]:
        app, stem, _ = parse_key(key)
        pack = load_packs(self.platforms_dir).get(app)
        path = next((p for p in pack.flow_paths() if p.stem == stem), None) if pack else None
        return app, Flow.load(path) if path else None

    def idle_wait(self, m: MonitorSpec) -> float:
        _, flow = self._flow(m.key)
        return 0.0 if flow is None or flow.read_only else self.idle_remaining()  # 只截图的不用等

    def _looks(self, key: str, all_kinds: bool = False) -> dict[str, np.ndarray]:
        """这一刻要比的几块（只截图，不动鼠标）：
        fixed = 你点过的固定提示位置（图标上的红点）；
        area = 正开着的就是它（标题里有名字）、或者没指定盯谁时：监控区域本身；
        row = 列表里名字那一行（跟着名字找，行上下挪了也跟得上）。
        all_kinds：读完记样子时，开着的聊天和名字那一行都记下来。"""
        target = parse_key(key)[2]
        _, flow = self._flow(key)
        read = next((s for s in flow.steps if isinstance(s, Read)), None) if flow else None
        if flow is None or flow.auto is None or read is None:
            return {}
        auto = flow.auto
        win = auto.signal_win if auto.signal else read.win
        try:
            geo = self.io.locate_window(flow.window_for(win), avoid=flow.other_titles(win))
            shot = self.io.capture(geo)
        except (CalibrationError, ValueError):  # 窗口没开、最小化了：看不到，等它出来
            return {}
        s = geo.scale

        def crop(x: float, y: float, w: float, h: float) -> np.ndarray:
            c = shot[int(y * s):int((y + h) * s), int(x * s):int((x + w) * s)]
            return c.copy() if c.size else np.zeros((1, 1, 3), np.uint8)

        if auto.signal:
            r = auto.signal
            return {"fixed": crop(r.x, r.y, r.w, r.h)}
        region = (read.x, read.y, read.w, read.h)
        name = target or (read.find if read.find and "{" not in read.find else None)
        if not name or self.ocr is None:
            return {"area": crop(*region)}
        prev = self._frames.get(key)
        self._frames[key] = shot
        if not all_kinds and prev is not None and prev.shape == shot.shape and changed_pixels(prev, shot) < FRAME_PIXELS:
            return {}  # 整个窗口都没变：不用认字
        out = {}
        strip = title_strip(region)
        if strip is not None and title_has(self.ocr.read(crop(*strip)), name):
            out["area"] = crop(*region)
            if not all_kinds:
                return out
        boxes = in_points(self.ocr.read(shot), s)
        box = find_name(boxes, name)
        if box is not None:
            cuts = [c / s for c in separators(shot, s)]
            out["row"] = crop(*row_of(box, cuts, shot.shape[1] / s))
        return out

    def _baseline(self, key: str, kind: str) -> Path:
        return self.signal_dir / f"{key}.{kind}.png"

    def signal_changed(self, m: MonitorSpec) -> bool:
        if not list(self.signal_dir.glob(f"{glob.escape(m.key)}.*.png")):
            return True  # 还没记过样子（第一次、记录被清掉了）：先去看一次
        if self._watched(m.key) is False:
            return False  # 关心的那块从上次读完到现在一下都没变过：不用截图
        for kind, now in self._looks(m.key).items():
            base = self._baseline(m.key, kind)
            if not base.exists():
                return True
            old = read_image(base)
            if old.shape[:2] != now.shape[:2]:  # 名字那一行高矮差一两个像素：缩成一样大再比
                now = cv2.resize(now, (old.shape[1], old.shape[0]))
            if changed_pixels(old, now) >= (ROW_PIXELS if kind == "row" else SIGNAL_PIXELS):
                return True
        return False

    def settle(self, m: MonitorSpec) -> None:
        if self.window_watch is not None:
            self.window_watch.settle(m.key)
        for kind, now in self._looks(m.key, all_kinds=True).items():
            write_image(self._baseline(m.key, kind), now)

    def read(self, m: MonitorSpec, idle: float | None = None, on_wait: WaitReport | None = None) -> Reading:
        app, flow = self._flow(m.key)
        if flow is None:
            return Reading(False, "这个流程已经不在了（删掉了或改了名）")
        if any(getattr(s, "sends", False) for s in flow.steps):
            return Reading(False, f"流程「{flow.name}」会发送东西，不能自动运行：去掉「发送」那一步")
        r = self.run(app, flow, m.inputs, False, idle, on_wait)
        if r.status is not RunStatus.OK:
            return Reading(False, r.reason or "没检查成", r.run_id)
        if not r.reads:
            return Reading(False, f"流程「{flow.name}」里没有「监控」步骤：在它最后加一个「监控」，框出要盯的地方", r.run_id)
        pieces = [Piece(b.kind, b.text, b.who) for read in r.reads for b in read.blocks
                  if b.kind == "image" or b.who or not volatile(b.text)]  # 时间、日期每次都变，对齐时只会捣乱
        return Reading(True, run_id=r.run_id, pieces=pieces)
