"""真设备的控制通道：在设备上另起一个只管控制的 scrcpy 服务（不传画面、声音），按 scrcpy 的控制协议发手指触摸、按键和文字。

scrcpy 窗口只用来看画面。电脑上的鼠标事件要经过窗口（窗口在虚拟显示器上时 SDL 只认真鼠标的位置，后台点击进不去），
这里直接把「第几号手指在设备第几个像素按下 / 移动 / 抬起、按多重」发给设备，窗口在哪、真鼠标在哪都不影响。
设备收到的和在 scrcpy 窗口里点是同一种注入。坐标是设备屏幕的像素，尺寸必须是设备当前的显示尺寸（横竖屏不同），
不对服务会丢掉这次触摸。

控制消息（scrcpy 2.0 起不变，大端）：类型 2 = 注入触摸；动作 0 按下 / 1 抬起 / 2 移动；手指编号 u64；
x、y i32；屏幕宽、高 u16；压力 u16（0xffff = 1.0）；动作按键、按键 u32（触摸都是 0）。
类型 0 = 注入按键：动作 u8（0 按下 / 1 抬起）、安卓键码 i32、重复次数 u32、修饰键 metaState u32。
类型 9 = 设剪贴板：序号 u64（0 = 不要回执）、是否顺手粘贴 u8、长度 u32 + UTF-8。打字全走它：
注入文字（类型 1）在设备上是模拟按键，输入法在中文模式时字母会变成拼音候选；粘贴不经过输入法，中英文都一样。
类型 10 = 开关设备自己的屏幕：只关面板，系统和投屏照常跑；用户按一下电源键就亮回来。
"""
from __future__ import annotations

import os
import random
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path

from cyber_worker.automation.io.android import ui_tree
from cyber_worker.automation.io.android.adb import ASK_WHICH, Adb, AdbError, SeveralDevices, find_adb, one_device

DOWN, UP, MOVE = 0, 1, 2
FINGER = 0               # 手指编号：小的数字是手指（负数是鼠标），设备上报成手指触摸
REMOTE_JAR = "/data/local/tmp/cw-control.jar"
KEY_GAP = 0.03           # 秒：按下和抬起之间
PASTE_SETTLE = 0.3  # 粘贴后等应用把剪贴板读走（秒）
ENTER = 66
TYPE_CHUNK, TYPE_GAP = 2, 0.05  # 一次写几个字、隔多久
SELECT_ALL = 29          # 配上 ctrl 是全选（安卓键码 A）
TAP_SLOP = 24            # 手指按下到抬起挪动不超过几像素算点一下
TYPED_MAX = 80           # 比这长的整段写进去：一点点冒太慢

# 安卓键码（android.view.KeyEvent）。名字和电脑上的按键名一样，另加设备上才有的：back 返回、home 回桌面、
# recent 最近任务、wakeup 点亮屏幕、menu 菜单（没设密码的锁屏按它直接解开）。
KEYCODES = {
    **{chr(ord("a") + i): 29 + i for i in range(26)}, **{str(d): 7 + d for d in range(10)},
    "enter": ENTER, "return": ENTER, "回车": ENTER, "tab": 61, "space": 62, "空格": 62,
    "backspace": 67, "delete": 67, "退格": 67, "forwarddelete": 112,
    "escape": 4, "esc": 4, "back": 4, "返回": 4, "home": 3, "主页": 3, "桌面": 3,
    "recent": 187, "recents": 187, "最近任务": 187, "menu": 82, "wakeup": 224, "唤醒": 224,
    "forward": 125, "前进": 125,
    "left": 21, "right": 22, "up": 19, "down": 20, "pageup": 92, "pagedown": 93, "end": 123,
    "volumeup": 24, "volumedown": 25, "minus": 69, "equal": 70, ",": 55, ".": 56, "/": 76,
}
NAVIGATION = {"cmd+[": "back", "cmd+]": "forward"}  # 电脑上后退、前进的快捷键，设备上是单独的键
META = {"shift": 0x41, "ctrl": 0x3000, "control": 0x3000, "cmd": 0x3000, "command": 0x3000,  # 电脑上的 cmd 在安卓上是 ctrl
        "alt": 0x12, "option": 0x12}
CONNECT_TRIES = 20
CONNECT_GAP = 0.15


