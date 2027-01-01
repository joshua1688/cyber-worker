"""程序和窗口：打开、开网址、搬到虚拟屏、改大小、借给别的帮手、收尾关掉"""

from __future__ import annotations

import os
import subprocess
import threading
import time
import urllib.parse
from contextlib import contextmanager, suppress

import numpy as np
from AppKit import NSApplicationActivateIgnoringOtherApps, NSScreen
from Foundation import NSPoint, NSSize

from cyber_worker.automation import permissions
from cyber_worker.automation.agent.base import ProgramInUse
from cyber_worker.automation.io.android import adb, mirror, netproxy
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.io.mac import ax, programs
from cyber_worker.automation.io.mac.app_borrowed import (
    big_enough,
    home_on_screen,
    home_turned,
    real_screens,
    same_window,
    windows_of,
    windows_ready,
)
from cyber_worker.automation.io.mac.ax import (
    SHEETS,
    walk,
)
from cyber_worker.automation.io.mac.programs import (
    QUIT_WAIT,
    bundle_of,
    hidden,
    launch,
    ledger,
    ledger_save,
)
from cyber_worker.automation.io.mac.scrolling import (
    moved,
    scroller_of,
)
from cyber_worker.automation.io.mac.system import (
    grab,
)
from cyber_worker.automation.io.mac.web import (
    OWN_BROWSER,
    OWN_BROWSER_NAME,
    SAFARI,
    browser,
    content_start,
    open_url_in,
    tell_browser,
    web_page,
)
from cyber_worker.automation.live import NOT_FOUND, LiveError, Rect
from cyber_worker.automation.recorder import is_studio_title
from cyber_worker.engine.shown import to_model

OPEN_WAIT = 15.0
STRETCH_TOP = 34.0  # 读长内容时窗口临时拉高：顶上让开菜单栏
STRETCH_EDGE = 24.0  # 底下留一点边


COPY_WAIT = 2.5  # 另开一份：这么久还没有它的进程，就是只许开一份
ONE_COPY = "同时只能开一份，用户那份正开着。要用就借用户的窗口，没说过就先问"
RELAUNCH_AFTER = 4.0  # 后台打开这么久还没窗口：关掉重开一次（正常 0.3 秒就有窗口）


# 程序由用户这句话决定，电脑上有的都能开（_bundle_of 按显示名找）。这里只放平时的叫法
APP_NAMES = {"记事本": "TextEdit", "字典": "Dictionary", "词典": "Dictionary", "电报": "Telegram", "tg": "Telegram",
             "谷歌浏览器": "Google Chrome", "chrome": "Google Chrome", "浏览器": "Google Chrome"}


GOTO_WAIT = 6.0  # 打开网址后最多等这么久看网页开始变


NOT_OPENED = "网页还没出来（等了 10 秒），画面上的不是这个网址的网页。用 wait_for 等网页加载再看；还是没变就在地址栏输网址打开"
LOAD_WAIT = 10.0  # 打开网址后最多等这么久网页加载完（加载完才找得到正文）


CONTENT_FOLD = 1 / 3  # 正文开头在画面上方这一段以内：打开时就看得到，不滚


CONTENT_MARGIN = 16.0  # 滚到正文时，正文开头离画面顶上留这么多


URL_SAFE = ":/?&=%#+@,;~-._!$'()*"  # 网址里本来就能有的符号，不转码


MOVE_TRIES = 3  # 搬窗口试几次


ACTIVE_TRIES = 8  # 到前台后最多试几次（每次 0.1 秒）


LATE_WAIT = 4.0  # 秒：搬窗口的请求发了几遍还没到，最多再等这么久
MOVE_SLOP = 4.0  # 位置差多少点以内算到了


LEDGER_LOCK = threading.Lock()  # 几个帮手的程序同时开、同时关：账本一次只改一处


