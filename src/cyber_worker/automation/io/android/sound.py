"""直接从手机 / 平板抓声音（remote audio capture）：在设备上起一个只传声音的 scrcpy 服务，拿没压缩的 PCM。

不用开投屏窗口，也不用电脑的录音权限，哪个系统的电脑都一样。抓的时候设备自己的喇叭不响（声音转过来了），
停了就恢复。安卓 11 起才行。抓到的大小跟着设备的媒体音量，所以抓的这一会儿把音量调到够听清，停之前调回去。
接口和 mac_audio.AppAudioTap 一样：start() 成功返回 True，error 说为什么不行；on_audio(at, pcm int16 (n, 2) 48 kHz)。
"""
from __future__ import annotations

import contextlib
import random
import socket
import subprocess
import threading
import time
from collections.abc import Callable

import numpy as np

from cyber_worker.automation.io.android.adb import Adb, AdbError, find_adb
from cyber_worker.automation.io.android.touch import CONNECT_GAP, CONNECT_TRIES, server_jar
from cyber_worker.automation.io.android.volume import media_volume, set_media

REMOTE_JAR = "/data/local/tmp/cw-sound.jar"  # 和控制通道分开放：那一份正在用时不能覆盖
RATE = 48_000
FRAME = 4               # 一个采样：两个声道各 16 位
CLEAR_VOLUME = 0.7      # 抓的时候媒体音量至少到最大的这么多：太小认不清说的什么
READ = 1 << 14
FIRST_WAIT = 4.0        # 秒：服务起来后多久还没有数据算没抓到（安静的时候传的也是数据，一串 0）


class DeviceAudioTap:
    def __init__(self, serial: str, on_audio: Callable[[float, np.ndarray], None]) -> None:
        self.serial, self.on_audio = serial, on_audio
        self.error = ""
        self._adb: Adb | None = None
        self._sock: socket.socket | None = None
        self._server: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._port = 0
        self._flowing = threading.Event()
        self._before: int | None = None  # 抓之前的媒体音量（调过才有）

    def start(self) -> bool:
        exe, found = find_adb(), server_jar()
        if exe is None or found is None:
            self.error = "没装「移动设备」组件：到 设置 › 功能组件 里下载"
            return False
        self._adb = Adb(exe, self.serial)
        try:
            self._sock = self._connect(self._adb, *found)
        except (AdbError, OSError, subprocess.SubprocessError) as e:
            self.error = f"抓不到设备的声音：{e}"
        if self._sock is None:
            self.error = self.error or "抓不到设备的声音（要安卓 11 以上）"
            self.stop()
            return False
        self._thread = threading.Thread(target=self._pump, args=(self._sock,), daemon=True, name="device-sound")
        self._thread.start()
        if not self._flowing.wait(FIRST_WAIT):
            self.error = "设备没把声音传过来"
            self.stop()
            return False
        self._louder(self._adb)  # 声音已经转过来了才调：设备每种输出各记各的音量，早了调到的是它自己的喇叭
        return True

    def _connect(self, adb: Adb, jar, version: str) -> socket.socket | None:
        scid = f"{random.randrange(1, 0x7FFFFFFF):08x}"
        adb.push(jar, REMOTE_JAR)
        lines = adb.run("forward", "tcp:0", f"localabstract:scrcpy_{scid}").split()
        if not lines or not lines[-1].isdigit():
            return None
        self._port = int(lines[-1])
        self._server = subprocess.Popen(
            [str(adb.exe), "-s", adb.serial, "shell", f"CLASSPATH={REMOTE_JAR}", "app_process", "/",
             "com.genymobile.scrcpy.Server", version, f"scid={scid}", "log_level=warn", "video=false", "audio=true",
             "control=false", "audio_codec=raw", "tunnel_forward=true", "cleanup=false", "raw_stream=true",
             "send_dummy_byte=true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(CONNECT_TRIES):
            time.sleep(CONNECT_GAP)
            with contextlib.suppress(OSError):
                sock = socket.create_connection(("127.0.0.1", self._port), timeout=2)
                if sock.recv(1):  # 服务起来了才回这一个字节
                    sock.settimeout(None)
                    return sock
                sock.close()
        return None

    def _louder(self, adb: Adb) -> None:
        now = media_volume(adb)
        if now is not None and now[0] < (want := round(now[2] * CLEAR_VOLUME)):
            self._before = now[0]
            set_media(adb, want)

    def _pump(self, sock: socket.socket) -> None:
        left = b""
        with contextlib.suppress(OSError):
            while data := sock.recv(READ):
                self._flowing.set()
                data = left + data
                whole = len(data) // FRAME * FRAME
                left = data[whole:]
                pcm = np.frombuffer(data[:whole], "<i2").reshape(-1, 2)
                self.on_audio(time.monotonic() - len(pcm) / RATE, pcm)

    def stop(self) -> None:
        if self._adb is not None and self._before is not None:  # 先调回音量再放开声音：不会突然大声响一下
            set_media(self._adb, self._before)
            self._before = None
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.shutdown(socket.SHUT_RDWR)
            self._sock.close()
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        if self._server is not None:
            self._server.terminate()
            self._server = None
        if self._port and self._adb is not None:
            with contextlib.suppress(AdbError, OSError, subprocess.SubprocessError):
                self._adb.run("forward", "--remove", f"tcp:{self._port}", check=False)
            self._port = 0
