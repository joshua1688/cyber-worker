"""read_file、convert_files 按文件种类分开的几件事：录音听成字、压缩包列里面有什么、图上的二维码、能不能做成要的那种。"""
from __future__ import annotations

from pathlib import Path

from cyber_worker.automation import archives, file_convert
from cyber_worker.automation.media import sound_file
from cyber_worker.automation.media.video_brief import audio_of
from cyber_worker.automation.vision import qr
from cyber_worker.automation.vision.grid_image import clock
from cyber_worker.engine import planner
from cyber_worker.engine.units import file_size

SHOWN_MAX = 200   # 压缩包里最多列多少个文件
RATE = 16_000     # 听写用的采样率
SOUND = (*sound_file.AUDIO, *sound_file.VIDEO)


def cannot_make(p: Path, name: str) -> str:
    """这个文件做不成要的那种：原因；能做是空的。"""
    kind, want = p.suffix.lower(), Path(name).suffix.lower()
    if want == ".zip":
        return ""
    if p.is_dir():
        return f"「{p.name}」是文件夹，写里面具体的文件"
    if not name:
        return "" if kind in archives.KINDS else f"「{p.name}」不是 zip 压缩包，要做成什么在 name 里写"
    if want in sound_file.CODECS:
        return "" if kind in (*sound_file.AUDIO, *sound_file.VIDEO) else f"「{p.name}」不是视频也不是录音"
    return "" if kind in (*file_convert.PICTURES, ".pdf") else f"「{p.name}」不是图片也不是 PDF"


def codes_in(shot: bytes) -> str:
    """图上二维码的内容：看图的模型读不出码，程序解。"""
    import cv2
    import numpy as np
    img = cv2.imdecode(np.frombuffer(shot, np.uint8), cv2.IMREAD_COLOR)
    found = qr.read(img) if img is not None else []
    return "\n图上二维码的内容（程序解出来的，准的）：" + "；".join(found) if found else ""


def packed(p: Path) -> str:
    """压缩包里有什么；要读哪个就把它接在包的路径后面。"""
    try:
        inside = archives.listing(p)
    except ValueError as e:
        return f"read_file 失败：{e}"
    lines = "\n".join(f"- {n}（{file_size(size)}）" for n, size in inside[:SHOWN_MAX])
    return f"压缩包「{p}」里有 {len(inside)} 个文件（要读哪个，path 就写 {p}/里面的名字，不用先解开）：\n{planner.as_data(lines)}"


def heard(p: Path, speech) -> tuple[str, list[str]]:
    """录音、视频里说的话：（开头那句说明, 一句一行、带时间）。听不了、没人说话时没有行，说明里写原因。"""
    if speech is None or not speech.available():
        return f"read_file 失败：听不了「{p.name}」，语音识别还没下载（设置 → 功能组件里下）。照实告诉用户", []
    try:
        samples = audio_of(p, RATE)
    except (OSError, ValueError):
        return f"read_file 失败：「{p.name}」打不开，文件可能坏了", []
    said = speech.transcribe(samples, RATE) if samples is not None and len(samples) else []
    if not said or samples is None:
        return f"「{p}」里没听到有人说话", []
    people = len({s.speaker for s in said if s.speaker}) > 1
    return (f"听了「{p.name}」（长 {clock(len(samples) / RATE)}）。这是程序听写的，人名、同音字可能写错：",
            [f"{clock(s.start)} {f'说话人{s.speaker}：' if people and s.speaker else ''}{s.text}" for s in said])
