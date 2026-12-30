"""真实游戏窗口：截图、发键、找出游戏区域；模型开局观察。"""
import base64
import json
import os
import re
import time
import urllib.request

import cv2
import numpy as np
import Quartz

KEYCODE = {"left": 123, "right": 124, "down": 125, "up": 126, "space": 49, "return": 36,
           "a": 0, "s": 1, "d": 2, "w": 13, "r": 15, "p": 35, "z": 6, "x": 7, "j": 38, "k": 40,
           "0": 29, "1": 18, "2": 19, "3": 20}
from cyber_worker.infra.llm.subscription import is_subscription

from .paths import LLM_KEY, LLM_PROVIDER
from .paths import LLM_MODEL as MODEL
from .paths import LLM_URL as URL


def _core(text):
    """标题里只留文字和数字（去掉引号、🔊 这些表情和标点），用来比两边的标题是不是同一个窗口。"""
    return "".join(ch for ch in str(text) if ch.isalnum())[:24]


def opens_web_pages(pid: int) -> bool:
    """这个程序是不是浏览器：系统里登记了能打开网页（https）的程序。不认程序名，换哪个浏览器都一样。"""
    try:
        from AppKit import NSURL, NSRunningApplication, NSWorkspace

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        url = app.bundleURL() if app is not None else None
        if url is None:
            return False
        handlers = NSWorkspace.sharedWorkspace().URLsForApplicationsToOpenURL_(NSURL.URLWithString_("https://example.com"))
        return any(str(h.path()) == str(url.path()) for h in handlers or [])
    except Exception:
        return False


CONTENT_AT = 0.6  # 给网页拿焦点时点在窗口多高的地方（从上往下算）
FOCUS_LEAD = 0.8  # 秒：报了要点哪儿以后等这么久再点，直播窗里的光标差不多游到了


