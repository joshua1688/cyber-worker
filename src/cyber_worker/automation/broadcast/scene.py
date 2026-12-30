"""直播场景源的共享与引用计数（scene feed）：录像和推流谁要用谁 acquire，没人用了就关掉虚拟屏和场景窗口。
场景源由平台实现（macOS：automation/io/mac_scene.MacSceneSource），这里只依赖 start() / frame() / frame_at() / stop()。
场景源起不来（不是 macOS、场景窗口还没编好、没有录屏权限）时 ready 为 False，调用方退回各自原来的帧源。"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

LINGER = 5.0  # 最后一个使用者走了以后再留几秒：一局接一局时不来回开关虚拟屏


class SceneFeed:
    def __init__(self, factory: Callable[[], object] | None):
        self._factory = factory
        self._lock = threading.Lock()
        self._source = None
        self._users = 0
        self._starting: threading.Event | None = None
        self._release_at = 0.0
        self.error = ""

    @property
    def ready(self) -> bool:
        return self._source is not None

    def frame(self) -> bytes | None:
        src = self._source
        return src.frame() if src is not None else None

    def frame_at(self) -> float:
        src = self._source
        return src.frame_at() if src is not None else 0.0

    def acquire(self, wait: float = 15.0) -> bool:
        """要用场景：没开就开（最多等 wait 秒）。返回场景是否可用；不可用时也算一个使用者，release 照常调用。"""
        if self._factory is None:
            return False
        with self._lock:
            self._users += 1
            if self._source is not None:
                return True
            starting = self._starting
            if starting is None:
                starting = self._starting = threading.Event()
                threading.Thread(target=self._start, args=(starting,), daemon=True, name="scene-start").start()
        starting.wait(wait)
        return self._source is not None

    def _start(self, done: threading.Event) -> None:
        src = None
        try:
            src = self._factory()
            if not src.start():
                src = None
                self.error = "场景窗口还没准备好"
        except Exception as e:  # noqa: BLE001 —— 起不来就退回原来的帧源
            self.error = f"{type(e).__name__}: {e}"
            if src is not None:
                src.stop()
            src = None
        with self._lock:
            self._starting = None
            if src is not None and self._users > 0:
                self._source = src
                src = None
        if src is not None:
            src.stop()  # 开好的时候已经没人要了
        done.set()

    def release(self) -> None:
        with self._lock:
            self._users = max(0, self._users - 1)
            if self._users:
                return
            self._release_at = at = time.monotonic()
        threading.Timer(LINGER, self._maybe_stop, args=(at,)).start()

    def _maybe_stop(self, at: float) -> None:
        with self._lock:
            if self._users or self._release_at != at:
                return
            src, self._source = self._source, None
        if src is not None:
            src.stop()

    def close(self) -> None:
        with self._lock:
            self._users = 0
            src, self._source = self._source, None
        if src is not None:
            src.stop()
