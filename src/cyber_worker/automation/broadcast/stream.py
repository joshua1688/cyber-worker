"""RTMP 推流，父进程这一侧：ingest 服务器预设、推流 URL 拼接、编码子进程（stream_worker.py）的生命周期与状态。
父进程不加载 PyAV、不解码图像：帧源的最新一帧 JPEG 原样转发。"""
from __future__ import annotations

import json
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass

from .worker import write_message

SEND_FPS = 30


@dataclass(frozen=True)
class Platform:
    id: str
    name: str
    url: str          # 预先填好的 ingest 服务器地址（那家常见的地址，可改）；空 = 自定义，用户自己贴
    key_link: str     # 平台的开播设置页：推流地址和 stream key 都在这里拿
    key_label: str    # 获取链接的文字
    icon: str = ""    # 图标库里的应用名（官方图标）；空 = 通用图标
    region: str = ""  # cn 国内 / intl 国外 / 空 = 其他（自定义）
    example: str = "" # 推流地址输入框里的示例（没有预填地址时）


# 国内在前、国外在后，组内按热度排；自定义放最后
PLATFORMS = (
    Platform("douyin", "抖音", "rtmp://push-rtmp-l1.douyincdn.com/third/",
             "https://anchor.douyin.com/", "去抖音获取", "抖音", "cn"),
    Platform("kuaishou", "快手", "rtmp://open-push.voip.yximgs.com/gifshow/",
             "https://studio.kuaishou.com/", "去快手获取", "快手", "cn"),
    Platform("channels", "视频号", "rtmp://livepush.weixin.qq.com/live/",
             "https://channels.weixin.qq.com/platform/live/liveBuild", "去视频号获取", "微信", "cn"),
    Platform("bilibili", "哔哩哔哩", "rtmp://live-push.bilivideo.com/live-bvc/",
             "https://link.bilibili.com/p/center/index#/my-room/start-live", "去 B 站获取", "哔哩哔哩", "cn"),
    Platform("xiaohongshu", "小红书", "rtmp://live-push.xhscdn.com/live/",
             "https://creator.xiaohongshu.com/", "去小红书获取", "小红书", "cn"),
    Platform("huya", "虎牙", "rtmp://al.direct.huya.com/huyalive/",
             "https://i.huya.com/", "去虎牙获取", "虎牙", "cn"),
    Platform("douyu", "斗鱼", "rtmp://sendtc3.douyu.com/live/",
             "https://mp.douyu.com/", "去斗鱼获取", "斗鱼", "cn"),
    Platform("youtube", "YouTube", "rtmp://a.rtmp.youtube.com/live2", "https://studio.youtube.com", "去 YouTube 获取",
             "YouTube", "intl"),
    Platform("twitch", "Twitch", "rtmp://live.twitch.tv/app", "https://dashboard.twitch.tv/settings/stream", "去 Twitch 获取",
             "Twitch", "intl"),
    Platform("tiktok", "TikTok", "rtmps://push-rtmp-global.tiktok.com/live/",
             "https://www.tiktok.com/live/producer", "去 TikTok 获取", "TikTok", "intl"),
    Platform("facebook", "Facebook", "rtmps://live-api-s.facebook.com:443/rtmp/", "https://www.facebook.com/live/producer",
             "去 Facebook 获取", "Facebook", "intl"),
    Platform("custom", "自定义", "", "", "", example="rtmp://example.com/live/"),
)
DEFAULT = "bilibili"


def platform(pid: str) -> Platform:
    return next((p for p in PLATFORMS if p.id == pid), next(p for p in PLATFORMS if p.id == DEFAULT))


@dataclass(frozen=True)
class Quality:
    id: str
    label: str
    height: int | None  # None = 源分辨率
    bitrate: int        # CBR 目标码率，按平台编码推荐值
    note: str = ""      # 小字里说明这一档是多少


QUALITIES = (
    Quality("smooth", "流畅", 720, 3_000_000, "720p"),
    Quality("hd", "高清", 1080, 6_000_000, "1080p"),
    Quality("source", "原画", None, 8_000_000, "按画面原本大小"),
)


def quality(qid: str) -> Quality:
    return next((q for q in QUALITIES if q.id == qid), QUALITIES[1])


def push_url(server: str, key: str) -> str:
    """推流 URL = ingest 服务器地址 + stream key（有的平台 key 以 ? 开头，直接拼接）。"""
    server, key = server.strip(), key.strip()
    if not key:
        return server
    if server.endswith("/") or key.startswith(("?", "/")):
        return server + key
    return f"{server}/{key}"


