"""录像子进程：从 stdin 收帧（JPEG 原样转来，不在父进程解码）和回合指令，编码成每局一个文件。
与父进程隔离 PyAV（studio 进程里有 OpenCV，两者自带的 FFmpeg 设备库在 macOS 上类名冲突）；这里不用 OpenCV。

消息帧：1 字节类型 + 4 字节大端长度 + 载荷。
  S  开始一局：JSON {root, game, round, title, fps, height, bitrate, max_bytes, watermark}（round 为 null = 不分局）
  F  一帧：8 字节大端 double 时间戳（秒，单调时钟）+ JPEG / PNG 字节
  A  一段声音：8 字节大端 double 时间戳（这段第一个采样，单调时钟）+ int16 交错立体声 48 kHz
  C  光标：JSON（broadcast.cursor.CursorTrack.tick 的状态，null = 不画），之后的帧都照它画
  M  标记：JSON {kind, text}
  E  结束这一局：JSON {score, reason}
  D  丢掉这一局：已写的文件删掉
  Q  退出
stdout 每行一个 JSON：{"saved": 路径} / {"error": 文字}。
"""
from __future__ import annotations

import io
import json
import struct
import sys
from pathlib import Path

import numpy as np


def read_message(stream) -> tuple[bytes, bytes] | None:
    head = stream.read(5)
    if len(head) < 5:
        return None
    kind, size = head[:1], struct.unpack(">I", head[1:])[0]
    return kind, stream.read(size)


def write_message(stream, kind: bytes, payload: bytes) -> None:
    stream.write(kind + struct.pack(">I", len(payload)) + payload)
    stream.flush()


def _decode(data: bytes) -> np.ndarray:
    from PIL import Image
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))


def _say(**kw) -> None:
    print(json.dumps(kw, ensure_ascii=False), flush=True)


def main() -> int:
    from .encoder import VideoSpec
    from .recorder import RoundRecorder
    from .retention import prune
    stdin = sys.stdin.buffer
    rec: RoundRecorder | None = None
    cfg: dict = {}
    clock = {"t": 0.0}
    cursor: dict | None = None
    while (msg := read_message(stdin)) is not None:
        kind, body = msg
        try:
            if kind == b"S":
                if rec is not None and rec.recording and (p := rec.end()) is not None:
                    _say(saved=str(p))
                cfg = json.loads(body)
                rec = None
            elif kind == b"F":
                clock["t"] = struct.unpack(">d", body[:8])[0]
                rgb = _decode(body[8:])
                if rec is None and cfg:
                    h, w = rgb.shape[:2]
                    k = min(1.0, int(cfg.get("height", 1080)) / h)
                    spec = VideoSpec(round(w * k), round(h * k), fps=int(cfg.get("fps", 30)),
                                     bitrate=int(cfg.get("bitrate", 8_000_000)))
                    overlay = None
                    if cfg.get("watermark", True):
                        from .watermark import apply as overlay
                    rec = RoundRecorder(Path(cfg["root"]), spec, clock=lambda: clock["t"], overlay=overlay,
                                        audio=bool(cfg.get("audio", True)))
                    rnd = cfg.get("round")
                    rec.start(cfg["game"], int(rnd) if rnd is not None else None, str(cfg.get("title") or ""))
                if rec is not None and rec.recording:
                    rec.push(rgb, cursor)
            elif kind == b"C":
                cursor = json.loads(body) if body else None
            elif kind == b"A" and rec is not None and rec.recording:
                at = struct.unpack(">d", body[:8])[0]
                rec.push_audio(at, np.frombuffer(body[8:], np.int16).reshape(-1, 2))
            elif kind == b"M" and rec is not None:
                m = json.loads(body)
                rec.mark(m.get("kind", ""), m.get("text", ""), int(m.get("n") or 0))
            elif kind == b"E":
                e = json.loads(body) if body else {}
                title = str(e.get("title") or "")  # 做完才定的录像名
                if rec is not None and rec.recording and (p := rec.end(e.get("score"), e.get("reason"), title)) is not None:
                    _say(saved=str(p))
                    prune(Path(cfg["root"]), int(cfg.get("max_bytes", 10 << 30)))
                rec, cfg = None, {}
            elif kind == b"D":
                if rec is not None:
                    rec.discard()
                rec, cfg = None, {}
            elif kind == b"Q":
                break
        except Exception as err:  # noqa: BLE001 —— 一局出错不影响下一局；告诉父进程
            _say(error=f"{type(err).__name__}: {err}")
            rec = None
    if rec is not None and rec.recording and (p := rec.end(reason="停掉了")) is not None:
        _say(saved=str(p))
    return 0


if __name__ == "__main__":
    sys.exit(main())
