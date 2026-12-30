"""投屏的设备转方向时，整台设备（外壳 + 屏幕里的画面）绕自己的中心转过去。

投屏窗口是别的程序的，转不了；它一变方向就是新的横竖。所以在上面另开一个窗口画一台「替身」：新方向的外壳先反着转
90 度（正好是没转之前设备的样子），再转到新方向；这时真窗口先挪到屏幕下沿外面（藏起来再露出来会掉到别的窗口后面，
还会晚零点几秒才换好画面）。
屏幕里是转之前的画面，它不跟着外壳歪，一直正着：真的设备转过来，人看到的内容也一直是正的。画面怎么变看内容（scene），
不认应用：页面里认得出视频的，只有视频那一块从原位放大到全屏后的位置（退出时缩回原位），别的原地淡掉；
认不出的（打开、退出横屏游戏）旧画面不放大也不缩小，原样淡掉：竖屏里没有它的位置，缩成一小条很怪。
转正了把真窗口摆回来、平常的外壳在底下画好，旧画面再淡掉，下面就是实时画面。横竖两个方向的中心是同一个点（android.frame.fit），只转不挪。
在虚拟屏上，转之前的画面从工作室录屏的告示板取（automation/frame_board），不自己截屏：会把直播堵停；
在你的屏幕上用你点下去那一刻截的一张（device_shell.clicked）。靠边放不下时中心边转边挪、边缩。只在外壳小进程的主线程里用。
"""
from __future__ import annotations

import math
import threading
import time
from typing import NamedTuple

import numpy as np

from cyber_worker.automation.frame_board import picture_at
from cyber_worker.automation.io.android.frame import Rect
from cyber_worker.automation.vision.video_box import Box, fills, find_video, fitted, ground_beside

TURN = 0.42  # 秒：转过去用多久
EASE = (0.3, 0.0, 0.1, 1.0)  # 起步快、收得慢（和手机 App 全屏看视频一样）
FADE = 0.16  # 秒：旧画面淡掉用多久
STEP = 1 / 60  # 秒：多久看一次该做下一步没有
HOLD = 0.12  # 秒：真窗口摆到位以后再等这么久（等它按新大小画好）
ABOVE = 3  # 替身在哪一层（NSFloatingWindowLevel，普通窗口上面）
PEEK = 1.0  # 点：真窗口挪到屏幕下沿外面时还留多高在屏上（全挪出去系统会拉回来）
EARLIER = 0.25  # 秒：取多久以前的画面当「转之前」的（投屏换窗口大小之前，画面已经先变了方向、缩成一条）
LEAVE = 0.6  # 整页在转到这么多的时候淡完
DIM = 110  # 视频旁边的底色最亮到这里才跟着用；再亮（白的网页）全屏以后也是黑边
CLEAR = 0.25  # 秒：替身先原样盖着，等真窗口挪开再转；最多等这么久
GIVE_UP = 1.5  # 秒：转完以后真窗口最多等这么久


class Scene(NamedTuple):
    """屏幕里怎么变。长度都是点，位置以屏幕中心为原点、y 朝上；画面都是正着的。"""
    page: tuple[float, float]  # 整页从几倍变到几倍（1 = 正好是它自己那个方向的屏幕大小）
    fade: bool  # 整页边转边淡掉
    video: tuple[Rect, Rect] | None = None  # 视频那一块从哪变到哪：中心 x、y、宽、高


def _centred(box: Box, w: float, h: float) -> Rect:
    return ((box[0] + box[2] / 2 - 0.5) * w, (0.5 - box[1] - box[3] / 2) * h, box[2] * w, box[3] * h)


def scene(picture_wide: bool, old: Rect, want: Rect, box: Box | None) -> Scene:
    """box = 视频在竖屏页面里的哪一块（比例）；没有视频、不知道在哪是 None。old / want = 转之前、之后屏幕的大小。"""
    to_wide = want[2] > want[3]
    if picture_wide == to_wide:  # 拿到的已经是转过来以后的画面
        return Scene((old[2] / want[2], 1.0), False)
    tall, wide = (old, want) if to_wide else (want, old)
    if box is not None:
        inline = _centred(box, tall[2], tall[3])
        full = _centred(fitted(inline[2] / inline[3], wide[2] / wide[3]), wide[2], wide[3])
        return Scene((1.0, 1.0), True, (inline, full) if to_wide else (full, inline))
    return Scene((1.0, 1.0), True)


