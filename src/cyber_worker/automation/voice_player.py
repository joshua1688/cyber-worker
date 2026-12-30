"""放聊天里的语音、同时录下来：窗口在手机 / 平板上的，手指点一下，声音直接从设备拿（设备不外放）；
在电脑上的，后台点一下，只录不放（program_audio）；这条路用不了时才会从喇叭放出来，要用户先同意，见 silent。
只管点和录；哪几条要听、点哪里由调用的人定，转成文字交给语音识别。
"""
from __future__ import annotations

import random
import sys
import time
from collections.abc import Callable

from cyber_worker.automation import program_audio
from cyber_worker.automation.act import human
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.listen import Heard, ListenError, record_each

_RNG = random.Random()
Rect = tuple[float, float, float, float]  # 窗口里的位置（点）


def silent(geo: WindowGeometry) -> bool:
    """放的时候旁边的人听不到吗：设备上的听不到；电脑上的能只录不放就听不到。"""
    return bool(geo.device) or program_audio.can_mute()


def _device(geo: WindowGeometry) -> tuple[Callable, Callable[[float, float], None]]:
    from cyber_worker.automation.io.android import touch
    from cyber_worker.automation.io.android.sound import DeviceAudioTap

    def tap(on_audio):
        got = DeviceAudioTap(geo.device, on_audio)
        if not got.start():
            raise ListenError(got.error)
        return got

    def press(x: float, y: float) -> None:
        size = (round(geo.width * geo.scale), round(geo.height * geo.scale))
        try:
            channel = touch.shared(geo.device)
            channel.touch(touch.DOWN, x * geo.scale, y * geo.scale, size, pressure=0.6)
            time.sleep(human.press_dwell(_RNG))
            channel.touch(touch.UP, x * geo.scale, y * geo.scale, size)
        except touch.TouchError as e:
            raise ListenError(str(e)) from e
    return tap, press


def _mac(geo: WindowGeometry, aloud: bool) -> tuple[Callable, Callable[[float, float], None]]:
    import Quartz

    from cyber_worker.automation.io.mac_post import Gesture
    pid = program_audio.owner_pid(geo.handle)
    if not pid:
        raise ListenError("找不到这个聊天窗口是哪个程序的")

    def tap(on_audio):
        return program_audio.start(pid, on_audio, aloud)

    def press(x: float, y: float) -> None:
        at = (geo.x + x, geo.y + y)
        hand = Gesture(pid, int(geo.handle or 0), (geo.x, geo.y))
        hand.focus()
        hand.prime(at)
        time.sleep(human.settle(_RNG))
        hand.send(Quartz.kCGEventLeftMouseDown, at, state=1)
        time.sleep(human.press_dwell(_RNG))
        hand.send(Quartz.kCGEventLeftMouseUp, at, state=1)
    return tap, press


def play(geo: WindowGeometry, notes: list[tuple[Rect, float]], check: Callable[[], None] = lambda: None,
         aloud: bool = False) -> list[Heard]:
    """notes：每条语音的位置和秒数，从上到下。返回每条的声音；放不了、录不了抛 ListenError，说清楚原因。
    aloud：用户同意过从电脑喇叭放出来。"""
    if not geo.device and sys.platform != "darwin":
        raise ListenError("这台电脑上还录不了程序的声音（只做了 macOS）")
    tap, press = _device(geo) if geo.device else _mac(geo, aloud)

    def on(rect: Rect) -> Callable[[], None]:
        return lambda: press(*human.aim(rect, _RNG))
    return record_each(tap, [(on(rect), seconds) for rect, seconds in notes], check=check)