class TouchError(RuntimeError):
    pass


def device_key(combo: str) -> tuple[int, int] | None:
    """「ctrl+a」「back」→（安卓键码, metaState）。不认识的返回 None。"""
    parts = [p.strip().casefold() for p in combo.replace("＋", "+").split("+") if p.strip()]
    if nav := NAVIGATION.get("+".join(parts)):
        parts = [nav]
    if not parts or any(p not in META for p in parts[:-1]):
        return None
    code = KEYCODES.get(parts[-1])
    meta = 0
    for p in parts[:-1]:
        meta |= META[p]
    return None if code is None else (code, meta)


def key_name(combo: str) -> str:
    """给人看的键名：后退、前进在设备上没有快捷键，写成它真正按的那个键。"""
    nav = NAVIGATION.get("".join(combo.casefold().split()))
    return {"back": "返回", "forward": "前进"}.get(nav or "", combo)


def server_jar() -> tuple[Path, str] | None:
    """scrcpy 自带的服务端和它的版本号（服务端只认同版本的客户端参数）。SCRCPY_SERVER_PATH 优先。"""
    exe = shutil.which("scrcpy")
    jar = Path(os.environ["SCRCPY_SERVER_PATH"]) if os.environ.get("SCRCPY_SERVER_PATH") else (
        Path(exe).resolve().parent.parent / "share" / "scrcpy" / "scrcpy-server" if exe else None)
    if jar is None or not jar.exists() or not exe:
        return None
    out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10).stdout
    found = re.search(r"scrcpy (\d+(?:\.\d+)+)", out)
    return (jar, found.group(1)) if found else None