class GameWindow:
    def __init__(self, app):
        self.app = app
        title = os.environ.get("RP_TITLE")              # 一个程序开着好几个窗口（浏览器）：按标题挑那一个
        pid = int(os.environ.get("CW_GAME_PID") or 0)   # 工作室交过来的：就是助手刚打开的那个程序（可能在虚拟屏上）
        wins = [w for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0)
                if (w.get("kCGWindowOwnerPID") == pid if pid else w.get("kCGWindowOwnerName") == app)
                and w.get("kCGWindowLayer") == 0
                and (not title or title in str(w.get("kCGWindowName") or ""))]
        if not wins:
            raise SystemExit("先打开 " + app)
        w = max(wins, key=lambda w: w["kCGWindowBounds"]["Width"] * w["kCGWindowBounds"]["Height"]
                if w["kCGWindowBounds"]["Height"] > 60 else 0)      # 最大的那个（不是菜单栏那条）
        self.wid, self.pid = w["kCGWindowNumber"], w["kCGWindowOwnerPID"]
        self.title = str(w.get("kCGWindowName") or "")
        self.web = bool(self.title) and (bool(title) or opens_web_pages(self.pid))  # 浏览器里的网页游戏
        self.content_focused = False  # 网页内容拿到键盘焦点了没有（focus_content）

    @property
    def program(self):
        """经验、记忆按哪个名字记（这个游戏的名字）：浏览器里的游戏按网页标题里的游戏名
        （「chrome://dino/ - 恐龙游戏，按空格键…」→「恐龙游戏」），一个浏览器里的不同游戏各记各的；别的程序就是程序名。"""
        if self.title and (os.environ.get("RP_TITLE") or opens_web_pages(self.pid)):
            t = self.title.split(" - ")[-1]
            for sep in ("，", ",", "|", "｜", " — "):
                t = t.split(sep)[0]
            return t.strip() or self.app
        return self.app

    def grab(self):
        if shared() is not None:              # 工作室分过来的画面（虚拟屏上的游戏）
            end, f = time.monotonic() + 10, None
            while time.monotonic() < end:     # 程序刚打开时窗口还是一片空白：等它画出东西
                f = shared().latest()[0]
                if f is not None and f.std() > 8:
                    return f
                time.sleep(0.1)
            if f is not None:
                return f
            raise OSError("等了 10 秒，工作室还没分来画面")
        try:
            return self._shot()
        except OSError:                       # 虚拟屏上的窗口：工作室自己在推流时 screencapture 常截不到，改用持续画面拿一帧
            s = FrameStream(self.wid, fps=10)
            try:
                return s.latest()[0].copy()
            finally:
                s.stop()

    def _grab_cg(self):
        img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, self.wid,
                                             Quartz.kCGWindowImageBoundsIgnoreFraming | Quartz.kCGWindowImageNominalResolution)
        if img is None:                       # 这个会话里系统截图接口拿不到，退回 screencapture
            return self._shot()
        w, h = Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img)
        bpr = Quartz.CGImageGetBytesPerRow(img)
        data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(img))
        return np.frombuffer(data, np.uint8).reshape(h, bpr // 4, 4)[:, :w, [2, 1, 0]].copy()

    def _shot(self):
        import os
        import subprocess
        import tempfile
        f = os.path.join(tempfile.gettempdir(), f"rg-{self.wid}.png")
        for i in range(2):                    # 偶尔截不到：再试一下，还不行交给上面换办法
            if subprocess.run(["screencapture", "-x", "-o", "-r", f"-l{self.wid}", f], capture_output=True).returncode == 0:
                break
            time.sleep(0.2)
        else:
            raise OSError(f"截不到窗口 {self.wid} 的画面")
        bgr = cv2.imread(f)
        h, w = bgr.shape[:2]
        b = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, self.wid)[0]["kCGWindowBounds"]
        if w != int(b["Width"]):              # Retina：缩回和原来一样的点尺寸
            bgr = cv2.resize(bgr, (int(b["Width"]), int(b["Height"])), interpolation=cv2.INTER_NEAREST)
        return bgr[:, :, ::-1].copy()

    def front_title(self):
        """这个程序最前面的窗口叫什么（按键会进它）。"""
        import subprocess
        # 按键进的是焦点窗口（AXFocusedWindow），不一定是排在最前面的那个（截画面时 Chrome 会冒出一个叫 Window 的小窗）
        r = subprocess.run(["osascript", "-e", f'tell application "System Events" to tell process "{self.app}" to '
                            'get name of (value of attribute "AXFocusedWindow")'], capture_output=True, text=True, timeout=5)
        return r.stdout.strip()

    def ensure_front(self):
        """按键是发给整个程序的，程序会交给它最前面的窗口。一个程序开着好几个窗口（浏览器）时，
        先确认游戏窗口在最前面；不在就把它提上来；还不在就返回 False（别按，按了会打进别的窗口）。"""
        import subprocess
        if not os.environ.get("RP_TITLE"):  # 工作室交过来的窗口（CW_GAME_PID）：窗口已经是对的，只管网页焦点
            if self.web and not self.content_focused:
                self.focus_content()
            return True
        key = _core(self.title.split(" - ")[0])              # 系统那边的标题会多带「 - Google Chrome」；Chrome 还会加引号、🔊：只比文字
        if key and key in _core(self.front_title()):
            if self.web and not self.content_focused:
                self.focus_content()
            return True
        word = next((w for w in re.split(r"\s+", self.title) if len(_core(w)) >= 2), key)[:20].replace('"', "")
        subprocess.run(["osascript", "-e", f'tell application "System Events" to perform action "AXRaise" of '
                        f'(first window of process "{self.app}" whose name contains "{_core(word)}")'], capture_output=True, timeout=5)
        time.sleep(0.2)
        if not (key and key in _core(self.front_title())):
            return False
        if self.web:  # 换过窗口：焦点可能又落在地址栏、工具栏上
            self.focus_content()
        return True

    def focus_content(self) -> bool:
        """网页游戏的点击获取焦点（click-to-focus）：按键进的是窗口里有键盘焦点的地方，焦点停在地址栏、工具栏时，
        空格打进了地址栏，游戏收不到。在网页内容上后台点一下：只发给这个程序（automation/io/mac_post.Gesture），
        不动你的鼠标，也不把程序换到你的前台。"""
        from cyber_worker.automation.io.mac_post import Gesture
        info = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, self.wid)
        if not info:
            return False
        b = info[0]["kCGWindowBounds"]
        x, y = b["X"] + b["Width"] / 2, b["Y"] + b["Height"] * CONTENT_AT  # 偏下：避开顶上的地址栏、工具栏
        if os.environ.get(KEY_EVENTS):  # 工作室启动的：先说要点哪儿，直播窗里的光标游过去，等它到了再点
            _event({"focus": [round(x, 1), round(y, 1)]})
            time.sleep(FOCUS_LEAD)
        g = Gesture(self.pid, int(self.wid), (float(b["X"]), float(b["Y"])))
        g.focus()
        g.prime((x, y))
        for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            g.send(kind, (x, y))
            time.sleep(0.05)
        self.content_focused = True
        return True

    def key_down(self, name):
        Quartz.CGEventPostToPid(self.pid, Quartz.CGEventCreateKeyboardEvent(None, KEYCODE[name.lower()], True))
        HELD[(self.pid, name.lower())] = KEYCODE[name.lower()]
        pressed(name)

    def key_up(self, name):
        Quartz.CGEventPostToPid(self.pid, Quartz.CGEventCreateKeyboardEvent(None, KEYCODE[name.lower()], False))
        HELD.pop((self.pid, name.lower()), None)

    def key(self, name):
        code = KEYCODE[name.lower()]
        for down in (True, False):
            Quartz.CGEventPostToPid(self.pid, Quartz.CGEventCreateKeyboardEvent(None, code, down))
        pressed(name)