def start_angle(kind: str, wide: bool) -> float:
    """替身从几度开始（弧度，逆时针为正）：外壳图是从设备平常的拿法逆时针转出来的（device_shell.draw），
    转离平常的拿法就逆时针转，转回来就顺时针转。"""
    away = wide != (kind == "平板")  # 手机平常竖着拿，平板平常横着拿
    return -math.pi / 2 if away else math.pi / 2


def crop_box(old: Rect, screen: Rect, size: tuple[int, int]) -> tuple[int, int, int, int]:
    """设备屏幕在整屏画面里的位置（像素，左上右下）。"""
    k = size[0] / screen[2]
    x, y = (old[0] - screen[0]) * k, (old[1] - screen[1]) * k
    return (max(0, round(x)), max(0, round(y)), min(size[0], round(x + old[2] * k)), min(size[1], round(y + old[3] * k)))


def before(old: Rect, screen: Rect, display: int):
    """转之前设备屏幕上的画面；没有工作室在录就是 None。"""
    import io

    from PIL import Image

    from cyber_worker.automation.io.mac.device_shell import Shot, premultiplied_bgra
    from cyber_worker.automation.io.mac_overlay import cgimage
    jpeg = picture_at(display, time.monotonic() - EARLIER)
    if jpeg is None:
        return None
    img = Image.open(io.BytesIO(jpeg))
    part = img.convert("RGB").crop(crop_box(old, screen, img.size))
    return Shot(cgimage(premultiplied_bgra(part)), np.asarray(part))


def stage(frame):
    """替身用的窗口：透明、不接鼠标，浮在普通窗口上面。"""
    from AppKit import (
        NSBackingStoreBuffered,
        NSColor,
        NSWindow,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorIgnoresCycle,
        NSWindowCollectionBehaviorStationary,
        NSWindowStyleMaskBorderless,
    )
    win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        frame, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
    win.setReleasedWhenClosed_(False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setHasShadow_(False)
    win.setIgnoresMouseEvents_(True)
    win.setLevel_(ABOVE)
    win.setAnimationBehavior_(2)  # 出现、消失都不要系统动画
    win.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary
                               | NSWindowCollectionBehaviorIgnoresCycle)
    win.contentView().setWantsLayer_(True)
    return win


def warm_stage(primary_h: float, screen: Rect):
    """先建好、照真用的大小一直摆着（什么都没画，看不见）：等转的时候再摆，要晚零点几秒才看得到，开头就错过了。"""
    import Quartz
    from AppKit import NSMakeRect
    win = stage(NSMakeRect(screen[0], primary_h - screen[1] - screen[3], screen[2], screen[3]))
    layer, spin = Quartz.CALayer.layer(), Quartz.CABasicAnimation.animationWithKeyPath_("transform.rotation.z")
    spin.setDuration_(0.01)
    spin.setTimingFunction_(Quartz.CAMediaTimingFunction.functionWithControlPoints____(*EASE))
    win.contentView().layer().addSublayer_(layer)
    layer.addAnimation_forKey_(spin, "warm")
    win.orderFrontRegardless()
    layer.removeFromSuperlayer()
    blank = np.zeros((2 * 540, 540, 3), np.uint8)  # 认视频要用的模块头一次加载也要零点几秒
    threading.Thread(target=find_video, args=(blank,), daemon=True, name="turn-warm").start()
    return win


