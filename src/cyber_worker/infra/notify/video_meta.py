"""发视频前的准备：时长、宽高（先读 mp4 自己的 mvhd / tkhd，读不到再看视频文件夹里的 info.json / edit.json）、
缩略图（同名 .jpg 或 cover.jpg 缩小），
以及把 mp4 的 moov 挪到 mdat 前面（faststart，同 qt-faststart：只挪位置、改块偏移，不重新编码），
平台才能读出时长、生成预览、边下边播。"""
from __future__ import annotations

import io
import json
import struct
from pathlib import Path

THUMB_SIDE = 320       # Telegram 缩略图：最长边不超过 320
THUMB_BYTES = 200_000  # 不超过 200 KB
CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}  # 往下找块偏移表（stco / co64）要进的几层


def meta(video: str, data: bytes | None = None) -> dict:
    """{duration, width, height}：先读 mp4 文件头（data 给了就不再读文件），缺的再看下载时记下的 info.json、
    剪好的视频的 edit.json；都没有的就不带。"""
    folder = Path(video).parent
    if data is None:
        try:
            data = Path(video).read_bytes()
        except OSError:
            data = b""
    out: dict = mp4_meta(data)
    for name in ("info.json", "edit.json"):
        try:
            d = json.loads((folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        sec = d.get("seconds") or d.get("kept") or 0
        if sec and "duration" not in out:
            out["duration"] = round(float(sec))
        for k in ("width", "height"):
            if d.get(k) and k not in out:
                out[k] = int(d[k])
    return out


def seconds(video: str) -> float | None:
    """mp4 自己记的精确时长（秒，带小数）；读不到 None。meta 里的 duration 是给平台的整秒（四舍五入过）。"""
    try:
        data = Path(video).read_bytes()
    except OSError:
        return None
    return mp4_meta(data, exact=True).get("duration") or None


def mp4_meta(data: bytes, exact: bool = False) -> dict:
    """mp4 自己记的时长（moov/mvhd）和画面宽高（视频轨的 tkhd）；不是 mp4 或读不到的项不带。
    时长默认四舍五入成整秒（平台要整数），exact 时带小数。"""
    out: dict = {}
    whole = (lambda x: x) if exact else round
    moov = next(((at, head, size) for kind, at, head, size in _atoms(data) if kind == b"moov"), None)
    if moov is None:
        return out
    at, head, size = moov
    for kind, a, h, s in _atoms(data, at + head, at + size):
        try:
            if kind == b"mvhd" and "duration" not in out:
                body = a + h
                if data[body] == 1:
                    scale, length = struct.unpack(">IQ", data[body + 20:body + 32])
                else:
                    scale, length = struct.unpack(">II", data[body + 12:body + 20])
                if scale and length and length not in (0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                    out["duration"] = whole(length / scale)
            elif kind == b"trak" and "width" not in out:
                out.update(_video_size(data, a + h, a + s))
        except (struct.error, IndexError):
            continue
    if "duration" not in out:  # 分片 mp4（我们自己的编码器就这么写）：mvhd 里是 0，时长在各个 moof 里
        try:
            seconds = _fragmented_seconds(data, at + head, at + size)
        except (struct.error, IndexError):
            seconds = 0.0
        if seconds > 0:
            out["duration"] = whole(seconds)
    return out


def _fragmented_seconds(data: bytes, moov_start: int, moov_end: int) -> float:
    """分片 mp4 的总时长：每条轨 tfdt（起点）+ trun 里每个样本的时长，取最晚结束的那条轨；
    时间单位用该轨 mdhd 的 timescale，样本没写时长就用 tfhd / trex 的默认值。"""
    scales: dict[int, int] = {}
    defaults: dict[int, int] = {}
    for kind, a, h, s in _atoms(data, moov_start, moov_end):
        if kind == b"trak":
            track, scale = 0, 0
            for k, x, hh, _ in _walk(data, a + h, a + s):
                body = x + hh
                if k == b"tkhd":
                    track = struct.unpack(">I", data[body + (20 if data[body] == 1 else 12):][:4])[0]
                elif k == b"mdhd":
                    scale = struct.unpack(">I", data[body + (20 if data[body] == 1 else 12):][:4])[0]
            if track and scale:
                scales[track] = scale
        elif kind == b"mvex":
            for k, x, hh, _ in _atoms(data, a + h, a + s):
                if k == b"trex":
                    track, dur = struct.unpack(">I4xI", data[x + hh + 4:x + hh + 16])
                    defaults[track] = dur
    ends: dict[int, int] = {}
    for kind, a, h, s in _atoms(data):
        if kind != b"moof":
            continue
        for k, x, hh, ss in _atoms(data, a + h, a + s):
            if k == b"traf":
                track, end = _fragment_end(data, x + hh, x + ss, defaults)
                if track:
                    ends[track] = max(ends.get(track, 0), end)
    return max((end / scales[t] for t, end in ends.items() if scales.get(t)), default=0.0)


def _walk(data: bytes, start: int, end: int):
    """trak 里往下找 tkhd / mdhd：进 mdia 一层。"""
    for kind, a, h, s in _atoms(data, start, end):
        yield kind, a, h, s
        if kind == b"mdia":
            yield from _atoms(data, a + h, a + s)


def _fragment_end(data: bytes, start: int, end: int, defaults: dict[int, int]) -> tuple[int, int]:
    """一个 traf：(轨号, 这一片结束的时刻)。"""
    track, base, total, default = 0, 0, 0, 0
    for kind, a, h, _ in _atoms(data, start, end):
        body = a + h
        flags = int.from_bytes(data[body + 1:body + 4], "big")
        if kind == b"tfhd":
            track = struct.unpack(">I", data[body + 4:body + 8])[0]
            at = body + 8 + (8 if flags & 0x01 else 0) + (4 if flags & 0x02 else 0)
            default = struct.unpack(">I", data[at:at + 4])[0] if flags & 0x08 else defaults.get(track, 0)
        elif kind == b"tfdt":
            base = struct.unpack(">Q", data[body + 4:body + 12])[0] if data[body] == 1 \
                else struct.unpack(">I", data[body + 4:body + 8])[0]
        elif kind == b"trun":
            count = struct.unpack(">I", data[body + 4:body + 8])[0]
            at = body + 8 + (4 if flags & 0x01 else 0) + (4 if flags & 0x04 else 0)
            if flags & 0x100:
                step = 4 * bin(flags & 0xF00).count("1")
                total += sum(struct.unpack(">I", data[at + i * step:at + i * step + 4])[0] for i in range(count))
            else:
                total += count * default
    return track, base + total


def _video_size(data: bytes, start: int, end: int) -> dict:
    """一条 trak：是视频轨（hdlr = vide）就回 tkhd 里的宽高（16.16 定点数的整数部分），否则空。"""
    size: dict = {}
    video = False
    for kind, a, h, s in _atoms(data, start, end):
        if kind == b"tkhd":
            w, ht = struct.unpack(">II", data[a + s - 8:a + s])
            if w >> 16 and ht >> 16:
                size = {"width": w >> 16, "height": ht >> 16}
        elif kind == b"mdia":
            video = any(k == b"hdlr" and data[x + hh + 8:x + hh + 12] == b"vide"
                        for k, x, hh, _ in _atoms(data, a + h, a + s))
    return size if video else {}


def thumbnail(video: str) -> bytes | None:
    """视频旁边同名的 .jpg（切出来的每段各有一张），没有就用文件夹里的 cover.jpg → 平台要的小缩略图（JPEG）；
    没有封面或做不了回 None。"""
    own = Path(video).with_suffix(".jpg")
    cover = own if own.is_file() else Path(video).with_name("cover.jpg")
    if not cover.is_file():
        return None
    try:
        from PIL import Image
        im = Image.open(cover).convert("RGB")
        im.thumbnail((THUMB_SIDE, THUMB_SIDE))
        for quality in (85, 70, 55, 40):
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=quality)
            if buf.tell() <= THUMB_BYTES:
                return buf.getvalue()
    except (OSError, ValueError, ImportError):
        return None
    return None


def _atoms(data: bytes, start: int = 0, end: int | None = None):
    """一层里的块：(类型, 起点, 头长, 总长)。"""
    end = len(data) if end is None else end
    at = start
    while at + 8 <= end:
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        head = 8
        if size == 1:
            size, head = struct.unpack(">Q", data[at + 8:at + 16])[0], 16
        elif size == 0:
            size = end - at
        if size < head or at + size > end:
            return
        yield kind, at, head, size
        at += size


def _shift(moov: bytearray, start: int, end: int, by: int) -> bool:
    """moov 里所有块偏移（stco 32 位 / co64 64 位）加上 by；32 位放不下回 False。"""
    for kind, at, head, size in list(_atoms(bytes(moov), start, end)):
        if kind in CONTAINERS:
            if not _shift(moov, at + head, at + size, by):
                return False
        elif kind in (b"stco", b"co64"):
            body = at + head + 4  # version + flags
            n = struct.unpack(">I", moov[body:body + 4])[0]
            wide = kind == b"co64"
            step, fmt = (8, ">Q") if wide else (4, ">I")
            for i in range(n):
                p = body + 4 + i * step
                v = struct.unpack(fmt, moov[p:p + step])[0] + by
                if not wide and v > 0xFFFFFFFF:
                    return False
                moov[p:p + step] = struct.pack(fmt, v)
    return True


def faststart(data: bytes) -> bytes:
    """mp4 的 moov 在 mdat 后面：挪到前面（ftyp 之后），回新的字节；本来就在前面、不是 mp4、改不了都回原样。"""
    top = list(_atoms(data))
    kinds = [k for k, *_ in top]
    if b"moov" not in kinds or b"mdat" not in kinds or kinds.index(b"moov") < kinds.index(b"mdat"):
        return data
    _, at, _, size = top[kinds.index(b"moov")]
    moov = bytearray(data[at:at + size])
    if not _shift(moov, 8, len(moov), size):
        return data
    out = bytearray() if b"ftyp" in kinds else bytearray(moov)
    for kind, a, _, s in top:
        if kind == b"moov":
            continue
        out += data[a:a + s]
        if kind == b"ftyp":
            out += moov
    return bytes(out)
