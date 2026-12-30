"""macOS：把 EffectBoard 的特效画到屏幕上。

AppKit 的窗口只能在主线程上建、改、关，而 studio 的主线程被 uvicorn 占着、没有 Cocoa 的 run loop，
所以真正画图的是一个单独的小进程（本文件 --serve）：它的主线程跑 NSApplication，从 stdin 一行一行读 JSON。
MacOverlay 一创建就把它拉起来（启动要一秒左右，等到第一次 show() 再起，第一个单击的特效就画不出来了；
没有特效时它只是等着，不占 CPU）。show() 只是把事件写进它的 stdin；studio 退出时管道关掉，小进程读到 EOF 也跟着退出。

「鼠标此刻在哪」和 Windows 一样只认 MacOverlay 的 cursor（演示时是假的位置）：小进程有特效在播时在 stdout 说
active，MacOverlay 就每帧把 cursor() 发过去，直到它说 idle；小进程自己不读系统鼠标。

每个特效一个无边框透明窗口：鼠标穿透（ignoresMouseEvents）、置顶（屏保层级）、不抢焦点（不 activate，
小进程是 Accessory，不进 Dock）、所有桌面空间和全屏程序上都显示，sharingType = None 尽量不进截图。
图按 Retina 的像素画（EffectBoard 的 scale = backingScaleFactor），窗口位置换回点、左下角原点。

    uv run python -m cyber_worker.automation.io.mac_overlay    # 演示：屏幕中间依次播放各种特效和音效，不碰鼠标键盘
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable

import numpy as np

FRAME_SEC = 1 / 60
MODULE = "cyber_worker.automation.io.mac_overlay"  # 不能用 __name__：直接运行本文件演示时它是 __main__
MAX_SPAWNS = 3  # 小进程反复起不来（缺权限、缺依赖）就不再起了，免得每个特效都拉一个进程


def cursor_pos() -> tuple[float, float]:
    """鼠标此刻在哪（点，主屏左上角为原点；和 pynput、screencapture 一致）。"""
    import Quartz

    p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return float(p.x), float(p.y)


def cocoa_frame(x: int, y: int, w: int, h: int, scale: float, screen_h: float) -> tuple[float, float, float, float]:
    """EffectBoard 的图（像素，左上角原点）→ NSWindow 的 frame（点，主屏左下角原点）。"""
    return x / scale, screen_h - (y + h) / scale, w / scale, h / scale


class MacOverlay:
    """Overlay 的 macOS 实现：创建时启动画图的小进程，show() 只往它的 stdin 写事件。"""

    def __init__(self, cursor: Callable[[], tuple[float, float]] = cursor_pos) -> None:
        self._cursor = cursor
        self._proc: subprocess.Popen | None = None
        self._spawns = 0
        self._lock = threading.Lock()
        self._active = threading.Event()  # 小进程有特效在播：要每帧给它鼠标位置
        self._feeder: threading.Thread | None = None
        with self._lock:
            self._spawn()

    def show(self, kind: str, **kw) -> None:
        # 时间、鼠标位置在这边取：小进程刚启动的那一下要等一会儿，晚到的事件照样按发生时刻播（播完的就不画了）
        self._send({"kind": kind, "kw": kw, "t": time.monotonic(), "cursor": self._cursor()}, spawn=True)

    def close(self) -> None:
        with self._lock:
            if self._proc is not None:
                try:
                    self._proc.stdin.close()  # 小进程读到 EOF 自己退出
                except OSError:
                    pass
                self._proc = None
            self._active.clear()
            self._spawns = 0  # 主动关的不算「起不来」：和 Windows 一样，之后再 show() 照常重新开始

    def _send(self, msg: dict, *, spawn: bool = False) -> None:
        line = json.dumps(msg) + "\n"
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                if not spawn or self._spawns >= MAX_SPAWNS:
                    return
                self._spawn()
            try:
                self._proc.stdin.write(line)
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError):  # 小进程没了：下一次 show() 再起一个
                self._proc = None
                self._active.clear()

    def _spawn(self) -> None:
        self._spawns += 1
        self._proc = proc = subprocess.Popen([sys.executable, "-m", MODULE, "--serve"],
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        threading.Thread(target=self._listen, args=(proc,), name="effects-state", daemon=True).start()
        if self._feeder is None:
            self._feeder = threading.Thread(target=self._feed_cursor, name="effects-cursor", daemon=True)
            self._feeder.start()

    def _listen(self, proc: subprocess.Popen) -> None:
        """读小进程说的 active / idle；它退出了就当 idle。"""
        for line in proc.stdout:
            word = line.strip()
            if proc is self._proc and word in ("active", "idle"):  # 别的输出（库打的日志）不算
                (self._active.set if word == "active" else self._active.clear)()
        if proc is self._proc:
            self._active.clear()

    def _feed_cursor(self) -> None:
        """有特效在播时每帧发一次鼠标位置（拖动的路径、跟着鼠标的标签都靠它）；没有就在这里等，不空转。"""
        while True:
            self._active.wait()
            try:
                self._send({"cursor": self._cursor()})
            except Exception:  # noqa: BLE001, S110 —— 取不到位置这一帧就不发
                pass
            time.sleep(FRAME_SEC)


# ---------------- 画图的小进程 ----------------


class _Painter:
    """只在主线程里用：事件交给 EffectBoard，按帧把它给的图贴到各自的窗口上。"""

    def __init__(self) -> None:
        from AppKit import NSScreen

        from cyber_worker.automation.io.effects import EffectBoard

        primary = NSScreen.screens()[0]  # 主屏：坐标原点所在的那块
        self.scale = float(primary.backingScaleFactor())
        self.screen_h = float(primary.frame().size.height)
        self.board = EffectBoard(self.scale)
        self.windows: dict[int, object] = {}
        self.cursor = (0.0, 0.0)  # MacOverlay 最近发来的鼠标位置（像素）
        self._ticking = False

    def _px(self, p) -> tuple[float, float]:
        return p[0] * self.scale, p[1] * self.scale

    def handle(self, msg: dict) -> None:
        self.cursor = self._px(msg["cursor"])
        if "kind" not in msg:  # 只是更新鼠标位置
            return
        kw = dict(msg.get("kw") or {})
        if kw.get("at"):
            kw["at"] = self._px(kw["at"])
        self.board.handle(msg["kind"], kw, self.cursor, msg["t"])
        if not self._ticking:
            self.tick()

    def tick(self) -> None:
        from PyObjCTools import AppHelper

        try:
            sprites = self.board.frames(time.monotonic(), self.cursor)
            for key in [k for k in self.windows if k not in sprites]:
                self.windows.pop(key).close()
            for key, (x, y, img) in sprites.items():
                if key not in self.windows:
                    self.windows[key] = _window()
                self._update(self.windows[key], x, y, img)
        except Exception as e:  # noqa: BLE001 —— 一帧画坏了不要紧，别让小进程退出
            print(f"mac_overlay: {e!r}", file=sys.stderr)
        if self.board.active != self._ticking:  # 告诉 MacOverlay 要不要每帧发鼠标位置
            print("active" if self.board.active else "idle", flush=True)
        self._ticking = self.board.active
        if self._ticking:
            AppHelper.callLater(FRAME_SEC, self.tick)

    def _update(self, win, x: int, y: int, img: np.ndarray) -> None:
        import Quartz
        from AppKit import NSMakeRect

        h, w = img.shape[:2]
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)  # 不要 Core Animation 的隐式渐变：每帧的图就是最终效果
        layer = win.contentView().layer()
        layer.setContents_(cgimage(img))
        layer.setContentsScale_(self.scale)
        win.setFrame_display_(NSMakeRect(*cocoa_frame(x, y, w, h, self.scale, self.screen_h)), False)
        Quartz.CATransaction.commit()
        if not win.isVisible():  # 第一次贴完图再显示，免得闪一下空窗口
            win.orderFrontRegardless()


def _window():
    from AppKit import (
        NSBackingStoreBuffered,
        NSColor,
        NSMakeRect,
        NSScreenSaverWindowLevel,
        NSWindow,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorFullScreenAuxiliary,
        NSWindowCollectionBehaviorIgnoresCycle,
        NSWindowCollectionBehaviorStationary,
        NSWindowSharingNone,
        NSWindowStyleMaskBorderless,
    )

    win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, 1, 1), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
    win.setReleasedWhenClosed_(False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setHasShadow_(False)
    win.setIgnoresMouseEvents_(True)
    win.setLevel_(NSScreenSaverWindowLevel)
    win.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary
                               | NSWindowCollectionBehaviorIgnoresCycle
                               | NSWindowCollectionBehaviorFullScreenAuxiliary)
    win.setSharingType_(NSWindowSharingNone)  # 新系统的 ScreenCaptureKit 不一定理会，旧的截图方式能挡住
    win.setAnimationBehavior_(2)  # NSWindowAnimationBehaviorNone：出现、消失都不要系统动画
    win.contentView().setWantsLayer_(True)
    return win


def cgimage(img: np.ndarray):
    """预乘 alpha 的 BGRA uint8 → CGImage（内存里 BGRA = 小端的 premultiplied ARGB）。"""
    import Quartz
    from Foundation import NSData

    h, w = img.shape[:2]
    data = np.ascontiguousarray(img).tobytes()
    provider = Quartz.CGDataProviderCreateWithCFData(NSData.dataWithBytes_length_(data, len(data)))
    return Quartz.CGImageCreate(w, h, 8, 32, w * 4, Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB),
                                Quartz.kCGImageAlphaPremultipliedFirst | Quartz.kCGBitmapByteOrder32Little,
                                provider, None, False, Quartz.kCGRenderingIntentDefault)


def serve() -> None:
    """小进程的入口：主线程跑 NSApplication，另一个线程读 stdin，把事件交回主线程处理。"""
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
    from PyObjCTools import AppHelper

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # 不进 Dock、不抢焦点
    painter = _Painter()

    def read() -> None:
        for line in sys.stdin:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            AppHelper.callAfter(painter.handle, msg)
        os._exit(0)  # stdin 关了 = studio 退出或 close()：窗口随进程一起消失

    threading.Thread(target=read, name="effects-stdin", daemon=True).start()
    app.run()


def demo() -> None:
    """在屏幕中间依次播放各种特效和音效；只画、只出声，不移动鼠标、不点击、不按键。"""
    import Quartz

    from cyber_worker.automation.io.mac_sound import MacSound

    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    w, h = b.size.width, b.size.height
    pos = [w / 2, h / 2]
    screen, sound = MacOverlay(cursor=lambda: (pos[0], pos[1])), MacSound()

    class Both:  # 特效和音效一起演示（真正执行时 EffectsIO 也是这样同时触发两者）
        def show(self, kind, **kw):
            screen.show(kind, **kw)
            sound.play(kind, **kw)

        def close(self):
            screen.close()
            sound.close()

    overlay = Both()

    def at(dx, dy):
        pos[0], pos[1] = w / 2 + dx, h / 2 + dy

    steps = [
        ("单击", lambda: (at(-300, -120), overlay.show("click", button="left"))),
        ("右键", lambda: (at(-150, -120), overlay.show("click", button="right"))),
        ("双击", lambda: (at(0, -120), overlay.show("click", button="left"), time.sleep(0.09),
                         overlay.show("double", button="left"))),
    ]
    for name, fn in steps:
        print(name)
        fn()
        time.sleep(1.0)
    print("长按")
    at(150, -120)
    overlay.show("press", button="left")
    time.sleep(1.3)
    overlay.show("release", button="left")
    time.sleep(1.0)
    print("拖动")
    at(-300, 60)
    overlay.show("press", button="left")
    for i in range(40):
        at(-300 + i * 12, 60 + 40 * np.sin(i / 6))
        time.sleep(0.02)
    overlay.show("release", button="left")
    time.sleep(1.0)
    print("滚动")
    at(250, 60)
    for _ in range(3):
        overlay.show("scroll", dy=1)
        time.sleep(0.15)
    time.sleep(1.0)
    print("按键 / 输入")
    at(-100, 200)
    overlay.show("key", label="清空输入框")
    time.sleep(0.3)
    for ch in "你好，这是一条测试消息":
        overlay.show("type", text=ch)
        time.sleep(0.08)
    time.sleep(0.4)
    overlay.show("key", label="Enter")
    time.sleep(1.5)
    print("悬停")
    at(200, 200)
    overlay.show("hover", seconds=2.0)
    time.sleep(2.6)
    overlay.close()


if __name__ == "__main__":
    serve() if "--serve" in sys.argv else demo()