class Turn:
    def __init__(self, shell, old: Rect, want: Rect, screen: Rect, picture) -> None:
        """shell = device_shell._Follower；old / want = 转之前、转之后投屏窗口的位置；
        picture = 设备屏幕里的画面（device_shell.Shot），正着的；可以没有。"""
        import Quartz
        from AppKit import NSMakeRect
        from PyObjCTools import AppHelper
        self.shell, self.want, self.done, self.placed, self.settled = shell, want, False, False, False
        self.old_rect, self.turned = old, False  # turned = 投屏窗口真的变了方向
        art, w, h = shell.art(want[2], want[3])
        self.born, self.began, self.ready, self.fading = time.monotonic(), 0.0, 0.0, 0.0
        angle = start_angle(shell.kind, want[2] > want[3])
        sx, sy, sw, sh = screen
        self.win = shell.stage or stage(NSMakeRect(0, 0, 1, 1))
        frame = NSMakeRect(sx, shell.primary_h - sy - sh, sw, sh)
        if self.win.frame() != frame:
            self.win.setFrame_display_(frame, False)
        self.device, self.old, upright, page, case = (Quartz.CALayer.layer() for _ in range(5))
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        self.device.setBounds_(((0, 0), (w, h)))
        self.device.setPosition_((want[0] + want[2] / 2 - sx, sh - (want[1] + want[3] / 2 - sy)))  # 图层的 y 朝上
        self.old.setBounds_(((0, 0), (want[2], want[3])))
        self.old.setPosition_((w / 2, h / 2))
        self.old.setMasksToBounds_(True)
        plan, ground = self._plan(picture)
        self.old.setBackgroundColor_(Quartz.CGColorCreateGenericRGB(*(c / 255 for c in ground), 1))
        upright.setPosition_((want[2] / 2, want[3] / 2))
        wide = picture is not None and picture.wide
        page.setBounds_(((0, 0), (max(want[2:]), min(want[2:])) if wide else (min(want[2:]), max(want[2:]))))
        page.setPosition_((0, 0))
        page.setContents_(picture.image if picture is not None else None)
        upright.addSublayer_(page)
        self.moves = [(self.device, "transform.rotation.z", angle, 0.0, 1.0),  # 外壳歪多少画面就正回来多少
                      (upright, "transform.rotation.z", -angle, 0.0, 1.0), (page, "transform.scale", *plan.page, 1.0)]
        if plan.fade:
            self.moves.append((page, "opacity", 1.0, 0.0, LEAVE))
        if plan.video is not None and picture is not None:
            upright.addSublayer_(self._video(picture, *plan.video))
        self.old.addSublayer_(upright)
        case.setFrame_(((0, 0), (w, h)))
        case.setContents_(art)
        self.device.addSublayer_(self.old)
        self.device.addSublayer_(case)
        self.win.contentView().layer().addSublayer_(self.device)
        middle = lambda r: (r[0] + r[2] / 2 - sx, sh - (r[1] + r[3] / 2 - sy))  # noqa: E731
        for path, a, b in (("position.x", middle(old)[0], middle(want)[0]), ("position.y", middle(old)[1], middle(want)[1]),
                           ("transform.scale", max(old[2:]) / max(want[2:]), 1.0)):
            if abs(a - b) > 0.005:  # 虚拟屏上横竖同心、一样大：只转
                self.moves.append((self.device, path, a, b, 1.0))
        for layer, path, a, *_rest in self.moves:  # 先摆成没转之前的样子
            layer.setValue_forKeyPath_(a, path)
        Quartz.CATransaction.commit()
        Quartz.CATransaction.flush()
        if not self.win.isVisible():
            self.win.orderFrontRegardless()
        shell.win.orderOut_(None)
        self.away = (want[0], sy + sh - PEEK)
        threading.Thread(target=shell.move_away, args=(self.away,), daemon=True, name="shell-away").start()
        AppHelper.callLater(STEP, self._step)

    def _plan(self, picture) -> tuple[Scene, tuple[int, int, int]]:
        """画面怎么变，和空出来的地方用什么底色。进全屏时记下视频在页面哪一块，退出时用。"""
        black, to_wide = (0, 0, 0), self.want[2] > self.want[3]
        old = (0.0, 0.0, self.want[3], self.want[2])
        box: Box | None = None
        ground = black
        if picture is not None and picture.wide != to_wide:
            if to_wide:
                box = self.shell.video = find_video(picture.rgb, self.shell.tapped)
                ground = ground_beside(picture.rgb, box) if box else black
            elif self.shell.video is not None:
                _x, _y, w, h = self.shell.video
                aspect = w * self.want[2] / (h * self.want[3])
                if fills(picture.rgb, aspect):
                    box = self.shell.video
                    ground = ground_beside(picture.rgb, fitted(aspect, old[2] / old[3]))
        return scene(picture is not None and picture.wide, old, self.want, box), ground if max(ground) <= DIM else black

    def _video(self, picture, start: Rect, end: Rect):
        """只有视频那一块的图层，盖在整页上面。"""
        import Quartz
        layer = Quartz.CALayer.layer()
        w, h = (max(self.want[2:]), min(self.want[2:])) if picture.wide else (min(self.want[2:]), max(self.want[2:]))
        layer.setContents_(picture.image)
        layer.setContentsRect_((((start[0] - start[2] / 2) / w + 0.5, (start[1] - start[3] / 2) / h + 0.5),
                                (start[2] / w, start[3] / h)))
        layer.setBounds_(((0, 0), (start[2], start[3])))
        self.moves += [(layer, "position.x", start[0], end[0], 1.0), (layer, "position.y", start[1], end[1], 1.0),
                       (layer, "transform.scale", 1.0, end[2] / start[2], 1.0)]
        return layer

    def _spin(self) -> None:
        import Quartz
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        for layer, path, a, b, share in self.moves:
            move = Quartz.CABasicAnimation.animationWithKeyPath_(path)
            move.setFromValue_(a)
            move.setToValue_(b)
            move.setDuration_(TURN * share)
            move.setTimingFunction_(Quartz.CAMediaTimingFunction.functionWithControlPoints____(*EASE))
            layer.setValue_forKeyPath_(b, path)
            layer.addAnimation_forKey_(move, path)
        Quartz.CATransaction.commit()
        Quartz.CATransaction.flush()

    def _step(self) -> None:
        from PyObjCTools import AppHelper
        if self.done:
            return
        try:
            if self._next(time.monotonic()):
                AppHelper.callLater(STEP, self._step)
                return
        except Exception as e:  # noqa: BLE001 —— 半路出错也要收尾，不能让真窗口一直藏着
            import sys
            print(f"device_turn: {e!r}", file=sys.stderr)
        self.shell.turned()

    def _next(self, now: float) -> bool:
        """做下一步；返回还没完。"""
        import Quartz

        from cyber_worker.automation.io.mac import device_shell as ds
        real = ds.bounds_of(self.shell.number)
        if not self.began:
            if real is not None and real[1] < self.away[1] - 2 and now - self.born < CLEAR:
                return True
            self.began = now
            self._spin()
            return True
        spun = now - self.began - TURN
        turned = real is not None and (real[2] > real[3]) == (self.want[2] > self.want[3])
        if turned and not self.placed:  # 投屏刚改好自己的大小：在外面先按新大小画
            self.placed = self.turned = True
            self.shell.place((*self.away, *self.want[2:]))
        if spun < 0 or (real is not None and not turned and spun < GIVE_UP and not self.fading):
            return True
        if self.fading:
            return now - self.fading < FADE
        if real is None or not turned:  # 窗口没了、又转回去了
            return False
        if not self.ready:
            self.shell.place(self.want)
            self.ready = now
            return True
        if not ds.near(real, self.want) and not self.settled and now - self.ready > STEP * 3:  # 没摆成：再摆一次
            self.settled = True
            self.shell.place(self.want)
        seen = ds.window_of(self.shell.pid)  # 只列屏上看得见的：还没摆回来就淡掉旧画面，会空一下
        if seen is None or not ds.near(seen[0], self.want):
            self.ready = now  # 看得见了再等 HOLD
            if spun < GIVE_UP:
                return True
        if now - self.ready < HOLD and spun < GIVE_UP:
            return True
        self.shell.show()  # 平常的外壳在替身底下画好
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setAnimationDuration_(FADE)
        self.old.setOpacity_(0.0)
        Quartz.CATransaction.commit()
        self.fading = now
        return True

    def remove(self) -> None:
        self.done = True
        self.device.removeFromSuperlayer()