def valid_server(url: str) -> bool:
    return url.strip().startswith(("rtmp://", "rtmps://"))


class LiveStream:
    """一路 RTMP 输出。frame() → 当前帧 JPEG 或 None；version() → 帧序号（不变则不重发）。
    on_status(dict)：状态切换和每秒统计。"""

    def __init__(self, frame: Callable[[], bytes | None], version: Callable[[], object],
                 on_status: Callable[[dict], None] | None = None):
        self.frame, self.version, self.on_status = frame, version, on_status
        self._lock = threading.Lock()
        self._write = threading.Lock()   # 画面和声音两个线程写同一个管道：一条消息写完另一条才能写
        self._proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self.status: dict = {"state": "off"}

    @property
    def on(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _set(self, **kw) -> None:
        self.status = {**self.status, **kw}
        if self.on_status is not None:
            with suppress(Exception):  # 状态回调出错不影响推流
                self.on_status(dict(self.status))

    def start(self, url: str, q: Quality, keep: dict | None = None) -> None:
        """开播。keep：切换清晰度时沿用的状态（开播时间），状态显示 switching 而不是 connecting。"""
        with self._lock:
            if self.on:
                return
            stop = self._stop = threading.Event()
            proc = subprocess.Popen([sys.executable, "-m", "cyber_worker.automation.broadcast.stream_worker"],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self._proc = proc
            self.status = {"state": "switching" if keep else "connecting", "quality": q.id, **(keep or {})}
            write_message(proc.stdin, b"S", json.dumps({"url": url, "height": q.height, "bitrate": q.bitrate,
                                                         "fps": SEND_FPS}).encode())
        self._set()
        threading.Thread(target=self._read, args=(proc, stop), daemon=True, name="stream-out").start()
        threading.Thread(target=self._pump, args=(proc, stop), daemon=True, name="stream-frames").start()

    def _pump(self, proc: subprocess.Popen, stop: threading.Event) -> None:
        seen = object()
        while not stop.wait(1 / SEND_FPS):
            v = self.version()
            if v == seen:
                continue
            data = self.frame()
            if data is None:
                continue
            seen = v
            try:
                with self._write:
                    write_message(proc.stdin, b"F", data)
            except (BrokenPipeError, OSError, ValueError):
                return

    def audio(self, at: float, pcm) -> None:
        """一段声音（声音总线的订阅者）：at = 第一个采样的时刻（time.monotonic），pcm = int16 (采样数, 2)，48 kHz。
        没在播就丢掉。"""
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            with self._write:
                write_message(proc.stdin, b"A", struct.pack(">d", at) + pcm.astype("<i2", copy=False).tobytes())
        except (BrokenPipeError, OSError, ValueError):
            pass

    def _read(self, proc: subprocess.Popen, stop: threading.Event) -> None:
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            with self._lock:
                current = self._proc is proc
            if not current:
                continue  # 已经被换掉的旧子进程（切换清晰度）：它的状态不再算数
            if msg.get("state") == "live" and self.status.get("state") != "live" and not self.status.get("started"):
                msg["started"] = time.time()
            self._set(**msg)
        proc.wait()
        stop.set()
        with self._lock:
            current = self._proc is proc
            if current:
                self._proc = None
        if current and self.status.get("state") != "failed":
            self._set(state="off")

    @staticmethod
    def _quit(proc: subprocess.Popen, wait: float, lock: threading.Lock) -> None:
        try:
            with lock:
                write_message(proc.stdin, b"Q", b"")
            proc.stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            pass
        try:
            proc.wait(wait)
        except subprocess.TimeoutExpired:
            proc.kill()

    def stop(self, wait: float = 5) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        self._stop.set()
        if proc is None:
            return
        self._quit(proc, wait, self._write)
        self.status = {"state": "off"}
        self._set()

    def switch(self, url: str, q: Quality) -> None:
        """直播中换清晰度 / 推流设置：编码器的分辨率和码率不能中途改，按新设置重新连一次（断一两秒），开播时间接着算。"""
        with self._lock:
            proc, self._proc = self._proc, None
            keep = {"started": self.status["started"]} if self.status.get("started") else {"started": time.time()}
        if proc is None:
            return
        self._stop.set()
        self._quit(proc, 5, self._write)
        self.start(url, q, keep=keep)

def to_dict(p: Platform) -> dict:
    return asdict(p)