class TouchChannel:
    """一台设备的触摸通道：第一次用时起服务、连上；断了下次用时重连。线程安全。"""

    _down: tuple[float, float] | None = None  # 手指按在哪
    replaces: tuple[float, float] | None = None  # 刚点的位置（负数 = 按了全选）：接着打字就替换那个框里的字

    def __init__(self, adb: Adb, jar: Path, version: str) -> None:
        self.adb, self.jar, self.version = adb, jar, version
        self.scid = f"{random.randrange(1, 0x7FFFFFFF):08x}"
        self.port = 0
        self._sock: socket.socket | None = None
        self._server: subprocess.Popen | None = None
        self._size: tuple[int, int] | None = None
        self._lock = threading.Lock()

    def natural_size(self) -> tuple[int, int]:
        """设备屏幕的像素（竖着拿时的宽、高）。"""
        if self._size is None:
            found = re.search(r"(\d+)x(\d+)", self.adb.shell("wm size", check=False))
            if not found:
                raise TouchError("读不到设备的屏幕大小")
            w, h = int(found.group(1)), int(found.group(2))
            self._size = (min(w, h), max(w, h))
        return self._size

    def _connect(self) -> socket.socket:
        if self._sock is not None:
            return self._sock
        self.adb.push(self.jar, REMOTE_JAR)
        out = self.adb.run("forward", "tcp:0", f"localabstract:scrcpy_{self.scid}").strip()  # tcp:0 = 让 adb 挑空闲端口
        if not out.splitlines() or not out.splitlines()[-1].isdigit():
            raise TouchError(f"adb 转发没成功：{out}")
        self.port = int(out.splitlines()[-1])
        cmd = [str(self.adb.exe), *(["-s", self.adb.serial] if self.adb.serial else []), "shell",
               f"CLASSPATH={REMOTE_JAR}", "app_process", "/", "com.genymobile.scrcpy.Server", self.version,
               f"scid={self.scid}", "log_level=warn", "video=false", "audio=false", "control=true",
               "tunnel_forward=true", "send_device_meta=false", "send_dummy_byte=true", "cleanup=false",
               "clipboard_autosync=false"]  # 设备剪贴板变了不往回发：这边不读
        self._server = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(CONNECT_TRIES):
            time.sleep(CONNECT_GAP)
            try:
                sock = socket.create_connection(("127.0.0.1", self.port), timeout=2)
                if sock.recv(1):  # 服务起来了才回这一个字节；没起来时 adb 接了又马上断
                    self._sock = sock
                    return sock
                sock.close()
            except OSError:
                continue
        self.close()
        raise TouchError("连不上设备上的控制服务")

    def touch(self, action: int, x: float, y: float, size: tuple[int, int], pressure: float = 0.0,
              finger: int = FINGER) -> None:
        """size：设备当前的显示尺寸（宽、高），横屏时宽比高大。finger：第几根手指（多指手势各用各的编号）。"""
        if action == DOWN:
            self._down, self.replaces = (x, y), None
        elif action == UP and self._down and max(abs(x - self._down[0]), abs(y - self._down[1])) <= TAP_SLOP:
            self.replaces = (x, y)
        self._send(struct.pack(">BBqiiHHHII", 2, action, finger, round(x), round(y), size[0], size[1],
                               round(max(0.0, min(1.0, pressure)) * 0xFFFF), 0, 0))

    def key(self, code: int, meta: int = 0, hold: float = 0.0) -> None:
        """按一下安卓键（hold = 按住几秒）。"""
        self.replaces = (-1.0, -1.0) if code == SELECT_ALL and meta & META["ctrl"] else None
        self._send(struct.pack(">BBiII", 0, DOWN, code, 0, meta))
        time.sleep(max(KEY_GAP, hold))
        self._send(struct.pack(">BBiII", 0, UP, code, 0, meta))

    def screen_off(self) -> None:
        """关掉设备自己的屏幕（画面照样投到电脑上）；本来就关着的没有影响。"""
        self._send(struct.pack(">BB", 10, 0))

    def text(self, text: str) -> None:
        """打一段字：直接写进输入框，短的一点点冒出来；应用不认就整段放进剪贴板粘贴（都不受输入法中英文模式影响）。
        中间的换行跟着进去，最后面的换行按回车。粘贴是应用自己过一会儿才去读剪贴板：紧接着放下一段，前一段就丢了，所以粘完等一下。"""
        body = text.rstrip("\n")
        if body and self.replaces is not None:  # 刚点进框、刚按了全选：原来的字不要了，和电脑上一样
            ui_tree.client(self.adb).clear(*self.replaces)
            self.replaces = None
        if body and not self._insert(body):
            self._paste(body)
        for _ in range(len(text) - len(body)):
            self.key(ENTER)

    def _insert(self, text: str) -> bool:
        """写进输入框。第一截就没写成：框里没变，换粘贴；中途没写成就把剩下的粘进去。"""
        tree = ui_tree.client(self.adb)
        size = TYPE_CHUNK if len(text) <= TYPED_MAX else len(text)
        for at in range(0, len(text), size):
            if at:
                time.sleep(TYPE_GAP)
            if not tree.insert(text[at:at + size]):
                if at:
                    self._paste(text[at:])
                return at > 0
        return True

    def _paste(self, text: str) -> None:
        """放进剪贴板再粘贴：系统会弹「已复制」的小窗、冲掉用户复制的东西，只在直接写不进去时用。"""
        data = text.encode()
        self._send(struct.pack(">BqBI", 9, 0, 1, len(data)) + data)
        time.sleep(PASTE_SETTLE)

    def _send(self, msg: bytes) -> None:
        with self._lock:
            for attempt in (1, 2):
                try:
                    self._connect().sendall(msg)
                    return
                except (OSError, AdbError) as e:
                    self.close()
                    if attempt == 2:
                        raise TouchError(f"没发到设备上：{e}") from e

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._server is not None:
            self._server.terminate()
            self._server = None
        if self.port:
            self.adb.run("forward", "--remove", f"tcp:{self.port}", check=False)
            self.port = 0


_SHARED: dict[str, TouchChannel] = {}  # 设备编号 → 它的控制通道（接着几台就有几条）
_SHARED_LOCK = threading.Lock()
_CHECKED: dict[str, float] = {}
RECHECK = 2.0  # 秒：这么久内用过就不再问 adb 这台还在不在（沿路径拖时每一小步都要通道）