HELD: dict[tuple[int, str], int] = {}  # 按下还没松开的键：(程序, 键名) → 键码


def release_all() -> None:
    """把还按着的键全部松开：进程被叫停、出错退出时调用，不然那个键在游戏里一直算按着（再按别的键都没反应）。"""
    for (pid, _), code in list(HELD.items()):
        Quartz.CGEventPostToPid(pid, Quartz.CGEventCreateKeyboardEvent(None, code, False))
    HELD.clear()


KEY_EVENTS = "CW_KEY_EVENTS"  # 工作室启动时设上：每按一个键告诉它一声（直播、录像按键出声）


def _event(ev: dict) -> None:
    import sys
    sys.stdout.write("@cw " + json.dumps(ev) + "\n")
    sys.stdout.flush()


def pressed(name: str) -> None:
    """按了一个键：工作室启动的才报（单独跑实验时不往输出里塞）。和 play.EVENT 同一种行。"""
    if os.environ.get(KEY_EVENTS):
        _event({"key": str(name)})


def play_area(rgb):
    """游戏区域：画面里最大的一块「背景」（游戏格子的底），去掉标题栏、文字说明。
    背景可能是一种颜色，也可能是两种颜色交替（棋盘格、条纹）：两种都试，挑最像游戏区的。"""
    flat = rgb.reshape(-1, 3)
    vals, n = np.unique(flat[::7], axis=0, return_counts=True)
    order = list(np.argsort(-n)[:5])
    cands = [(vals[i],) for i in order[:4]] + [(vals[i], vals[j]) for x, i in enumerate(order) for j in order[x + 1:]]
    best = None
    for cols in cands:
        m = np.zeros(rgb.shape[:2], bool)
        for col in cols:
            m |= np.all(rgb == col, axis=2)
        m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))   # 补上格子里的东西
        k, lab, st, _ = cv2.connectedComponentsWithStats(m)
        if k <= 1:
            continue
        j = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
        x, y, w, h, a = st[j]
        if (w >= rgb.shape[1] * 0.98 and h >= rgb.shape[0] * 0.95) or (x <= 1 and x + w >= rgb.shape[1] - 1):
            continue                                   # 整个窗口 / 左右都贴着窗口边：是窗口底色混进来了，不是游戏区
        inner = rgb[y:y + h, x:x + w]
        near = np.zeros(inner.shape[:2], bool)
        for col in cols:
            near |= np.abs(inner.astype(int) - col.astype(int)).sum(2) <= 30
        busy = 1 - near.mean()                         # 里面有东西的比例
        bonus = 1.0 if len(cols) == 1 else 0.9         # 一种颜色能解释就优先一种颜色
        score = a * (0.2 + min(busy, 0.3)) * bonus
        if best is None or score > best[0]:
            best = (score, (int(x), int(y), int(x + w), int(y + h)), tuple(int(v) for v in cols[0]), cols)
    if best is None:                                   # 一块像游戏区的都没有：先当整个窗口都是，后面模型会给框
        return (0, 0, rgb.shape[1], rgb.shape[0]), tuple(int(v) for v in vals[order[0]])
    (x0, y0, x1, y1), col, cols = best[1], best[2], best[3]
    m = np.zeros((y1 - y0, x1 - x0), bool)
    for c in cols:
        m |= np.all(rgb[y0:y1, x0:x1] == np.array(c), axis=2)
    keep_c = np.nonzero(m.mean(0) > 0.3)[0]            # 收紧到「大部分是底色」的行列，去掉外圈的别的颜色
    keep_r = np.nonzero(m.mean(1) > 0.3)[0]
    if not len(keep_c) or not len(keep_r):             # 收不紧（画面还没画好之类）：就用找到的这一块
        return (x0, y0, x1, y1), col
    return (x0 + int(keep_c[0]), y0 + int(keep_r[0]), x0 + int(keep_c[-1]) + 1, y0 + int(keep_r[-1]) + 1), col


