"""RTMP 编码子进程：收父进程转来的 JPEG 帧，按恒定帧率（CFR）编码成 H.264 CBR、FLV 封装，推到 ingest 服务器；
断线按指数退避（exponential backoff）重连。
帧统一 letterbox 到固定的 16:9 画布（各 worker 的显示器宽高比不同，编码器分辨率不能中途改变），再叠加水印。
声音轨一直在（没有声音时是静音，很多平台不收没有声音轨的推流）：各声源按时间戳混音（audio.AudioMix），AAC 编码。
PyAV 与父进程隔离（原因同 worker.py）。

stdin：S 开始 JSON {url, height, bitrate, fps}；F 一帧 JPEG；A 一段声音（8 字节大端 double 时间戳 + int16 交错立体声
48 kHz，同 worker.py）；Q 退出（消息帧格式同 worker.py）。
stdout 每行一个 JSON：{"state": "connecting" | "live" | "reconnecting" | "failed", ...}；
直播中每秒一行 {"state": "live", "bitrate": kbps, "dropped": n, "uptime": 秒}。
"""
from __future__ import annotations

import io
import json
import struct
import sys
import threading
import time
from contextlib import suppress

import numpy as np

from .worker import read_message

BACKOFF = (1, 2, 4, 8, 16, 30)   # 重连退避间隔（秒）
START_TRIES = 3                  # 首次连接的尝试次数，全失败则判定 failed（多半是 stream key 错误或直播间未开播）
CONNECT_TIMEOUT = 8
STATS_GAP = 1.0
STABLE = 10.0                    # 连上后稳定推这么久，重连退避才从头算


def _say(**kw) -> None:
    print(json.dumps(kw, ensure_ascii=False), flush=True)


def canvas_size(src_h: int | None, height: int | None) -> tuple[int, int]:
    """16:9 输出画布：按预设高度；原画档按源高度（偶数，至少 360）。"""
    h = height or max(360, min(2160, src_h or 1080))
    h -= h % 2
    w = round(h * 16 / 9)
    return w - w % 2, h


def fit(rgb: np.ndarray, w: int, h: int) -> np.ndarray:
    """等比缩放进 w×h，四周补黑边（letterbox）。"""
    from PIL import Image
    sh, sw = rgb.shape[:2]
    k = min(w / sw, h / sh)
    nw, nh = max(2, round(sw * k)), max(2, round(sh * k))
    im = Image.fromarray(rgb[..., :3]).resize((nw, nh), Image.BILINEAR) if (nw, nh) != (sw, sh) else Image.fromarray(rgb[..., :3])
    out = np.zeros((h, w, 3), np.uint8)
    x0, y0 = (w - nw) // 2, (h - nh) // 2
    out[y0:y0 + nh, x0:x0 + nw] = np.asarray(im)
    return out


def plain_error(err: Exception) -> str:
    """给用户看的一句话；原始报错（地址、错误码）不进界面。"""
    low = str(err).lower()
    if "refused" in low or "timed out" in low or "timeout" in low or "resolve" in low or "network" in low:
        return "连不上直播平台：看看网络，再看看推流码对不对、直播间开了没有"
    if "broken pipe" in low or "reset" in low or "end of file" in low or "errno 32" in low or "errno 54" in low:
        return "直播平台断开了连接，正在重新连"
    return "推流出了点问题，正在重新连"


