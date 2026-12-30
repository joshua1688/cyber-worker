"""基于 pynput 的鼠标键盘操作、真实输入监听和全局热键，macOS 和 Windows 共用。

坐标约定：对外一律是「点」。pynput 用的是系统输入坐标——macOS 上就是点，
Windows（进程开启 DPI 感知后）是物理像素，两者之间差一个 input_factor。
"""

from __future__ import annotations

import random
import sys
import threading
import time
from collections.abc import Callable

from cyber_worker.automation.act import human

_RNG = random.Random()


def _lock_objc_lazy_imports() -> None:
    """pyobjc 的系统函数是第一次用到时才加载的，这一步没加锁：几个监听线程同时第一次用同一个函数
    （AXIsProcessTrusted、CGEventGetLocation……），有一个会 KeyError，那个监听就死了
    （启动时丢了热键 / 输入监听，录制时丢了鼠标，一步都录不到）。给每个懒加载模块的取属性包一把锁；
    加载完的会缓存在模块里，以后不再经过这里，不影响速度。

    列名字（__dir__ / __all__）是另一个入口：它一口气清空待加载的函数表、再挪到别处。别的线程恰好这时来取
    AXIsProcessTrusted，表空了、新地方还没放好，就 AttributeError（启动时偶尔报这个，键盘监听死掉）。
    所以 __dir__ 也锁上；锁里还取不到，再看一眼模块里是不是已经放好了。"""
    import objc
    import objc._lazyimport as lazy

    lock = threading.RLock()  # 可重入：取 Quartz.X 时会再去它依赖的模块里取

    def locked(getattr_, globals_dict):
        def inner(name):
            with lock:
                try:
                    return getattr_(name)
                except AttributeError:
                    if globals_dict is not None and name in globals_dict:
                        return globals_dict[name]
                    raise
        inner.locked = True
        return inner

    def locked_dir(dir_):
        def inner():
            with lock:
                return dir_()
        inner.locked = True
        return inner

    lazy_getattr = "createFrameworkDirAndGetattr.<locals>.__getattr__"
    lazy_dir = "createFrameworkDirAndGetattr.<locals>.__dir__"
    for module in list(sys.modules.values()):  # 已经导入了的（Quartz、HIServices……）
        names = getattr(module, "__dict__", {})
        getattr_, dir_ = names.get("__getattr__"), names.get("__dir__")
        if getattr(getattr_, "__qualname__", "") == lazy_getattr:
            module.__getattr__ = locked(getattr_, names)
        if getattr(dir_, "__qualname__", "") == lazy_dir:
            module.__dir__ = locked_dir(dir_)
    create = lazy.createFrameworkDirAndGetattr  # 以后才导入的：框架的 __init__ 用 objc.createFrameworkDirAndGetattr 生成
    if not getattr(create, "locked", False):
        def locked_create(*args, **kwargs):
            dir_, getattr_ = create(*args, **kwargs)
            return locked_dir(dir_), locked(getattr_, kwargs.get("globals_dict"))
        locked_create.locked = True
        lazy.createFrameworkDirAndGetattr = objc.createFrameworkDirAndGetattr = locked_create


if sys.platform == "darwin":
    _lock_objc_lazy_imports()

_SPECIAL_KEYS = {
    "enter": "enter", "return": "enter", "tab": "tab", "space": "space",
    "backspace": "backspace", "delete": "delete", "esc": "esc", "escape": "esc",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "home": "home", "end": "end", "page_up": "page_up", "page_down": "page_down",
    "cmd": "cmd", "command": "cmd", "win": "cmd", "ctrl": "ctrl", "control": "ctrl",
    "alt": "alt", "option": "alt", "shift": "shift",
    **{f"f{i}": f"f{i}" for i in range(1, 13)},
}


def _key(name: str):
    from pynput.keyboard import Key, KeyCode

    name = name.lower()
    if name in _SPECIAL_KEYS:
        return getattr(Key, _SPECIAL_KEYS[name])
    if len(name) == 1:
        return KeyCode.from_char(name)
    raise ValueError(f"未知按键：{name}")


def _button(name: str):
    from pynput.mouse import Button

    return {"left": Button.left, "right": Button.right, "middle": Button.middle}[name]