def bg_palette(board, block=16, spread=0.4):
    """背景调色板：盘面上「到处都有」的颜色（在至少 spread 比例的小块里出现）都算背景——
    铺满的底色、棋盘格的两种色、网格线、星点、圆点。开局（我还短的时候）算一次，这一局都用它。"""
    H, W = board.shape[0] // block, board.shape[1] // block
    code = (board[:H * block, :W * block].astype(np.int32) * np.array([65536, 256, 1])).sum(2)
    blocks = code.reshape(H, block, W, block).transpose(0, 2, 1, 3).reshape(H * W, -1)
    seen = {}
    for row in blocks:
        for v in np.unique(row):
            seen[v] = seen.get(v, 0) + 1
    out = [(int(v) >> 16 & 255, int(v) >> 8 & 255, int(v) & 255) for v, c in seen.items() if c >= spread * len(blocks)]
    return out or [tuple(int(x) for x in board.reshape(-1, 3)[0])]


from . import reward_spec

OPEN_PROMPT = """这是一个游戏窗口的截图。请观察后告诉我怎么玩（不知道的写 null，别瞎编）：
只回 JSON：{"type": "俯视 / 横版 / 竖版射击 / 3D / 回合制 / 其他", "realtime": true或false,
"move_keys": {"up": "键名", "down": "键名", "left": "键名", "right": "键名"},
"other_keys": {"重来": "键名", "开火": "键名", "跳": "键名"},
"me": "我（玩家控制的那个）大概长什么样", "goal": "目标是什么，一句话",
"things": [{"looks": "外观", "guess": "奖励 / 危险 / 障碍 / 空地", "why": "为什么这么猜"}],
"genre": "玩法，选最像的一种：格子里走动（贪吃蛇、吃豆人、迷宫、推箱子）/ 下落摆放（俄罗斯方块、噗哟、宝石方块）/ 挡板接球（打砖块、乒乓）/ 跑酷躲避（小恐龙、跳跃躲障碍）/ 滑动合并（2048）/ 交换消除（消消乐）/ 其他",
"piece_keys": {"转": "键名", "直接落下": "键名", "下": "键名"},
"rules": {"clear": "下落摆放才填。怎么消：row（整行填满）/ group（同一种颜色连在一起够数）",
          "n": "group 时几个连在一起才消，数字",
          "after": "消掉以后上面的怎么办：shift（整行往下挪）/ each（每一格各自往下掉）",
          "land": "落到底时：rigid（整块停住）/ each（每一格各自往下掉）"},
"score": "画面上表示得分的那几个字（照抄），没有写 null",
"view": {"area": [左, 上, 右, 下], "camera": "fixed / scroll_h / scroll_v / iso / 3d 选一个", "hud": [[左, 上, 右, 下]]},
""" + reward_spec.PROMPT_PART + """}
键名用英文：up down left right space r w a s d 之类。画面上写了规则就照画面写。
view 说游戏画面在截图的哪里：area 是游戏世界画在那里的矩形（不含浏览器工具栏、窗口标题、旁边的说明文字），
坐标用 0 到 1000 的相对值（左上角 0,0，右下角 1000,1000）；横版、卷轴游戏的 area 要把「我」能跳到、障碍能出现的高度都框进去。
camera 是镜头：fixed=画面不动（俯视棋盘、贪吃蛇、俄罗斯方块），scroll_h=横着滚（横版跑酷、平台跳跃），
scroll_v=竖着滚（竖版飞机射击），iso=斜视角（2.5D），3d=第一人称 / 第三人称。hud 是叠在上面的分数、血条那些框，没有就写 []。
""" + reward_spec.PROMPT_RULE


