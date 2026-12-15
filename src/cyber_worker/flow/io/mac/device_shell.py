"""投屏的手机 / 平板套一个设备外壳：外壳和投屏是一体的，投屏开着就在，不管窗口在直播窗里还是在你的桌面上。

外壳是一个无边框窗口，紧贴在投屏窗口上面一圈：屏幕那块是透明的（点下去照常点到投屏上），四个圆角盖住
（真机屏幕是圆角）。侧键照 Google Pixel：手机电源键在右侧上面、音量键在它下面；平板（横拿）两个键都在顶边靠右的角上
（电源键在外、音量键挨着它）。没有摄像头孔。导航键不画：设备开着三键导航时屏幕里自己有。
投屏窗口没有标题栏：按住外壳拖，窗口跟着走（像拿着手机挪位置）。

和 mac_overlay 一样，AppKit 窗口要在有消息循环的主线程里，所以画图的是一个小进程（本文件 --serve）：
每隔 TICK 秒问系统投屏窗口在哪、叠在第几层，跟着画、紧贴在它上面一层（你切到别的程序时一起被盖住）；
窗口缩起来 / 藏起来时外壳也藏。投屏进程退出，小进程跟着退出（工作室重启不影响）。
它也让设备的媒体音量跟着电脑音量（android.volume），投屏关了先把音量调回去再退出。
窗口在自己建的虚拟屏上时，设备转了方向就按 android.frame.fit 重新摆好（大小不变、只转方向）；
在你的屏幕上不自动摆，大小、位置你定。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from cyber_worker.flow.io.android.frame import RIM, Rect, bezel, fit

OUR_VENDOR = 0xC0DE  # 自己建的虚拟屏（display.py 里设的厂商号）

TICK = 0.15  # 秒：多久看一次投屏窗口在哪
SCREEN_OFF = (8, 8, 10, 255)  # 投屏窗口出来前屏幕那块的颜色：没亮的屏幕
READY_WAIT = 5.0  # 秒：先开的外壳最多等这么久画好（再久就不等，照样开投屏）
PID_WAIT = 15.0  # 秒：先开的外壳等投屏进程号最多这么久，等不到就自己退出
VOLUME_TICK = 0.5  # 秒：多久看一次电脑音量
SETTLE = 1.0  # 秒：摆过窗口以后这么久内不再摆（等它自己画好）
SLOP = 3.0  # 点：窗口离该在的地方差这么多以内不动它
SCALE = 2.0  # 外壳按两倍像素画，放大看也不糊
SHELL = (96, 99, 106)  # 金属边
BODY = (10, 10, 12)  # 边框（黑）
KEY = (74, 77, 84)  # 侧键
# 手机侧键位置（占机身高，从顶端算）：照 Google Pixel，从 Android Studio 模拟器的 Pixel 6 外壳图量的
PHONE_POWER = (0.253, 0.315)
PHONE_VOLUME = (0.366, 0.492)
# 平板（横拿）侧键位置（占机身宽，从左边算）：常见平板（Pixel Tablet、三星 Galaxy Tab S）两个键都在顶边靠右的角上
TABLET_VOLUME = (0.74, 0.82)
TABLET_POWER = (0.85, 0.90)
# 侧键突出多少（占屏幕短边）：真机上手机和平板侧键凸出的毫米数差不多，
# 平板屏幕宽，比例取小一些，在虚拟屏上画出来和手机凸得一样多（约 4.7 点）
KEY_OUT = {"手机": 0.012, "平板": 0.0083}


def margin(short: float) -> float:
    """外壳窗口比投屏窗口每边多出来的：外壳 + 侧键突出 + 阴影。"""
    return short * 0.012 + short * 0.04


def draw(w: float, h: float, kind: str, scale: float = SCALE, dark: bool = False) -> Image.Image:
    """外壳图（RGBA，按 scale 倍像素）：中间屏幕那块透明，四个屏幕圆角是黑的；图比屏幕每边大 bezel + margin。
    dark = 屏幕那块涂黑（投屏窗口还没出来时，看着像设备屏幕没亮）。"""
    short = min(w, h)
    natural_landscape = kind == "平板"  # 平板按横拿画侧键，手机按竖拿画；不是这个方向就画好再转
    turned = (w > h) != natural_landscape
    nw, nh = (h, w) if turned else (w, h)
    b, pad = bezel(kind, short), margin(short)
    rim = max(1.5, RIM * short)
    key_out = short * KEY_OUT.get(kind, KEY_OUT["手机"])
    px = lambda v: round(v * scale)  # noqa: E731
    size = (px(nw + 2 * (b + pad)), px(nh + 2 * (b + pad)))
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    ox, oy = px(pad), px(pad)
    bw, bh = px(nw + 2 * b), px(nh + 2 * b)
    screen_r = short * (0.075 if kind == "手机" else 0.035)
    outer = px(screen_r + b)
    if kind == "平板":  # 横拿时顶边靠右：电源键在最靠角的地方，音量键紧挨在它左边
        for left, right in (TABLET_VOLUME, TABLET_POWER):
            d.rounded_rectangle((ox + bw * left, oy - px(key_out), ox + bw * right, oy + 4), px(2), fill=KEY)
    else:  # 右侧：上面电源键，下面长一点的音量键
        for top, bottom in (PHONE_POWER, PHONE_VOLUME):
            d.rounded_rectangle((ox + bw - 4, oy + bh * top, ox + bw + px(key_out), oy + bh * bottom), px(2), fill=KEY)
    d.rounded_rectangle((ox, oy, ox + bw, oy + bh), outer, fill=SHELL)
    d.rounded_rectangle((ox + px(rim), oy + px(rim), ox + bw - px(rim), oy + bh - px(rim)), outer - px(rim), fill=BODY)
    screen_box = (ox + px(b), oy + px(b), ox + px(b + nw) - 1, oy + px(b + nh) - 1)
    hole = Image.new("L", size, 0)  # 屏幕：圆角矩形挖空（圆角外面留黑，盖住投屏窗口的直角）
    ImageDraw.Draw(hole).rounded_rectangle(screen_box, px(screen_r), fill=255)
    if dark:
        ImageDraw.Draw(img).rounded_rectangle(screen_box, px(screen_r), fill=SCREEN_OFF)
    else:
        img.putalpha(Image.fromarray(np.minimum(np.asarray(img.getchannel("A")), 255 - np.asarray(hole))))
    square = Image.new("L", size, 0)  # 屏幕整块：阴影不能透进屏幕里
    ImageDraw.Draw(square).rectangle(screen_box, fill=255)
    if turned:
        img, square = img.rotate(90, expand=True), square.rotate(90, expand=True)
    alpha = img.getchannel("A").point(lambda v: 110 if v else 0)  # 软阴影：往下一点、模糊
    alpha = alpha.filter(ImageFilter.GaussianBlur(px(short * 0.015)))
    alpha = alpha.transform(img.size, Image.Transform.AFFINE, (1, 0, 0, 0, 1, -px(short * 0.012)))
    alpha = Image.fromarray(np.minimum(np.asarray(alpha), 255 - np.asarray(square)))
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.putalpha(alpha)
    out.alpha_composite(img)
    return out


def premultiplied_bgra(img: Image.Image) -> np.ndarray:
    a = np.asarray(img.convert("RGBA")).astype(np.float32)
    rgb = a[..., :3] * (a[..., 3:4] / 255.0)
    return np.dstack([rgb[..., 2], rgb[..., 1], rgb[..., 0], a[..., 3]]).astype(np.uint8)


def _pid_file(pid: int):
    from pathlib import Path
    return Path(tempfile.gettempdir()) / f"cw-device-shell-{pid}.pid"


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


_STARTED: dict[int, subprocess.Popen] = {}  # 本进程开的外壳（按投屏进程号）：poll 顺便回收退出了的，免得僵尸进程被当成还活着


def ensure(pid: int, natural: tuple[int, int], kind: str, adb: tuple[str, str] | None = None) -> None:
    """给这个投屏进程套上外壳（已经套着就不再开）。外壳小进程自己跟着投屏活：投屏退出它就退出。
    工作室重启前开的外壳不是本进程的子进程，按临时文件夹里记下的进程号认。"""
    for key, started in list(_STARTED.items()):
        if started.poll() is not None:
            del _STARTED[key]
    if pid in _STARTED:
        return
    mark = _pid_file(pid)
    try:
        if alive(int(mark.read_text())):
            return
    except (OSError, ValueError):
        pass
    args = json.dumps({"pid": pid, "natural": list(natural), "kind": kind, "adb": list(adb) if adb else None})
    proc = subprocess.Popen([sys.executable, "-m", "cyber_worker.flow.io.mac.device_shell", "--serve", args],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, start_new_session=True)
    _STARTED[pid] = proc
    mark.write_text(str(proc.pid))


class Early:
    """投屏开起来之前先开好的外壳：prepare 等它画好，attach(进程号) 交给它跟着那个投屏。"""

    def __init__(self, proc: subprocess.Popen) -> None:
        self.proc = proc

    def attach(self, pid: int) -> None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.write(f"{pid}\n".encode())
                self.proc.stdin.close()
        except OSError:
            return
        _STARTED[pid] = self.proc
        _pid_file(pid).write_text(str(self.proc.pid))


def prepare(natural: tuple[int, int], kind: str, rect: Rect, adb: tuple[str, str] | None = None) -> Early:
    """投屏还没开：先在 rect（投屏窗口一出来就在的地方）画好外壳，屏幕黑着；画好才回（最多 READY_WAIT）。
    这样录像里窗口一出现就带着外壳，不会先看到一个光秃秃的窗口。"""
    args = json.dumps({"pid": 0, "natural": list(natural), "kind": kind, "rect": list(rect),
                       "adb": list(adb) if adb else None})
    proc = subprocess.Popen([sys.executable, "-m", "cyber_worker.flow.io.mac.device_shell", "--serve", args],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
    ready = threading.Event()

    def heard() -> None:
        if proc.stdout is not None:
            proc.stdout.readline()
        ready.set()

    threading.Thread(target=heard, daemon=True, name="shell-ready").start()
    ready.wait(READY_WAIT)
    return Early(proc)


def windows_front_to_back() -> list[dict]:
    import Quartz
    return list(Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or [])


def window_of(pid: int, listed: list[dict] | None = None) -> tuple[Rect, int] | None:
    """这个进程最大的那个普通窗口在哪（系统说的，点）和它的窗口号。"""
    best = None
    for w in windows_front_to_back() if listed is None else listed:
        if int(w.get("kCGWindowOwnerPID", 0)) != pid or int(w.get("kCGWindowLayer", 0)) != 0:
            continue
        b = w["kCGWindowBounds"]
        r = (float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"]))
        if best is None or r[2] * r[3] > best[0][2] * best[0][3]:
            best = (r, int(w["kCGWindowNumber"]))
    return best


def virtual_screen(r: Rect) -> Rect | None:
    """窗口中心所在的屏幕是自己建的虚拟屏：返回它的范围；是你的屏幕返回 None。"""
    import Quartz
    err, ids, n = Quartz.CGGetDisplaysWithPoint((r[0] + r[2] / 2, r[1] + r[3] / 2), 1, None, None)
    if err or not n or Quartz.CGDisplayVendorNumber(ids[0]) != OUR_VENDOR:
        return None
    b = Quartz.CGDisplayBounds(ids[0])
    return (b.origin.x, b.origin.y, b.size.width, b.size.height)


def right_above(listed: list[dict], mine: int, target: int) -> bool:
    """外壳是不是正好在投屏窗口上面一层（系统给的窗口列表从前往后排）。"""
    numbers = [int(w.get("kCGWindowNumber", 0)) for w in listed]
    return mine in numbers and target in numbers and numbers.index(target) - numbers.index(mine) == 1


def near(a: Rect, b: Rect) -> bool:
    return all(abs(x - y) <= SLOP for x, y in zip(a, b, strict=True))


class _Follower:
    """只在小进程的主线程里用。"""

    def __init__(self, pid: int, natural: tuple[int, int], kind: str, volume=None) -> None:
        from AppKit import NSScreen
        self.pid, self.natural, self.kind, self.volume = pid, natural, kind, volume
        self.primary_h = float(NSScreen.screens()[0].frame().size.height)
        self.win = _window(self)
        self.drawn: tuple | None = None
        self.moved = 0.0
        self.drag: tuple[float, float, Rect] | None = None  # 按住外壳时：鼠标起点、窗口起点
        self.early = False  # 投屏窗口出来前先画好的（屏幕涂黑），等窗口出来再换成透明的
        self.born = time.monotonic()

    def tick(self) -> None:
        from PyObjCTools import AppHelper
        if not self.pid:  # 先开的外壳还在等投屏进程号
            if time.monotonic() - self.born > PID_WAIT:
                os._exit(0)
            AppHelper.callLater(TICK / 3, self.tick)
            return
        if not alive(self.pid):  # 投屏关了：设备音量调回去，外壳跟着走
            if self.volume is not None:
                self.volume.restore()
            os._exit(0)
        try:
            if self.drag is None:
                self._tick()
        except Exception as e:  # noqa: BLE001 —— 一次没跟上不要紧，别让小进程退出
            print(f"device_shell: {e!r}", file=sys.stderr)
        AppHelper.callLater(TICK, self.tick)

    def _tick(self) -> None:
        listed = windows_front_to_back()
        found = window_of(self.pid, listed)
        if found is None:  # 缩起来、藏起来了（先画好的外壳等窗口出来，不藏）
            if self.early:
                return
            if self.win.isVisible():
                self.win.orderOut_(None)
            return
        r, number = found
        if self.early:  # 投屏窗口出来了：屏幕那块换成透明的
            self.early, self.drawn = False, None
        screen = virtual_screen(r)
        if screen is not None:  # 在虚拟屏上：转了方向就重新摆
            want = fit(screen, self.natural, self.kind, r[2] > r[3])
            if not near(r, want) and time.monotonic() - self.moved > SETTLE:
                self._place(want)
                self.moved = time.monotonic()
                return
        key = (round(r[2]), round(r[3]), round(r[0]), round(r[1]))
        if key != self.drawn or not self.win.isVisible():
            self._paint(r)
            self.drawn = key
        if not right_above(listed, int(self.win.windowNumber()), number):
            from AppKit import NSWindowAbove
            self.win.orderWindow_relativeTo_(NSWindowAbove, number)

    def _ax_window(self):
        from cyber_worker.flow.io.mac import ax
        wins = ax.attr(ax.AX.AXUIElementCreateApplication(self.pid), "AXWindows") or []
        sized = [(f[2] * f[3], i) for i, x in enumerate(wins) if (f := ax.frame_of(x)) is not None]
        return wins[max(sized)[1]] if sized else None

    def _place(self, rect: Rect) -> None:
        from AppKit import NSPoint, NSSize

        from cyber_worker.flow.io.mac import ax
        w = self._ax_window()
        if w is None:
            return
        ax.AX.AXUIElementSetAttributeValue(w, "AXSize", ax.AX.AXValueCreate(ax.AX.kAXValueCGSizeType,
                                                                            NSSize(rect[2], rect[3])))
        ax.AX.AXUIElementSetAttributeValue(w, "AXPosition", ax.AX.AXValueCreate(ax.AX.kAXValueCGPointType,
                                                                                NSPoint(rect[0], rect[1])))

    def press(self, at: tuple[float, float]) -> None:
        found = window_of(self.pid)
        self.drag = (at[0], at[1], found[0]) if found else None

    def dragged(self, at: tuple[float, float]) -> None:
        """按住外壳拖：投屏窗口和外壳一起挪（AppKit 的 y 朝上，系统窗口坐标 y 朝下）。"""
        if self.drag is None:
            return
        from AppKit import NSPoint

        from cyber_worker.flow.io.mac import ax
        x0, y0, r = self.drag
        x, y = r[0] + at[0] - x0, r[1] - (at[1] - y0)
        w = self._ax_window()
        if w is not None:
            ax.AX.AXUIElementSetAttributeValue(w, "AXPosition", ax.AX.AXValueCreate(ax.AX.kAXValueCGPointType,
                                                                                    NSPoint(x, y)))
        self._paint((x, y, r[2], r[3]), reuse=True)

    def released(self) -> None:
        self.drag = None
        self.drawn = None

    def paint_early(self, r: Rect) -> None:
        """投屏窗口还没出来：在它要出现的地方先画好外壳（屏幕黑着），窗口出来时外壳已经在了。"""
        self.early = True
        self._paint(r, dark=True)
        self.win.orderFrontRegardless()

    def _paint(self, r: Rect, reuse: bool = False, dark: bool = False) -> None:
        import Quartz
        from AppKit import NSMakeRect

        from cyber_worker.flow.io.mac_overlay import cgimage
        layer = self.win.contentView().layer()
        if reuse and layer.contents() is not None:  # 拖的时候大小不变：只挪位置
            frame = self.win.frame()
            w, h = frame.size.width, frame.size.height
        else:
            img = draw(r[2], r[3], self.kind, dark=dark)
            w, h = img.size[0] / SCALE, img.size[1] / SCALE
        x, y = r[0] + r[2] / 2 - w / 2, r[1] + r[3] / 2 - h / 2
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        if not reuse or layer.contents() is None:
            layer.setContents_(cgimage(premultiplied_bgra(img)))
            layer.setContentsScale_(SCALE)
        self.win.setFrame_display_(NSMakeRect(x, self.primary_h - y - h, w, h), False)
        Quartz.CATransaction.commit()


_FOLLOWER: _Follower | None = None


def _view_class():
    """外壳的内容视图：按住外壳（不透明的地方）拖动窗口；透明的屏幕那块点下去直接到投屏上。"""
    from AppKit import NSEvent, NSView

    class DeviceShellView(NSView):
        def acceptsFirstMouse_(self, _event):
            return True

        def mouseDown_(self, _event):
            p = NSEvent.mouseLocation()
            if _FOLLOWER is not None:
                _FOLLOWER.press((p.x, p.y))

        def mouseDragged_(self, _event):
            p = NSEvent.mouseLocation()
            if _FOLLOWER is not None:
                _FOLLOWER.dragged((p.x, p.y))

        def mouseUp_(self, _event):
            if _FOLLOWER is not None:
                _FOLLOWER.released()

    return DeviceShellView


def _window(follower: _Follower):
    from AppKit import (
        NSBackingStoreBuffered,
        NSColor,
        NSMakeRect,
        NSWindow,
        NSWindowCollectionBehaviorIgnoresCycle,
        NSWindowCollectionBehaviorManaged,
        NSWindowStyleMaskBorderless,
    )
    global _FOLLOWER
    _FOLLOWER = follower
    win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, 1, 1), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
    win.setReleasedWhenClosed_(False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setHasShadow_(False)  # 阴影画在图里
    # 不设 ignoresMouseEvents：全透明的地方（屏幕那块）系统自己让点击穿过去，外壳那圈接住拖动
    win.setCollectionBehavior_(NSWindowCollectionBehaviorManaged | NSWindowCollectionBehaviorIgnoresCycle)
    win.setAnimationBehavior_(2)  # 出现、消失都不要系统动画
    view = _view_class().alloc().initWithFrame_(NSMakeRect(0, 0, 1, 1))
    view.setWantsLayer_(True)
    win.setContentView_(view)
    return win


def serve(raw: str) -> None:
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
    from PyObjCTools import AppHelper
    args = json.loads(raw)
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # 不进 Dock
    volume = None
    if args.get("adb"):
        from pathlib import Path

        from cyber_worker.flow.io.android.adb import Adb
        from cyber_worker.flow.io.android.volume import VolumeFollower
        volume = VolumeFollower(Adb(Path(args["adb"][0]), args["adb"][1]))

        def follow() -> None:  # 电脑音量变了：设备音量跟着调（adb 慢，不放在画外壳的主线程里）
            while True:
                try:
                    volume.tick()
                except Exception as e:  # noqa: BLE001 —— 一次没调上不要紧
                    print(f"device_shell volume: {e!r}", file=sys.stderr)
                time.sleep(VOLUME_TICK)

        threading.Thread(target=follow, daemon=True, name="shell-volume").start()
    follower = _Follower(int(args["pid"]), tuple(args["natural"]), str(args["kind"]), volume)
    if args.get("rect"):
        follower.paint_early(tuple(args["rect"]))
    if not follower.pid:  # 先开的外壳：画好了告诉工作室，再等投屏的进程号
        def wait_pid() -> None:
            print("ready", flush=True)
            line = sys.stdin.readline().strip()
            AppHelper.callAfter(setattr, follower, "pid", int(line) if line.isdigit() else 0)

        threading.Thread(target=wait_pid, daemon=True, name="shell-pid").start()
    AppHelper.callAfter(follower.tick)
    app.run()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--serve":
        serve(sys.argv[2])