class PynputInput:
    """ScreenIO 中与鼠标键盘相关的那一半。子类负责窗口与截图，并维护 input_factor。"""

    input_factor: float = 1.0  # 输入坐标 = 点 × input_factor

    def __init__(self) -> None:
        from pynput import keyboard, mouse

        self._mouse = mouse.Controller()
        self._kb = keyboard.Controller()

    def input_to_points(self, x: float, y: float) -> tuple[float, float]:
        return x / self.input_factor, y / self.input_factor

    def mouse_position(self) -> tuple[float, float]:
        x, y = self._mouse.position
        return self.input_to_points(float(x), float(y))

    def move_mouse(self, x: float, y: float) -> None:
        f = self.input_factor
        self._mouse.position = (round(x * f), round(y * f))

    def click(self, button: str) -> None:
        """按下、按住一小会儿（像人：不是瞬间按下松开）、松开。"""
        b = _button(button)
        self._mouse.press(b)
        try:
            time.sleep(human.press_dwell(_RNG))
        finally:
            self._mouse.release(b)

    def mouse_down(self, button: str) -> None:
        self._mouse.press(_button(button))

    def mouse_up(self, button: str) -> None:
        self._mouse.release(_button(button))

    def type_char(self, ch: str) -> None:
        if len(ch) != 1:
            self._kb.type(ch)
            return
        self._kb.press(ch)  # 按住一小会儿再松，像人按键
        try:
            time.sleep(human.key_dwell(_RNG))
        finally:
            self._kb.release(ch)

    def press_combo(self, combo: str) -> None:
        keys = [_key(k) for k in combo.split("+")]
        pressed = []
        try:
            for k in keys:
                self._kb.press(k)
                pressed.append(k)
            time.sleep(human.key_dwell(_RNG))
        finally:
            for k in reversed(pressed):
                self._kb.release(k)

    def key_down(self, name: str) -> None:
        self._kb.press(_key(name))

    def key_up(self, name: str) -> None:
        self._kb.release(_key(name))

    def scroll(self, dy: int, dx: int = 0) -> None:
        # pynput：dy 正数向上、dx 正数向右；我们约定 dy 正数向下
        self._mouse.scroll(dx, -dy)

    def clear_field(self) -> None:
        self.press_combo("cmd+a" if sys.platform == "darwin" else "ctrl+a")
        self.press_combo("backspace")


class InputActivityMonitor:
    """监听真实鼠标键盘输入，忽略程序自己注入的事件（pynput ≥ 1.8 的 injected 参数）。"""

    def __init__(self) -> None:
        from pynput import keyboard, mouse

        self._last = time.monotonic()
        self._mouse = mouse.Listener(
            on_move=self._on_event, on_click=self._on_event, on_scroll=self._on_event
        )
        self._kb = keyboard.Listener(on_press=self._on_event)
        self._mouse.start()
        self._kb.start()

    def _on_event(self, *args) -> None:
        if args and args[-1] is True:  # injected
            return
        self._last = time.monotonic()

    def seconds_since_user_input(self) -> float:
        return time.monotonic() - self._last

    def stop(self) -> None:
        self._mouse.stop()
        self._kb.stop()


def wait_for_click(timeout: float) -> tuple[float, float] | None:
    """等用户的下一次真实左键点击（忽略程序注入的），返回系统输入坐标；超时返回 None。"""
    from pynput import mouse

    got: dict[str, tuple[float, float]] = {}
    done = threading.Event()

    def on_click(x, y, button, pressed, injected=False):
        if pressed and not injected and button == mouse.Button.left:
            got["pos"] = (float(x), float(y))
            done.set()
            return False
        return None

    with mouse.Listener(on_click=on_click):
        done.wait(timeout)
    return got.get("pos")


MODIFIERS = ("ctrl", "shift", "alt", "cmd")  # 也是组合键里修饰键的固定顺序