def post(url, body, timeout=120):
    """发给设置 › 模型服务 里配的那个模型。按 OpenAI 的格式写、按它的格式读；选的是订阅就交给统一工厂建的那一个。"""
    if is_subscription(LLM_PROVIDER):
        from cyber_worker.infra.llm.build import from_env
        from cyber_worker.infra.llm.subscription import complete_openai
        return complete_openai(from_env(), body)
    headers = {"Content-Type": "application/json"}
    if LLM_KEY:
        headers["Authorization"] = f"Bearer {LLM_KEY}"
    req = urllib.request.Request(url, json.dumps(body).encode(), headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        got = json.loads(r.read())
    from cyber_worker.infra.llm import token_usage
    token_usage.write_to_parents()
    used = got.get("usage") or {}
    token_usage.record(LLM_PROVIDER, MODEL, {"prompt": used.get("prompt_tokens"), "out": used.get("completion_tokens"),
                                             "cached": (used.get("prompt_tokens_details") or {}).get("cached_tokens")})
    return got


def observe(rgb, timeout=120, extra=""):
    ok, png = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    body = {"model": MODEL, "temperature": 0.2, "max_tokens": 1200, "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": OPEN_PROMPT + ("\n" + extra if extra else "")},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png.tobytes()).decode()}}]}]}
    t = time.time()
    out = post(URL, body, timeout)["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", re.sub(r"<think>.*?</think>", "", out, flags=re.S), re.S)
    return (json.loads(m.group(0)) if m else {}), time.time() - t


_OUT = []


def _stream_output():
    """ObjC 类只能定义一次：所有 FrameStream 共用，帧交给各自的 owner。"""
    if _OUT:
        return _OUT[0]
    import CoreMedia
    import ScreenCaptureKit as SC
    from Foundation import NSObject

    class RgStreamOut(NSObject):
        def stream_didOutputSampleBuffer_ofType_(self, stream, buf, kind):
            me = getattr(self, "owner", None)
            if me is None or kind != SC.SCStreamOutputTypeScreen:
                return
            att = CoreMedia.CMSampleBufferGetSampleAttachmentsArray(buf, False)
            if att and len(att):
                st = att[0].get(SC.SCStreamFrameInfoStatus)
                if st is not None and st != SC.SCFrameStatusComplete:
                    return                     # 画面没变的空帧
            pix = CoreMedia.CMSampleBufferGetImageBuffer(buf)
            Quartz.CVPixelBufferLockBaseAddress(pix, 1)
            try:
                w, h = Quartz.CVPixelBufferGetWidth(pix), Quartz.CVPixelBufferGetHeight(pix)
                bpr = Quartz.CVPixelBufferGetBytesPerRow(pix)
                raw = Quartz.CVPixelBufferGetBaseAddress(pix).as_buffer(bpr * h)
                rgb = np.frombuffer(raw, np.uint8).reshape(h, bpr // 4, 4)[:, :w, 2::-1].copy()
            finally:
                Quartz.CVPixelBufferUnlockBaseAddress(pix, 1)
            with me.lock:
                me.frame, me.t, me.n = rgb, time.monotonic(), me.n + 1
    _OUT.append(RgStreamOut)
    return RgStreamOut


class FrameStream:
    """持续拿一个窗口的画面（ScreenCaptureKit）：系统每出一帧就推过来，永远留着最新的一张。
    只要这个窗口；给了 rect（窗口里的点坐标 x0,y0,x1,y1）就只要那一块。尺寸按点，不要 Retina 两倍。"""

    def __init__(self, wid, rect=None, fps=60):
        import threading

        import CoreMedia
        import ScreenCaptureKit as SC
        from AppKit import NSApplication
        NSApplication.sharedApplication()      # 先连上窗口服务器，否则 SCK 断言失败
        self.lock = threading.Lock()
        self.frame, self.t, self.n = None, 0.0, 0
        got, ev = {}, threading.Event()

        def on_content(content, err):
            got["c"], got["e"] = content, err
            ev.set()
        SC.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
            True, True, on_content)
        if not ev.wait(5) or got["e"]:
            raise OSError(f"拿不到窗口列表：{got.get('e')}")
        win = next((w for w in got["c"].windows() if w.windowID() == wid), None)
        if win is None:
            raise OSError("窗口不见了")
        fw, fh = int(win.frame().size.width), int(win.frame().size.height)
        cfg = SC.SCStreamConfiguration.alloc().init()
        if rect:
            x0, y0, x1, y1 = rect
            cfg.setSourceRect_(((x0, y0), (x1 - x0, y1 - y0)))
            fw, fh = x1 - x0, y1 - y0
        cfg.setWidth_(fw)
        cfg.setHeight_(fh)
        cfg.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, fps))
        cfg.setQueueDepth_(3)
        cfg.setShowsCursor_(False)
        cfg.setPixelFormat_(1111970369)       # 'BGRA'
        self._out = _stream_output().alloc().init()
        self._out.owner = self
        self._stream = SC.SCStream.alloc().initWithFilter_configuration_delegate_(
            SC.SCContentFilter.alloc().initWithDesktopIndependentWindow_(win), cfg, None)
        ok, err = self._stream.addStreamOutput_type_sampleHandlerQueue_error_(self._out, SC.SCStreamOutputTypeScreen, None, None)
        if not ok:
            raise OSError(f"加不上输出：{err}")
        ev.clear()

        def on_start(e):
            got["s"] = e
            ev.set()
        self._stream.startCaptureWithCompletionHandler_(on_start)
        if not ev.wait(5) or got.get("s"):
            raise OSError(f"开始不了：{got.get('s')}")
        t = time.monotonic()
        while self.frame is None and time.monotonic() - t < 2:
            time.sleep(0.005)
        if self.frame is None:
            raise OSError("两秒没来一帧")

    def latest(self):
        with self.lock:
            return self.frame, self.t

    def newer(self, than, timeout=1.0):
        """等一张比 than（时间）新的；超时就给最新的。"""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                if self.t > than:
                    return self.frame, self.t
            time.sleep(0.001)
        return self.latest()

    def stop(self):
        try:
            self._stream.stopCaptureWithCompletionHandler_(None)
        except Exception:
            pass