class Latest:
    """最新帧邮箱（latest-frame mailbox）：stdin 读线程覆盖写入 JPEG，准备线程取最新的一帧解码、缩放、加水印放进
    picture，编码循环按恒定帧率取 picture。三者互不等待：准备跟不上就丢掉过期帧，编码照样按时出帧。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.data: bytes | None = None
        self.n = 0
        self.picture: np.ndarray | None = None
        self.config: dict | None = None
        self.quit = threading.Event()
        self.arrived = threading.Event()
        self.sound: list[tuple[float, np.ndarray]] = []   # 收到、还没混进时间线的声音块

    def take_sound(self) -> list[tuple[float, np.ndarray]]:
        with self.lock:
            out, self.sound = self.sound, []
        return out

    def reader(self, stdin) -> None:
        while (msg := read_message(stdin)) is not None:
            kind, body = msg
            if kind == b"S":
                self.config = json.loads(body)
            elif kind == b"F":
                with self.lock:
                    self.data, self.n = body, self.n + 1
                self.arrived.set()
            elif kind == b"A" and len(body) > 8:
                at = struct.unpack(">d", body[:8])[0]
                pcm = np.frombuffer(body[8:], np.int16).reshape(-1, 2)
                with self.lock:
                    self.sound.append((at, pcm))
                    del self.sound[:-200]              # 编码卡住时不无限堆积
            elif kind == b"Q":
                break
        self.quit.set()
        self.arrived.set()

    def preparer(self, w: int, h: int) -> None:
        from .watermark import apply as watermark
        seen = -1
        while not self.quit.is_set():
            self.arrived.wait(0.5)
            self.arrived.clear()
            with self.lock:
                data, n = self.data, self.n
            if data is None or n == seen:
                continue
            seen = n
            try:
                self.picture = prepare(data, w, h, watermark)
            except OSError:
                pass  # 坏帧：接着用上一帧


def prepare(data: bytes, w: int, h: int, watermark) -> np.ndarray:
    """JPEG → 编码用的画面：先加水印（贴在画面本身的角上，不落在黑边上），比例和画布一样时不缩放
    （编码器里 swscale 缩放，快得多），不一样时 letterbox。"""
    from PIL import Image
    rgb = watermark(np.array(Image.open(io.BytesIO(data)).convert("RGB")))
    sh, sw = rgb.shape[:2]
    if abs(sw / sh - w / h) > 0.01:
        rgb = fit(rgb, w, h)
    return rgb


def main() -> int:
    from PIL import Image

    from .audio import AudioMix
    from .encoder import VideoSpec, VideoWriter
    from .watermark import apply as watermark
    box = Latest()
    threading.Thread(target=box.reader, args=(sys.stdin.buffer,), daemon=True).start()
    while box.config is None and not box.quit.wait(0.05):
        pass
    if box.config is None:
        return 0
    cfg = box.config
    fps = int(cfg.get("fps", 30))
    first = None
    deadline = time.monotonic() + 3  # 等首帧确定画布尺寸；没有首帧就先推黑屏（slate）
    while first is None and time.monotonic() < deadline and not box.quit.is_set():
        with box.lock:
            first = box.data
        time.sleep(0.05)
    src_h = np.asarray(Image.open(io.BytesIO(first))).shape[0] if first else None
    w, h = canvas_size(src_h, cfg.get("height"))
    spec = VideoSpec(w, h, fps=fps, bitrate=int(cfg.get("bitrate", 6_000_000)), cbr=True)
    blank = watermark(np.zeros((h, w, 3), np.uint8))
    threading.Thread(target=box.preparer, args=(w, h), daemon=True).start()
    tries, ever, writer = 0, False, None
    while not box.quit.is_set():
        _say(state="reconnecting" if ever else "connecting")
        try:
            writer = VideoWriter(cfg["url"], spec, timeout=CONNECT_TIMEOUT, audio=True)
        except Exception as err:  # noqa: BLE001
            tries += 1
            if not ever and tries >= START_TRIES:
                _say(state="failed", error=plain_error(err))
                return 1
            _say(state="reconnecting" if ever else "connecting", error=plain_error(err))
            box.quit.wait(BACKOFF[min(tries - 1, len(BACKOFF) - 1)])
            continue
        ever = True
        t0 = time.monotonic()
        mix = AudioMix(t0)
        box.take_sound()                       # 断线期间攒下的声音不要了
        last_stats, last_bytes, dropped = t0, 0, 0
        _say(state="live", bitrate=0, dropped=0, uptime=0, error="")
        try:
            while not box.quit.is_set():
                picture = box.picture
                writer.write(picture if picture is not None else blank)
                now = time.monotonic()
                for at, pcm in box.take_sound():
                    mix.add(at, pcm)
                writer.write_audio(mix.take(now))
                due = t0 + writer.frames / fps
                if now - due > 1 / fps:   # 编码落后：PTS 前移，跳过的帧计为丢帧
                    skip = int((now - due) * fps)
                    writer.frames += skip
                    dropped += skip
                elif due > now:
                    time.sleep(due - now)
                if tries and now - t0 >= STABLE:
                    tries = 0     # 稳定推了一阵才算恢复：连上就断的情况退避照样变长
                if now - last_stats >= STATS_GAP:
                    kbps = round((writer.bytes - last_bytes) * 8 / 1000 / (now - last_stats))
                    _say(state="live", bitrate=kbps, dropped=dropped, uptime=round(now - t0))
                    last_stats, last_bytes = now, writer.bytes
        except Exception as err:  # noqa: BLE001 —— 断线：关闭后重连
            _say(state="reconnecting", error=plain_error(err), bitrate=0)
            tries += 1
        finally:
            with suppress(Exception):  # 断线后关闭本来就可能出错
                writer.close()
            writer = None
        if not box.quit.is_set():
            box.quit.wait(BACKOFF[min(max(tries - 1, 0), len(BACKOFF) - 1)])
    return 0


if __name__ == "__main__":
    sys.exit(main())