# Windows 虚拟键码 → 键名。按住 Ctrl+Alt 时，pynput 给出的字母键只有键码、没有字符（比如 R 是 <82>）
WIN_VK = {
    **{0x30 + i: str(i) for i in range(10)},
    **{0x41 + i: chr(0x61 + i) for i in range(26)},
    0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/", 0xC0: "`",
    0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'",
}

# macOS 键码 → 美式键盘上的字符。按住 Option 时字母会变成特殊符号（R → ®，T → †，. → ≥），只能按键码认
_MAC_VK = {
    0: "a", 1: "s", 2: "d", 3: "f", 4: "h", 5: "g", 6: "z", 7: "x", 8: "c", 9: "v",
    11: "b", 12: "q", 13: "w", 14: "e", 15: "r", 16: "y", 17: "t",
    18: "1", 19: "2", 20: "3", 21: "4", 22: "6", 23: "5", 24: "=", 25: "9", 26: "7",
    27: "-", 28: "8", 29: "0", 30: "]", 31: "o", 32: "u", 33: "[", 34: "i", 35: "p",
    37: "l", 38: "j", 39: "'", 40: "k", 41: ";", 42: "\\", 43: ",", 44: "/",
    45: "n", 46: "m", 47: ".", 50: "`",
}


def normalize_combo(combo: str) -> str:
    """"Alt+Ctrl+R" → "ctrl+alt+r"：修饰键按固定顺序、全小写，录制和快捷键匹配都用这个写法。"""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    alias = {"control": "ctrl", "option": "alt", "command": "cmd", "win": "cmd"}
    parts = [alias.get(p, p) for p in parts]
    mods = {p for p in parts if p in MODIFIERS}
    return "+".join([*(m for m in MODIFIERS if m in mods), *(p for p in parts if p not in MODIFIERS)])


def key_to_name(key, mods=()) -> str | None:
    """pynput 的按键 → 键名：普通字符原样（区分大小写）；特殊键用名字（enter、cmd…）；拿不到就 None。

    mods 是当前按着的修饰键：macOS 上按着 Option 时按键码还原字母，alt+r 才不会变成 alt+®。
    """
    from pynput import keyboard

    if isinstance(key, keyboard.KeyCode):
        if sys.platform == "darwin" and "alt" in mods and getattr(key, "vk", None) in _MAC_VK:
            return _MAC_VK[key.vk]
        ch = key.char
        if ch is not None and len(ch) == 1 and ord(ch) < 32:  # 按住 ctrl 时给出控制字符（ctrl+v → ）
            return chr(ord(ch) + 96)
        if ch is not None:
            return ch
        if sys.platform == "win32":
            return WIN_VK.get(getattr(key, "vk", None))
        return None
    return key.name.split("_")[0]  # ctrl_l → ctrl，cmd_r → cmd


class HotkeyListener:
    """全局快捷键：自己跟踪修饰键、用 key_to_name 解析，Windows 上 Ctrl+Alt+字母 也能认。

    默认忽略程序注入的按键（自己发出的键不会误触发）；include_injected 只给自测用。
    按住不放时系统的自动重复只触发一次，松开后才能再触发。
    """

    def __init__(self, bindings: dict[str, Callable[[], None]], *, include_injected: bool = False) -> None:
        self.bindings = {normalize_combo(c): cb for c, cb in bindings.items()}
        self.include_injected = include_injected
        self._mods: set[str] = set()
        self._fired: set[str] = set()

    def on_press(self, key, injected: bool = False) -> None:
        if injected and not self.include_injected:
            return
        name = key_to_name(key, self._mods)
        if not name:
            return
        if name in MODIFIERS:
            self._mods.add(name)
            return
        combo = normalize_combo("+".join([*self._mods, name.lower()]))
        cb = self.bindings.get(combo)
        if cb and combo not in self._fired:
            self._fired.add(combo)
            cb()

    def on_release(self, key, injected: bool = False) -> None:
        if injected and not self.include_injected:
            return
        name = key_to_name(key)
        if name in MODIFIERS:
            self._mods.discard(name)
        self._fired.clear()

    def start(self):
        from pynput import keyboard

        listener = keyboard.Listener(on_press=self.on_press, on_release=self.on_release)
        listener.start()
        return listener


def listen_hotkey(combo: str, callback: Callable[[], None]) -> threading.Thread:
    return listen_hotkeys({combo: callback})


def listen_hotkeys(bindings: dict[str, Callable[[], None]], *, include_injected: bool = False):
    """一次注册多个全局快捷键。"""
    # 不用 pynput 的 GlobalHotKeys：它按字符匹配，macOS 上 Option+R 是 ®，alt+r 永远不触发
    return HotkeyListener(bindings, include_injected=include_injected).start()