class WindowsMixin:
    """MacApp 的一部分（mixin）：程序和窗口：打开、开网址、搬到虚拟屏、改大小、借给别的帮手、收尾关掉"""

    def open_copy(self, target: str) -> None:
        """用户正开着的程序，另开一份自己用（终端、计算器）：两份是两个进程，窗口互不相干，收尾只关自己这份。"""
        self.open(target, copy=True)

    def open(self, target: str, copy: bool = False) -> None:
        if "://" in target or target.startswith("www."):
            self._goto(target if "://" in target else f"https://{target}")
            return
        if not ax.AX.AXIsProcessTrusted():
            raise LiveError("没有键鼠控制权限", permissions.how_to_open(permissions.CONTROL) + "。")
        raw = target.strip().removesuffix(".app")
        own, own_app = browser()
        bundle = own if own_app is not None and raw == OWN_BROWSER_NAME else bundle_of(APP_NAMES.get(raw.casefold(), raw))
        if not bundle:
            raise LiveError(f"{NOT_FOUND}「{target}」这个程序。"
                            + (programs.close_to(target) or to_model("换它的英文名或别的叫法再试一次，还没有再告诉用户")))
        for mine in list(self._opened):  # 这次任务自己开过的，切回去就行
            if mine["bundle"] != bundle:
                continue
            if programs.ended(mine["app"]):  # 中途被关掉了（你关了窗口，或者它自己退了）：当没开过，重新打开
                self._opened.remove(mine)
                self._launched.discard(bundle)
                continue
            self._use(mine)
            return
        mine_already = bundle in self._launched  # 这次自己开的，只是窗口还没出来：接着等，不当成用户的
        # 助手自己的浏览器从来不是用户在用的：每个帮手另开一份，只认这一份（别的帮手的、上一件留下的都不碰）
        separate = copy or bundle == OWN_BROWSER
        if copy and bundle != OWN_BROWSER and programs.opens_web(bundle):
            raise LiveError(f"{target}{ONE_COPY}")
        if not mine_already and not separate and programs.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle):
            # 这句也会显示在步骤上：只写人话，怎么借（borrow）写在 open 工具的说明里
            raise ProgramInUse(f"{target}已经开着了，是用户自己在用的，不另开也不碰它。用户要把它搬进直播窗、借来用，"
                            "就借用户开着的这个窗口；没这么说过就先问用户")
        others = set()
        if separate:
            running = programs.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
            others = {int(a.processIdentifier()) for a in running}

        def running() -> list:
            return [a for a in programs.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
                    if int(a.processIdentifier()) not in others]

        self._launched.add(bundle)
        launch(bundle, new=separate)
        started = time.monotonic()
        deadline = started + OPEN_WAIT
        relaunched = False
        while time.monotonic() < deadline:
            apps = running()
            if copy and not apps and time.monotonic() - started > COPY_WAIT:  # 起来就退了：交给已经开着的那一份去了
                self._launched.discard(bundle)
                raise LiveError(f"{target}{ONE_COPY}")
            _open_diag(target, bundle, started, relaunched, apps)  # TEMP 诊断：重启后第一次打开没窗口
            if not relaunched and time.monotonic() - started > RELAUNCH_AFTER:
                # 后台启动偶尔起来一个没窗口的（系统日志：没有可恢复的窗口），之后再说「打开」、reopen 都不理；
                # 是这次自己开的，关掉在后台再开一次就有了（实测 0.05 秒出窗口，不抢焦点）
                relaunched = True
                if apps and self._has_window(int(apps[0].processIdentifier()), bundle):  # 窗口有了、还没读到：再开就多一份
                    deadline = max(deadline, time.monotonic() + RELAUNCH_AFTER)
                    continue
                if apps and not self._has_window(int(apps[0].processIdentifier()), bundle):
                    for a in apps:
                        a.terminate()
                    gone = time.monotonic() + QUIT_WAIT
                    while running() and time.monotonic() < gone:
                        time.sleep(0.1)
                    for a in running():  # 退得慢：强制退，
                        a.forceTerminate()  # 不然「打开」会交给正在退的那个，被吞掉（实测）
                    time.sleep(0.3)
                launch(bundle, new=separate)
                deadline = max(deadline, time.monotonic() + RELAUNCH_AFTER * 2)  # 重开的这一次也给够时间
                continue
            if apps:
                self._note_started(bundle, apps)
                self._pid, self._text_doc = int(apps[0].processIdentifier()), bundle == "com.apple.TextEdit"
                if self._text_doc and not self._document():  # 第一次打开可能只弹「打开文件」，要一个空白文档
                    subprocess.run(["osascript", "-e", 'tell application id "com.apple.TextEdit" to make new document'],
                                   capture_output=True, timeout=5)
                self._win = self._document()
                if self._win is not None:
                    self._use({"bundle": bundle, "app": apps[0], "pid": self._pid, "win": self._win,
                               "text_doc": self._text_doc, "home": None, "size": None})
                    self._opened.append(self._now)
                    self._started.pop(bundle, None)
                    return
            time.sleep(0.1)
        _open_diag(target, bundle, started, relaunched, running(), gave_up=True)  # TEMP
        raise LiveError(f"{target}打开了，但窗口一直没出来。再用 open 打开一次试试")

    def reopen(self, target: str) -> None:
        """关掉这次（或上一件事在保留的虚拟屏上）自己开的这个程序，再重新打开：游戏停在结束画面、没有重开按钮时用。
        用户自己开着的、借来的不关。没开过就直接打开。"""
        raw = target.strip().removesuffix(".app")
        bundle = bundle_of(APP_NAMES.get(raw.casefold(), raw))
        mine = next((m for m in self._opened if bundle and m["bundle"] == bundle), None)
        if mine is not None and mine.get("borrowed"):
            raise LiveError(f"{target}是借来的用户窗口，不能关掉重开")
        if mine is not None:
            self._opened.remove(mine)
            self._launched.discard(bundle)
            app = mine["app"]
            app.terminate()
            gone = time.monotonic() + QUIT_WAIT
            while not programs.ended(app) and time.monotonic() < gone:
                time.sleep(0.1)
            if not programs.ended(app):
                app.forceTerminate()  # 退得慢：强制退，不然「打开」会交给正在退的那个，被吞掉
                time.sleep(0.3)
        self.open(target)

    def borrow(self, target: str, window: str = "") -> None:
        """借用用户已经开着的窗口（用户说了才借）：这个窗口搬到虚拟屏上用，程序不关，做完放回原来的位置和大小。
        window = 窗口标题里的几个字；程序只有一个窗口时可以不写。"""
        if not ax.AX.AXIsProcessTrusted():
            raise LiveError("没有键鼠控制权限", permissions.how_to_open(permissions.CONTROL) + "。")
        raw = target.strip().removesuffix(".app")
        bundle = bundle_of(APP_NAMES.get(raw.casefold(), raw))
        named = [] if bundle else programs.running_named(raw)
        serial, own_mirror = "", 0
        if not bundle and programs.is_mobile(raw):  # 手机 / 平板：先认是哪台（接着好几台时）
            serial, label = self._which_device(f"{raw} {window}")
            named = [a for a in named if mirror.serial_for_window(int(a.processIdentifier())) in (serial, "")]
            target, window = label, ""
        if serial and named:  # 投屏窗口在别的桌面上（用户正全屏看着别的）搬不动：不碰它，另开一个自己用的
            named = [a for a in named if windows_of([a])] or (
                named if programs.on_screen([int(a.processIdentifier()) for a in named]) else [])
        if not named and serial:  # 这台还没投到电脑上：自己开投屏
            try:
                rect, on_spawn = self.mirror_plan(serial)
                own_mirror = mirror.start(serial, rect=rect, on_spawn=on_spawn).pid
            except mirror.MirrorError as e:
                raise LiveError(str(e), "照实告诉用户") from e
            for _ in range(20):
                named = [a for a in programs.running_named(raw) if int(a.processIdentifier()) == own_mirror]
                if named and windows_of(named):
                    break
                time.sleep(0.25)
        if named:  # 装在别的程序里的帮手（微信的「小程序」）；没有程序包的进程（投屏软件）按进程号认
            bundle = str(named[0].bundleIdentifier() or "") or f"pid:{named[0].processIdentifier()}"
        if not bundle:
            raise LiveError(f"{NOT_FOUND}「{target}」这个程序。"
                            + (programs.close_to(target) or to_model("换它的英文名或别的叫法再试一次，还没有再告诉用户")))
        apps = named if bundle.startswith("pid:") else [
            a for a in programs.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle) if not programs.ended(a)]
        if not apps:
            raise LiveError(f"{target}没有开着，没有窗口可以借。要用它就让用户先打开，或者用 open 自己开一个")
        found = windows_ready(apps)
        found = [f for f in found if big_enough(f[1])] or found  # 贴在旁边的工具条（平板右边那条）不算一个窗口
        host = programs.host_bundle(apps[0]) if not found else ""
        if host:  # 帮手程序自己没窗口：它的窗口挂在外面那个程序名下（小程序的窗口在微信名下）
            apps = [a for a in programs.NSRunningApplication.runningApplicationsWithBundleIdentifier_(host)
                    if not programs.ended(a)]
            # 外面那个程序自己的主窗口（标题就是它的名字，如「微信」）不是帮手的
            found = [f for f in windows_of(apps) if f[2] != str(f[0].localizedName() or "")]
            if apps:
                target = f"{target}（窗口在「{apps[0].localizedName()}」里）"
        studio = [f for f in found if is_studio_title(f[2])]  # 开着工作室页面的浏览器窗口：搬走了用户就看不到直播窗
        found = [f for f in found if f not in studio]
        want = window.strip().casefold()
        if studio and (not found or (want and not any(want in f[2].casefold() for f in found)
                                     and any(want in f[2].casefold() for f in studio))):
            raise LiveError(f"「{studio[0][2]}」是工作室自己的页面，搬走了用户就看不到直播窗了，不能借。"
                            "要借这个程序的别的窗口，让用户先打开它")
        if not found:
            away = [t for t in programs.windows_elsewhere([int(a.processIdentifier()) for a in apps])
                    if not is_studio_title(t)]
            if away:
                raise LiveError(f"{target}的窗口（{'、'.join(f'「{t}」' for t in away[:3])}）在别的桌面上或者全屏着，"
                                "看不到也搬不动。告诉用户切到那个桌面（全屏的先退出全屏）后再说一次")
            if programs.on_screen([int(a.processIdentifier()) for a in apps]):
                raise LiveError(f"{target}的窗口就在屏幕上，系统一时没给出来" + to_model("原样再借一次，还不行再告诉用户"),
                                "过一会儿再试一次")
            raise LiveError(f"{target}开着，但一个窗口都没有。让用户先打开要用的那个窗口")
        hits = [f for f in found if want and want in f[2].casefold()] if want else found
        if len(hits) > 1 and len({t for _, _, t in hits}) == 1:
            # 标题一模一样（同一个网页开了两个窗口、缩到程序坞里的旧窗口）：写什么标题、问用户都分不开。
            # 用最前面的那个（AXWindows 从前往后排），没缩起来的优先
            hits = [min(hits, key=lambda f: bool(ax.attr(f[1], "AXMinimized")))]
        if len(hits) != 1:
            titles = "、".join(f"「{t or '没有标题'}」" for _, _, t in found)
            if want and not hits:
                raise LiveError(f"{target}的窗口里没有标题带「{window}」的，开着的有：{titles}。"
                                "换标题里的字，或者 ask_user 问是哪一个")
            raise LiveError(f"{target}开着 {len(found)} 个窗口：{titles}。用 window 写要借的那个标题里的字；"
                            "看不出是哪一个就 ask_user")
        app, win, title = hits[0]
        if ax.attr(win, "AXMinimized"):  # 缩到程序坞里的：先放出来才搬得动
            ax.AX.AXUIElementSetAttributeValue(win, "AXMinimized", False)
            time.sleep(0.3)
        for mine in list(self._opened):  # 同一个窗口借过了：接着用
            if mine.get("win") == win:
                self._use(mine)
                return
        self._pid, self._text_doc, self._win = int(app.processIdentifier()), False, win
        others = [w for _, w, _ in windows_of(apps) if not same_window(w, win)]  # 用户自己开着的别的窗口：不跟着搬
        self._use({"bundle": bundle, "app": app, "pid": self._pid, "win": win, "text_doc": False,
                   "home": None, "size": None, "borrowed": True, "apps": apps, "others": others, "title": title,
                   "serial": serial, "own_mirror": own_mirror})
        self._opened.append(self._now)
        if serial:  # 用着这台设备时它的网络请求也进抓包（还回去时改回来）
            netproxy.turn_on(serial, target)

    @staticmethod
    def _which_device(words: str) -> tuple[str, str]:
        """要借的是哪台手机 / 平板：(编号, 叫法)。接着好几台、话里分不出、也没选过时让模型先问用户。"""
        try:
            return adb.one_device(words)
        except adb.SeveralDevices as e:
            raise LiveError(str(e), adb.ASK_WHICH) from e
        except adb.AdbError as e:
            raise LiveError(str(e), "照实告诉用户") from e

    def _focus_borrowed(self) -> None:
        """同一个程序的几个窗口共用一个键盘焦点：按键发给程序，进的是它的当前窗口。借来的窗口设成当前窗口
        （只在这个程序里切，不把程序换到前台）；实测不设的话空格进了用户的另一个窗口。"""
        if self._now.get("popover"):  # 弹出的卡片本来就有焦点，再设一次它就收起来了
            return
        if self._win is not None and ax.attr(self._win, "AXMain") is not True:
            ax.AX.AXUIElementSetAttributeValue(self._win, "AXMain", True)

    def _note_started(self, bundle: str, apps) -> None:
        """记下这次启动起来的进程（也写进账本：工作室中途退出，下次启动照样关掉）。"""
        pids = self._started.setdefault(bundle, set())
        new = {int(a.processIdentifier()) for a in apps} - pids
        if new:
            pids |= new
            with LEDGER_LOCK:
                ledger_save([*ledger(), *({"bundle": bundle, "pid": pid} for pid in sorted(new))])

    def using_borrowed(self) -> bool:
        """正在用的是借来的用户窗口。"""
        return bool(self._now.get("borrowed"))

    def borrowed(self) -> list[str]:
        """借来的窗口还在虚拟屏上的：程序名。"""
        return list(dict.fromkeys(programs.shown_name(m["app"]) or m["bundle"] for m in self._opened if m.get("borrowed")))

    def return_borrowed(self) -> list[str]:
        """借来的窗口放回用户的屏幕（原来的位置和大小），程序不关。返回放回去的程序名；
        助手自己开的投屏是关掉的，名字后面带 mirror.CLOSED。"""
        names = []
        for mine in [m for m in self._opened if m.get("borrowed")]:
            name = programs.shown_name(mine["app"]) or mine["bundle"]
            names.append(f"{name}{mirror.CLOSED}" if mine.get("own_mirror") else name)
            self._let_go(mine)
            self._opened.remove(mine)
            if mine is self._now:
                self._now, self._pid, self._win, self._screen_at = {}, 0, None, None
        return names

    def tidy_pages(self) -> None:
        """一件事做完、虚拟屏留着：助手自己的浏览器只留正在看的那一页，这件事开过的别的标签页都关掉。
        不关的话标签页越积越多，后台网页里的视频还在放，下一件事开新网页时浏览器慢得新页面半天出不来。"""
        bundle, own = browser()
        if own is None:
            return
        for mine in self._opened:
            if mine["bundle"] == bundle and not mine.get("borrowed"):
                open_url_in(int(mine["pid"]), "cwbrowser://tidy")

    def drop_strays(self, keep_borrowed: bool = False) -> None:
        """这次启动了却一直没接上窗口的程序：一件事做完就关掉（虚拟屏留着也一样，它们没用了）。
        借来的窗口默认也在这时还回去；keep_borrowed = 虚拟屏留着，借来的窗口跟着留在直播窗里，等用户说还或者收起直播窗。"""
        if not keep_borrowed:
            self.return_borrowed()
        strays = {b: pids for b, pids in self._started.items() if b not in {m["bundle"] for m in self._opened}}
        for bundle, pids in strays.items():
            programs.quit([a for a in programs.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
                   if int(a.processIdentifier()) in pids])
            self._started.pop(bundle, None)
            self._launched.discard(bundle)
        gone = {pid for pids in strays.values() for pid in pids}
        if gone:
            with LEDGER_LOCK:
                ledger_save([x for x in ledger() if x.get("pid") not in gone])

    def _goto(self, url: str) -> None:
        """打开网址：让系统把网址交给这次任务自己开的浏览器（和在别的程序里点一个链接一样），它在当前窗口开一个新标签页。
        不往地址栏里写字再按回车：浏览器在后台时，地址栏写进去的字它不认，回车也不跳转（实测一直停在原来的网页）。"""
        bundle, own = browser()
        mine = next((m for m in self._opened if m["bundle"] == bundle), None)
        if mine is None:
            self.open(OWN_BROWSER_NAME if own is not None else "Safari")
        elif mine is not self._now:
            self._use(mine)
        before, old_page = self._looks(), self._page()
        url = urllib.parse.quote(url, safe=URL_SAFE)  # 搜索词里的中文、空格要转码，不然系统不当它是网址
        # 自己的浏览器可能同时开着好几个（几个帮手各一个，或上一件留着的）：按进程号交给这件事用的那一个。
        # 「open -a 程序 网址」只能说交给这个程序，系统随便挑一个，网址会跑进别的帮手的浏览器
        if not (own is not None and self._pid and open_url_in(self._pid, url)):
            done = subprocess.run(["open", "-g", *(["-a", str(own)] if own is not None else ["-b", bundle]), url],
                                  capture_output=True, text=True)
            if done.returncode != 0:
                raise LiveError(f"这个网址打不开：{(done.stderr or '').strip()[:80] or url}")
        deadline = time.monotonic() + GOTO_WAIT
        while time.monotonic() < deadline and not self._changed(before):  # 新标签页出来、网页开始加载
            pass
        self._input, self._unsure = None, None
        if not self._to_content(old_page, jump=not urllib.parse.urlsplit(url).fragment):  # 指了位置（#…）的浏览器自己跳
            raise LiveError(NOT_OPENED)

    def _page(self):
        return web_page(self._win) if self._win is not None else None

    def page_frame(self) -> Rect | None:
        """正在显示的网页在屏幕上占的那块（点）：标签栏、地址栏这些浏览器自己的东西在外面。不是网页就 None。"""
        page = self._page()
        if page is None:
            return None
        box = ax.frame_of(scroller_of(page) or page) or ax.frame_of(page)
        win = ax.frame_of(self._win)
        if box is None or box[2] <= 0 or box[3] <= 0:
            return None
        return ax.intersect(box, win) if win is not None else box

    def _to_content(self, old_page, jump: bool = True) -> bool:
        """打开网页后跳到正文（像读屏软件的「跳到正文」）：等网页加载完，正文开头不在画面上方就滚到顶上。
        网页顶上常是大块公告、广告，不跳的话模型和你看到的都是它们。"""
        deadline = time.monotonic() + LOAD_WAIT
        page = None
        while time.monotonic() < deadline:
            page = self._page()
            if page is not None and page != old_page and ax.attr(page, "AXLoaded"):
                break
            page = None
            if self._heard_anything():  # 等下一个变化（加载完了也是一个），不再隔 0.2 秒问一次
                self._feed.wait(self._feed.seq, 0.2, self._region)
            else:
                time.sleep(0.2)
        if page is None:  # 没等到新网页：可能只是慢，也可能网址没送到。画面上还是原来那一页，不能说打开了
            return self._page() not in (None, old_page)
        self._jumped = str(ax.attr(page, "AXURL") or "")
        if jump:
            self._jump(page)
        return True

    def page_url(self) -> str:
        """现在打开的网页的地址；不是网页、读不到是空。"""
        try:
            page = self._page() if self._win is not None and self._web() else None
            return str(ax.attr(page, "AXURL") or "") if page is not None else ""
        except Exception:  # noqa: BLE001 —— 只是给提示用，读不到就不给
            return ""

    def _new_page(self) -> None:
        """进了新网页（不管是打开网址、点链接、按回车还是提交表单进来的）：加载完就跳到正文，每个网页一次。"""
        if self._win is None or not self._web():
            return
        page = self._page()
        if page is None or not ax.attr(page, "AXLoaded"):
            return
        url = str(ax.attr(page, "AXURL") or "")
        if url == self._jumped:
            return
        self._jumped = url
        self._input = None  # 换了网页：上一页点过的输入框已经没了，再往里写会失败
        if not urllib.parse.urlsplit(url).fragment:  # 网址里指了位置（#…）的，浏览器自己会跳过去
            self._jump(page)

    def _jump(self, page) -> None:
        """正文开头不在画面上方就把它滚到顶上。"""
        start, scroller = content_start(page), scroller_of(page)
        place = ax.frame_of(start) if start is not None else None
        view = ax.frame_of(scroller) if scroller is not None else None
        whole = ax.frame_of(page)
        if place is None or view is None or whole is None or place[1] - view[1] <= view[3] * CONTENT_FOLD:
            return
        bar = ax.attr(scroller, "AXVerticalScrollBar")
        room = whole[3] - view[3]
        if bar is not None and room > 0:  # 滚动条能精确放：正文开头放到画面顶上
            offset = place[1] - whole[1] - CONTENT_MARGIN
            if ax.AX.AXUIElementSetAttributeValue(bar, "AXValue", max(0.0, min(1.0, offset / room))) == 0:
                moved(start, place)
                return
        if ax.AX.AXUIElementPerformAction(start, "AXScrollToVisible") == 0:
            moved(start, place)

    def _use(self, mine: dict) -> None:
        self._screen_at = mine.get("at")
        self._now, self._pid, self._win, self._text_doc = mine, mine["pid"], mine["win"], mine["text_doc"]
        self._input, self._seen = None, {}
        self._unsure, self._wanted, self._hits = None, "", []
        self._secret = ""
        self._only(mine)

    def _only(self, mine: dict) -> None:
        """虚拟屏上只露出正在用的程序：这次（或留着的屏上上一件事）开过的别的程序先藏起来，不关，切回去再露出来。
        不藏的话新开的窗口叠在旧窗口上（计算器盖在贪吃蛇上）。藏、露都不会把程序换到前台。"""
        for other in self._opened:  # 借来的不藏：藏程序会连用户自己的别的窗口一起藏掉
            if other is not mine and not other.get("borrowed") and not programs.ended(other["app"]):
                hidden(other["app"], True)
        hidden(mine["app"], False)  # 不先问藏没藏：isHidden 在工作室进程里不更新（没有主线程的消息循环）
        if mine.get("borrowed"):
            self._focus_borrowed()

    def pid(self) -> int | None:
        return self._pid or None

    def shown_pids(self) -> set[int]:
        """录像里看得到的程序：正在用的那个 + 借来的窗口（别的开过的藏着）。收声音按这个名单。"""
        mine = [m for m in self._opened if m.get("borrowed")] + ([self._now] if self._now else [])
        return {int(m["pid"]) for m in mine if m.get("pid") and not programs.ended(m["app"])}

    def held_pids(self) -> set[int]:
        """手上所有的程序，藏着的也算：藏起来的也会出声。"""
        return {int(m["pid"]) for m in [*self._opened, *([self._now] if self._now else [])]
                if m.get("pid") and not programs.ended(m["app"])}

    def _has_window(self, pid: int, bundle: str) -> bool:
        return bool(ax.attr(ax.AX.AXUIElementCreateApplication(pid), "AXWindows")) if bundle != "com.apple.TextEdit" else True

    def _document(self):
        windows = ax.attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXWindows") or []
        if self._text_doc:
            return next((w for w in windows if walk(w, lambda e: ax.attr(e, "AXRole") == "AXTextArea")), None)
        return windows[0] if windows else None

    def _real_rect(self) -> Rect | None:
        """窗口实际在哪：问系统，不问程序。有的程序（用 iOS 技术做的）答应搬了、也说搬了，其实没动。"""
        try:
            b = self._cg_window()["kCGWindowBounds"]
        except LiveError:
            return None
        return (float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"]))

    def _arrived(self, x: float) -> bool:
        real = self._real_rect()
        return real is not None and abs(real[0] - x) <= MOVE_SLOP

    def move_to(self, x: float, y: float) -> Rect:
        """搬到虚拟屏。系统确认到了才算；搬不过去就不操作它，不能在你的屏幕上动手。"""
        home = self._real_rect()
        if home and self._now.get("home") is None:
            self._now["home"] = (home[0], home[1])
        value = ax.AX.AXValueCreate(ax.AX.kAXValueCGPointType, NSPoint(x, y))
        for _ in range(MOVE_TRIES):
            ax.AX.AXUIElementSetAttributeValue(self._win, "AXPosition", value)
            time.sleep(0.3)
            if self._arrived(x):
                time.sleep(0.5)  # 有的程序过一会儿又弹回去：再看一眼
                if self._arrived(x):
                    self._screen_at = self._now["at"] = (x, y)
                    return self._real_rect()
        if self._move_while_active(x, y, value) or self._arrives_late(x):
            self._screen_at = self._now["at"] = (x, y)
            return self._real_rect()
        if programs.screen_locked():  # 不是程序的问题，模型换什么办法都没用
            raise LiveError("屏幕锁着，窗口搬不动。解锁以后再试一次")
        raise LiveError("这个程序的窗口搬不到虚拟屏上，为了不动你的屏幕，这次不操作它")

    def frame(self) -> Rect | None:
        return self._real_rect()

    def lend(self, back_url: str = "") -> str:
        """接管（take over）：把正在用的窗口挪到用户的主屏幕中间、放到最前面，用户用自己的鼠标键盘操作。
        自己的浏览器还会换成「你在操作 · 交还给助手」，点了就访问 back_url。返回程序名。"""
        if not self._now or self._win is None:
            raise LiveError("现在没有正在用的窗口，没什么可以交给你操作的")
        rect = self._real_rect()
        self._lent = (rect[0], rect[1]) if rect else self._screen_at
        main = NSScreen.screens()[0].frame()  # 主屏幕（有菜单栏的那块）；全局坐标的原点在它左上角
        w, h = (rect[2], rect[3]) if rect else (1280.0, 820.0)
        x, y = max(0.0, (main.size.width - w) / 2), max(40.0, (main.size.height - h) / 2)
        app = self._now["app"]
        hidden(app, False)
        ax.AX.AXUIElementSetAttributeValue(self._win, "AXPosition", ax.AX.AXValueCreate(ax.AX.kAXValueCGPointType, NSPoint(x, y)))
        ax.AX.AXUIElementPerformAction(self._win, "AXRaise")
        app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        if self._now.get("bundle") == OWN_BROWSER and back_url:
            tell_browser(f"cwbrowser://lent?back={urllib.parse.quote(back_url, safe='')}")
        return str(app.localizedName() or "")

    def take_back(self) -> None:
        """交还：窗口挪回虚拟屏原来的位置（搬到了才算），助手接着做；自己的浏览器换回「助手」标。"""
        if self._lent is None:
            return
        x, y = self._lent
        self._lent = None
        if self._now.get("bundle") == OWN_BROWSER:
            tell_browser("cwbrowser://returned")
        self.move_to(x, y)
        self._input, self._unsure, self._seen = None, None, {}  # 你动过了：控件、输入框都重新看

    def resize(self, w: float, h: float) -> Rect:
        """在虚拟屏上把太大的窗口缩到放得下。原来的大小记下，收尾时放回去（下次你打开它还是原来的样子）。"""
        now = self._real_rect()
        if now and self._now.get("size") is None:
            self._now["size"] = (now[2], now[3])
        ax.AX.AXUIElementSetAttributeValue(self._win, "AXSize", ax.AX.AXValueCreate(ax.AX.kAXValueCGSizeType, NSSize(w, h)))
        time.sleep(0.3)
        got = self._real_rect()
        if got is None or (now and abs(got[2] - now[2]) < 1 and abs(got[3] - now[3]) < 1):
            raise LiveError("这个窗口不让改大小")
        return got

    @contextmanager
    def stretched(self):
        """临时拉到虚拟屏那么高，用完放回原来的位置和大小。不让改大小、投屏设备、不在虚拟屏上的照原样。"""
        screen, was = getattr(self, "dress_screen", None), self._real_rect()
        tall = screen[3] - STRETCH_TOP - STRETCH_EDGE if screen else 0.0
        if self.touch() or was is None or tall <= was[3] * 1.1 or not self._arrived(was[0]):
            yield
            return
        try:
            self.move_to(was[0], screen[1] + STRETCH_TOP)
            self.resize(was[2], tall)
        except LiveError:
            pass
        try:
            yield
        finally:
            with suppress(LiveError):
                self.resize(was[2], was[3])
            with suppress(LiveError):
                self.move_to(was[0], was[1])

    def _arrives_late(self, x: float) -> bool:
        """刚打开、正忙着加载的程序过几秒才理会搬窗口的请求：放弃之前再等一会儿。"""
        until = time.monotonic() + LATE_WAIT
        while time.monotonic() < until:
            time.sleep(0.3)
            if self._arrived(x):
                return True
        return False

    def _move_while_active(self, x: float, y: float, value) -> bool:
        """有的程序（用 iOS 技术做的，比如时钟、地图）在后台不听搬窗口：让它到前台一下，搬完立刻把焦点还给用户。"""
        app = self._now.get("app")
        if app is None:
            return False

        def move() -> None:
            for _ in range(ACTIVE_TRIES):
                time.sleep(0.1)
                ax.AX.AXUIElementSetAttributeValue(self._win, "AXPosition", value)
                if self._arrived(x):
                    return

        self._while_front(move)  # 不管搬没搬成，都把焦点还回去
        time.sleep(0.5)  # 还焦点后再确认一次：有的程序会弹回去
        return self._arrived(x)

    def _gone(self) -> bool:
        """当前程序已经退出了（你关掉了它，或者它自己退了）：忘掉它，当成现在没有在用的程序。
        不忘的话，留着的虚拟屏会把它带进下一件事，一读画面就去搬一个已经没有的窗口，每件事一开始就失败。"""
        app = self._now.get("app")
        if app is None or not programs.ended(app):
            return False
        self._opened = [m for m in self._opened if m is not self._now]
        self._launched.discard(self._now.get("bundle"))
        self._now, self._pid, self._win, self._screen_at = {}, 0, None, None
        return True

    def _keep_on_screen(self) -> None:
        """操作过程中窗口跑回你的屏幕（比如程序自己调整位置）：搬回来；搬不回来就停。"""
        if self._now.get("borrowed"):  # 借来的程序换了窗口、冒出新窗口：跟上
            self._follow_borrowed()
        elif self._now:  # 自己开的程序关掉旧窗口、换了一个（微信扫码登录后）：接着用新的
            self._follow_replaced()
        if self._screen_at and not self._arrived(self._screen_at[0]):
            self.move_to(*self._screen_at)
        if self._now.get("borrowed"):  # 用户点了自己的另一个窗口，键盘焦点会跟过去：每次看画面前拿回来
            self._focus_borrowed()

    def _windows(self) -> list:
        """这个程序的所有窗口，当前的放最前：点开的东西常常是单独的小窗口。
        借来的窗口只看它自己：同一个程序里的其他窗口是用户的，不读也不点。"""
        if self._now.get("borrowed"):
            return [self._win]
        others = ax.attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXWindows") or []
        return [self._win, *(w for w in others if w != self._win)]

    def _visible(self) -> list:
        return [item[0] for item in self._read()]

    def app_name(self) -> str:
        return str(self._cg_window()["kCGWindowOwnerName"])

    def _bounds(self) -> Rect:
        """窗口在哪、多大。程序一时不回应（网页刷新时常见）读不到，就用系统窗口列表里记的。"""
        got = ax.frame_of(self._win)
        if got is not None:
            return got
        b = self._cg_window()["kCGWindowBounds"]
        return (float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"]))

    def geometry(self) -> WindowGeometry:
        x, y, w, h = self._bounds()
        geo = WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"]))
        return WindowGeometry(x, y, w, h, scale=grab(self._capture, geo).shape[1] / w, handle=geo.handle)

    def capture(self) -> np.ndarray:
        x, y, w, h = self._bounds()
        return grab(self._capture, WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"])))

    def gone(self) -> bool:
        """程序自己退出了（比如点了保存就关）：再看画面也看不到，不是没按上。"""
        if not self._pid:
            return False
        try:  # 问系统进程还在不在：后台线程里程序列表不会及时更新
            os.kill(self._pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False

    def _window_count(self) -> int:
        """窗口和弹窗一共几个：读这个很快，连按时每一下都看得起。"""
        windows = self._windows() if self._now.get("borrowed") else \
            ax.attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXWindows") or []
        sheets = [c for w in windows for c in ax.attr(w, "AXChildren") or [] if ax.attr(c, "AXRole") in SHEETS]
        return len(windows) + len(sheets)

    def _same_windows(self) -> None:
        """连按途中弹了窗就不按了：后面的键会按到弹窗上。"""
        tapped, self._tapped = self._tapped, None
        if tapped is not None and self._window_count() != tapped:
            raise LiveError("窗口变了（可能弹了窗），这一下没按，看看现在的画面")

    @staticmethod
    def _close_pages(pid: int) -> None:
        """收尾：把这次开的网页都关掉再退出浏览器。不关的话，下次打开它会把上次的网页原样摆出来，
        模型看到的就是上一件事留下的搜索结果（实测它照着旧结果回答过）。"""
        for window in ax.attr(ax.AX.AXUIElementCreateApplication(pid), "AXWindows") or []:
            button = ax.attr(window, "AXCloseButton")
            if button is not None:
                ax.AX.AXUIElementPerformAction(button, "AXPress")
        time.sleep(0.3)  # 等窗口真的关上，再退出才不会被记成「退出时还开着」

    def _let_go(self, mine: dict) -> None:
        """放回原处再关掉一个自己开的程序；借来的窗口只放回原处，程序不关。
        助手自己开的投屏不放回用户屏幕（用户本来没开着它）：直接关掉，设备屏幕和音量随之还原。"""
        self._unwatch(mine["pid"])
        if mine.get("popover"):  # 弹出的卡片没搬过，跟着它的窗口走
            return
        if mine.get("serial"):
            netproxy.turn_off(mine["serial"])
            self.restore_device(mine["serial"])
        if mine.get("own_mirror"):
            mirror.stop(int(mine["own_mirror"]))
            return
        hidden(mine["app"], False)  # 藏起来的先露出来，才放得回原处
        if mine.get("serial") and mine.get("size"):
            mine["home"], mine["size"] = home_turned(mine["home"], mine["size"], ax.frame_of(mine["win"]))
        if mine.get("size"):  # 在虚拟屏上缩过：先放回原来的大小
            ax.AX.AXUIElementSetAttributeValue(mine["win"], "AXSize",
                                            ax.AX.AXValueCreate(ax.AX.kAXValueCGSizeType, NSSize(*mine["size"])))
        home = mine["home"]
        if mine.get("borrowed"):  # 借来的一定要回到用户看得见的屏上（借的时候它可能就停在虚拟屏上）
            frame = ax.frame_of(mine["win"])
            home = home_on_screen(home, mine.get("size") or (frame[2:] if frame else None), real_screens())
        if home:  # 放回原处，下次打开不会跑到一块已经没了的屏幕上
            ax.AX.AXUIElementSetAttributeValue(mine["win"], "AXPosition",
                                            ax.AX.AXValueCreate(ax.AX.kAXValueCGPointType, NSPoint(*home)))
        if mine.get("borrowed"):
            return
        if mine["text_doc"]:  # 这次的草稿不留
            subprocess.run(["osascript", "-e", 'tell application id "com.apple.TextEdit" to quit saving no'],
                           capture_output=True, timeout=5)
        else:
            if mine["bundle"] == SAFARI:  # 自己的浏览器不存网页，不用关
                self._close_pages(mine["pid"])
            programs.quit([mine["app"]])  # 只关这次自己打开的；不理「退出」就强制退

    def _mine_for(self, target: str) -> dict | None:
        raw = target.strip().removesuffix(".app")
        bundle = bundle_of(APP_NAMES.get(raw.casefold(), raw))
        return next((m for m in self._opened if bundle and m["bundle"] == bundle), None)

    def holds(self, target: str) -> bool:
        """这个程序是不是这里开的（留在虚拟屏上、藏着的也算）。"""
        return self._mine_for(target) is not None

    def give_up(self, target: str) -> None:
        """别的帮手要用这个程序、这里又没在用：关掉它，让那边自己开（只关这里开的）。"""
        mine = self._mine_for(target)
        if mine is None:
            return
        self._let_go(mine)
        self._opened = [m for m in self._opened if m is not mine]
        if mine is self._now:
            self._now, self._pid, self._win, self._screen_at = {}, 0, None, None
        with LEDGER_LOCK:
            ledger_save([x for x in ledger() if x.get("pid") != int(mine["pid"])])

    def close(self) -> None:
        for mine in self._opened:
            self._let_go(mine)
        self.drop_strays()  # 开了却没出窗口的也关掉
        mine_pids = {int(mine["pid"]) for mine in self._opened}
        with LEDGER_LOCK:
            ledger_save([x for x in ledger() if x.get("pid") not in mine_pids])
        self._opened, self._now, self._pid, self._win = [], {}, 0, None
        self._launched, self._started = set(), {}


_DIAG_LAST: dict = {}


def _open_diag(target, bundle, started, relaunched, apps, gave_up=False) -> None:  # TEMP 诊断，查完删
    import json
    import os
    now = time.monotonic()
    if not gave_up and now - _DIAG_LAST.get(bundle, 0) < 0.5:
        return
    _DIAG_LAST[bundle] = now
    try:
        import Quartz
        rows = []
        for a in apps:
            pid = int(a.processIdentifier())
            err, wins = ax.AX.AXUIElementCopyAttributeValue(ax.AX.AXUIElementCreateApplication(pid), "AXWindows", None)
            cg = [{"b": dict(r.get("kCGWindowBounds", {})), "on": bool(r.get("kCGWindowIsOnscreen")),
                   "layer": int(r.get("kCGWindowLayer", 0)), "name": str(r.get("kCGWindowName") or "")}
                  for r in (Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID) or [])
                  if int(r.get("kCGWindowOwnerPID", -1)) == pid]
            rows.append({"pid": pid, "launched": bool(a.isFinishedLaunching()), "policy": int(a.activationPolicy()),
                         "ax_err": int(err), "ax_n": len(wins or []), "cg": cg})
        line = {"t": round(now - started, 2), "target": target, "relaunched": relaunched, "gave_up": gave_up,
                "trusted": bool(ax.AX.AXIsProcessTrusted()), "apps": rows}
    except Exception as e:  # noqa: BLE001
        line = {"t": round(now - started, 2), "target": target, "error": repr(e)}
    path = os.path.expanduser("~/cyber-worker-data/open-diag.jsonl")
    with open(path, "a") as f:
        f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