class PolledFrames:
    """拿不到持续画面（没给屏幕录制权限时系统不回应）的后备：后台一张张截，接口和 FrameStream 一样。慢（一张约 0.1 秒）。"""

    def __init__(self, win, rect=None):
        import threading
        self.win, self.rect = win, rect
        self.lock = threading.Lock()
        self.frame, self.t, self.n = None, 0.0, 0
        self._stop = False
        threading.Thread(target=self._run, daemon=True).start()
        end = time.monotonic() + 3
        while self.frame is None and time.monotonic() < end:
            time.sleep(0.01)
        if self.frame is None:
            raise OSError("截不到图")

    def _run(self):
        while not self._stop:
            try:
                f = self.win.grab()
            except Exception:
                time.sleep(0.2)
                continue
            if self.rect:
                x0, y0, x1, y1 = self.rect
                f = f[y0:y1, x0:x1].copy()
            with self.lock:
                self.frame, self.t, self.n = f, time.monotonic(), self.n + 1

    def latest(self):
        with self.lock:
            return self.frame, self.t

    def newer(self, than, timeout=1.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                if self.t > than:
                    return self.frame, self.t
            time.sleep(0.002)
        return self.latest()

    def stop(self):
        self._stop = True


_SHARED = []


def shared():
    """工作室分过来的画面（CW_FRAMES = 共享内存的名字）：虚拟屏只有工作室录得到，游戏在那上面时就读这个。"""
    if not _SHARED:
        name = os.environ.get("CW_FRAMES")
        if name:
            from cyber_worker.automation.frame_share import FrameReader
            _SHARED.append(FrameReader(name))
        else:
            _SHARED.append(None)
    return _SHARED[0]


def window_size(win) -> tuple[int, int] | None:
    """窗口现在多大（点）；查不到（窗口没了、不在屏上）返回 None。"""
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, win.wid) or []:
        if w.get("kCGWindowNumber") == win.wid:
            b = w["kCGWindowBounds"]
            return int(b["Width"]), int(b["Height"])
    return None


def stream(win, rect=None, fps=60):
    """持续画面：工作室分来的优先；否则用系统的持续推流，起不来就退回后台一张张截。"""
    if shared() is not None:
        return shared() if rect is None else CroppedFrames(shared(), rect)
    try:
        return FrameStream(win.wid, rect=rect, fps=fps)
    except OSError:
        return PolledFrames(win, rect)


class CroppedFrames:
    """同一路截图里只要一块：后备模式下游戏区和整窗共用一路截图，不截两遍。"""

    def __init__(self, src, rect):
        self.src, self.rect = src, rect

    def _cut(self, got):
        f, t = got
        x0, y0, x1, y1 = self.rect
        return (None if f is None else f[max(0, y0):y1, max(0, x0):x1]), t   # 负数在切片里是「从后往前数」：不能用

    def latest(self):
        return self._cut(self.src.latest())

    def newer(self, than, timeout=1.0):
        return self._cut(self.src.newer(than, timeout))

    def stop(self):
        pass