def shared(serial: str = "") -> TouchChannel:
    """这台真设备的控制通道（模拟器不算）；没给编号就是用户选的那台，只接一台时就是那台。拔掉的那台的通道关掉。
    没有 adb、scrcpy 或设备，或者接着好几台分不出是哪台时抛 TouchError，说怎么办。"""
    with _SHARED_LOCK:
        if serial in _SHARED and time.monotonic() - _CHECKED.get(serial, 0.0) < RECHECK:
            _CHECKED[serial] = time.monotonic()
            return _SHARED[serial]
        exe = find_adb()
        if exe is None:
            raise TouchError("电脑上没找到 adb")
        try:
            serials = [s for s in Adb(exe).devices() if not s.startswith("emulator-")]
            for gone in set(_SHARED) - set(serials):
                _SHARED.pop(gone).close()
            serial = serial or one_device()[0]
        except SeveralDevices as e:
            raise TouchError(f"{e}。{ASK_WHICH}") from e
        except AdbError as e:
            raise TouchError(str(e)) from e
        if serial not in serials:
            raise TouchError("那台设备已经拔掉了")
        _CHECKED[serial] = time.monotonic()
        if serial in _SHARED:
            return _SHARED[serial]
        found = server_jar()
        if found is None:
            raise TouchError("电脑上没找到 scrcpy")
        _SHARED[serial] = TouchChannel(Adb(exe, serial), *found)
        return _SHARED[serial]


def close_shared() -> None:
    """工作室退出时：关掉每台设备上的控制服务和端口转发。"""
    with _SHARED_LOCK:
        for channel in _SHARED.values():
            channel.close()
        _SHARED.clear()


TITLE_BAR = 28.0  # 点：用户自己开的投屏窗口上面有标题栏，画面在它下面（助手开的没有标题栏）


def title_bar(window: tuple[float, float, float, float], device: tuple[int, int]) -> float:
    """窗口上面有没有标题栏：去掉标题栏后更合设备的长宽比就是有。"""
    w, h = window[2], window[3]
    want = device[1] / device[0]
    return TITLE_BAR if h > TITLE_BAR and abs((h - TITLE_BAR) / w - want) < abs(h / w - want) else 0.0


def oriented(window: tuple[float, float, float, float], natural: tuple[int, int]) -> tuple[int, int]:
    """设备现在横着还是竖着：按窗口（去掉可能有的标题栏）横竖认；返回现在的显示像素（宽, 高）。"""
    w, h = natural
    turned = (h, w)
    bar = min(title_bar(window, (w, h)), title_bar(window, turned))
    return turned if window[2] > window[3] - bar else (w, h)


def video_rect(window: tuple[float, float, float, float], device: tuple[int, int]) -> tuple[float, float, float, float]:
    """投屏窗口里画面的位置（点）：标题栏（有的话）下面，按设备的长宽比放大、居中（窗口不合比例时两边或上下留黑）。"""
    x, y, w, h = window
    bar = title_bar(window, device)
    y, h = y + bar, max(1.0, h - bar)
    scale = min(w / device[0], h / device[1])
    vw, vh = device[0] * scale, device[1] * scale
    return x + (w - vw) / 2, y + (h - vh) / 2, vw, vh


class DeviceSink:
    """指针动作串的接收端（automation/act/actions 的 PointerSink）：窗口里的点 → 设备上的手指触摸。
    窗口是横的就当设备横着拿（显示尺寸宽高对调）；点在画面外的按到画面边上。"""

    def __init__(self, channel: TouchChannel, window: tuple[float, float, float, float], finger: int = FINGER) -> None:
        w, h = channel.natural_size()
        self.finger = finger
        self.channel = channel
        self.size = oriented(window, (w, h))
        self.rect = video_rect(window, self.size)

    def _pixel(self, point: tuple[float, float]) -> tuple[float, float]:
        x, y, w, h = self.rect
        px = (point[0] - x) / w * self.size[0]
        py = (point[1] - y) / h * self.size[1]
        return min(max(px, 0.0), self.size[0] - 1.0), min(max(py, 0.0), self.size[1] - 1.0)

    def down(self, point: tuple[float, float], button: int) -> None:
        self.channel.touch(DOWN, *self._pixel(point), self.size, pressure=1.0, finger=self.finger)

    def move(self, point: tuple[float, float], pressed: bool) -> None:
        if pressed:  # 手指没按着时不存在「移动」
            self.channel.touch(MOVE, *self._pixel(point), self.size, pressure=1.0, finger=self.finger)

    def up(self, point: tuple[float, float], button: int) -> None:
        self.channel.touch(UP, *self._pixel(point), self.size, pressure=0.0, finger=self.finger)
