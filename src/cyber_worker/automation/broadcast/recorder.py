"""按回合录像（per-episode recording）：每回合一个 MP4 + 元数据 JSON + 缩略图 JPG。
不分回合的（一个帮手做一件事）round_no 给 None：整件事一个文件。
帧以不规则间隔到达，按挂钟时间转成恒定帧率（重复或丢弃帧，constant frame rate conversion）。
声音（可选）：各声源按时间戳混到同一条时间线上（audio.AudioMix），没声音的地方是静音，结束时补齐到视频长度（A/V sync）。"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from pathlib import Path

import numpy as np

from .audio import AudioMix
from .encoder import AUDIO_RATE, VideoSpec, VideoWriter

MAX_REPEAT = 30          # 两帧间隔过长时最多补这么多帧（约 1 秒），避免卡顿后的大段静止画面
MARK_GAP = 10.0          # 两个标记至少隔这么久：挨得近的算同一个高光，只留第一个
MAX_MARKS = 5            # 一局最多留几个高光：破纪录 > 一次大爆发 > 连得越多越靠前
META_EVERY = 10.0        # 录的过程中每隔这么多秒更新一次元数据（时长）：中途断掉（工作室重启）的录像也有时长


def _safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_") or "game"


def _dated(folder: Path, name: str, at: dt.datetime) -> Path:
    """「名字-12月26日10点47分.mp4」：拷到别处也看得出是哪天录的；同一分钟里已经有一段，才写到秒。"""
    path = folder / f"{name}-{at.month}月{at.day}日{at.hour}点{at.minute:02d}分.mp4"
    taken = any(path.with_suffix(s).exists() for s in (".mp4", ".json"))
    return path.with_name(f"{path.stem}{at.second:02d}秒.mp4") if taken else path


NAME_MAX = 40  # 录像文件名里的任务目标最多几个字


def named_after(path: Path, title: str) -> Path:
    """录像连同旁边的 .json / .jpg 改名成「任务目标-几月几日几点几分」（日期时间照旧）；重名加 -2。"""
    stamp = path.stem.rsplit("-", 1)[-1]
    base = _safe(title)[:NAME_MAX].strip("_") or path.stem.rsplit("-", 1)[0]
    new, n = path.with_name(f"{base}-{stamp}.mp4"), 2
    if new == path:
        return path
    while any(new.with_suffix(s).exists() for s in (".mp4", ".json", ".jpg")):
        new, n = path.with_name(f"{base}-{stamp}-{n}.mp4"), n + 1
    for s in (".mp4", ".json", ".jpg"):
        if path.with_suffix(s).exists():
            path.with_suffix(s).rename(new.with_suffix(s))
    return new


def top_marks(marks: list[dict], keep: int = MAX_MARKS) -> list[dict]:
    """一局只留最精彩的几个（按时间顺序返回）。"""
    rank = {"best": 1000, "big": 500}
    best = sorted(marks, key=lambda m: (-(rank.get(m["kind"], 0) + m.get("n", 0)), m["t"]))[:keep]
    return sorted(best, key=lambda m: m["t"])

class RoundRecorder:
    def __init__(self, root: Path, spec: VideoSpec, clock=time.monotonic, now=dt.datetime.now, encoder: str | None = None,
                 overlay=None, audio: bool = False):
        """overlay：编码前对每帧做的处理（如水印），None = 原样。audio：带声音轨（push_audio 送 PCM）。"""
        self.root, self.spec, self.clock, self.now, self.encoder, self.overlay = root, spec, clock, now, encoder, overlay
        self.with_audio = audio
        self.writer: VideoWriter | None = None
        self.meta: dict = {}
        self.path: Path | None = None
        self.last: np.ndarray | None = None
        self.t0 = 0.0

    @property
    def recording(self) -> bool:
        return self.writer is not None

    def start(self, game: str, round_no: int | None, title: str = "") -> Path:
        if self.writer:
            self.end()
        at = self.now()
        folder = self.root / at.date().isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        part = f"-第{round_no}局" if round_no is not None else ""
        self.path = _dated(folder, f"{_safe(game)}{part}", at)
        self.writer = VideoWriter(str(self.path), self.spec, self.encoder, audio=self.with_audio)
        self.meta = {"game": game, "round": round_no, "started": at.isoformat(timespec="seconds"), "partial": True,
                     "width": self.spec.width, "height": self.spec.height}
        if title:
            self.meta["title"] = title
        self.t0, self.last, self._meta_at = self.clock(), None, None
        self.mix = AudioMix(self.t0) if self.with_audio else None
        self._save_meta()   # 开始就写元数据（标着 partial）：中途断掉也知道是哪个游戏第几局
        return self.path

    def _save_meta(self) -> None:
        if self.writer is not None:
            self.meta["seconds"] = round(self.writer.frames / self.spec.fps, 2)
        self.path.with_suffix(".json").write_text(json.dumps(self.meta, ensure_ascii=False, indent=1))

    def _thumb(self, rgb: np.ndarray) -> None:
        from PIL import Image
        im = Image.fromarray(rgb[..., :3])
        im.thumbnail((480, 480))
        im.save(self.path.with_suffix(".jpg"), quality=82)

    def push(self, rgb: np.ndarray, cursor: dict | None = None) -> None:
        """送入一帧：补齐到当前时间应有的帧数（恒定帧率）。cursor：这一帧上画的光标和点击波纹（broadcast.cursor）。"""
        if not self.writer:
            return
        due = int((self.clock() - self.t0) * self.spec.fps) + 1
        n = min(max(0, due - self.writer.frames), MAX_REPEAT)
        if n and self.overlay is not None:
            rgb = self.overlay(rgb)
        if n and cursor:
            from .cursor import draw
            rgb = draw(rgb, cursor)
        if self.last is None:
            self._thumb(rgb)    # 第一帧先当缩略图，录完换成最后一帧
        now = self.clock()
        if self._meta_at is None or now - self._meta_at >= META_EVERY:
            self._meta_at = now
            self._save_meta()
        for _ in range(n):
            self.writer.write(rgb)
        self.last = rgb
        if self.mix is not None and self.writer.audio is not None:
            self.writer.write_audio(self.mix.take(now))

    def push_audio(self, at: float, pcm: np.ndarray) -> None:
        """一段声音：at = 这段第一个采样的时刻（与 clock 同一时钟），pcm = int16 (采样数, 2)。几个声源可以重叠，叠加混音。"""
        if self.writer and self.mix is not None:
            self.mix.add(at, pcm)

    def _pad_audio(self) -> None:
        """结束时声音交齐到和画面一样长（晚到的也混进去；没收到声音的录像也有一条完整的静音轨）。"""
        w = self.writer
        if w.audio is None or self.mix is None:
            return
        rest = self.mix.take_until(round(w.frames / self.spec.fps * AUDIO_RATE))
        for i in range(0, len(rest), AUDIO_RATE):
            w.write_audio(rest[i:i + AUDIO_RATE])

    def mark(self, kind: str, text: str = "", n: int = 0) -> None:
        """时间轴标记，按已写入的帧数换算秒数；播放器进度条和「精彩时刻」用。
        连得分（streak）连到更高一档时改写同一串的那个点（三连 → 五连），不另加一个。"""
        if self.writer:
            t = round(self.writer.frames / self.spec.fps, 2)
            marks = self.meta.setdefault("marks", [])
            same = [m for m in marks if m["kind"] == "streak"]
            if kind == "streak" and same and n > same[-1].get("n", 0) and same[-1] is marks[-1]:
                same[-1].update(text=text, n=n)
                return
            if marks and t - marks[-1]["t"] < MARK_GAP:
                return
            marks.append({"t": t, "kind": kind, "text": text} | ({"n": n} if n else {}))

    def discard(self) -> None:
        """不要这一段了：关掉并删掉已经写的文件。"""
        if not self.writer:
            return
        self.writer.close(keep=False)
        self.writer = None
        for s in (".mp4", ".json", ".jpg"):
            self.path.with_suffix(s).unlink(missing_ok=True)

    def end(self, score=None, reason: str | None = None, title: str = "") -> Path | None:
        if not self.writer:
            return None
        if title:  # 做完才知道的名字（模型定的任务目标）换掉开始时的
            self.meta["title"] = title
        frames = self.writer.frames
        self._pad_audio()
        self.writer.close()
        self.writer = None
        self.meta.pop("partial", None)
        if "marks" in self.meta:
            self.meta["marks"] = top_marks(self.meta["marks"])
        self.meta.update({"score": score, "reason": reason, "seconds": round(frames / self.spec.fps, 2), "frames": frames})
        self.path.with_suffix(".json").write_text(json.dumps(self.meta, ensure_ascii=False, indent=1))
        if self.last is not None:
            self._thumb(self.last)
        if frames == 0:
            for s in (".mp4", ".json", ".jpg"):
                self.path.with_suffix(s).unlink(missing_ok=True)
            return None
        if title and self.meta.get("round") is None:  # 一件事的录像：文件名用任务目标，不用开始时先起的短名
            self.path = named_after(self.path, title)
        return self.path
