"""听监控画面里对方发来的语音：重新截一张图找到那几条，点开、录下来、转成文字。

点之前再核对一遍开着的还是不是这个人的聊天；认不出、对不上都不点。语音识别没下载时也不点：
点了对方的语音就变成「听过」，却没听到说了什么。
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Protocol

import numpy as np

from cyber_worker.automation import voice_player
from cyber_worker.automation.io.base import CalibrationError, ScreenIO
from cyber_worker.automation.listen import Heard, ListenError
from cyber_worker.automation.locator.named import title_has, title_strip
from cyber_worker.automation.locator.text import volatile
from cyber_worker.automation.runner import NOT_HER_CHAT
from cyber_worker.automation.schema import Read, Workflow
from cyber_worker.automation.vision import voice_notes
from cyber_worker.automation.vision.ocr import Ocr
from cyber_worker.automation.vision.read import ME, read_region, words_in
from cyber_worker.engine.ports.monitor import VoiceUnheard
from cyber_worker.engine.ports.speech import Segment, SpeechUnavailable

log = logging.getLogger(__name__)
Rect = tuple[float, float, float, float]


class Speech(Protocol):
    def available(self) -> bool: ...

    def transcribe(self, samples: np.ndarray, rate: int) -> list[Segment]: ...


def theirs(shot: np.ndarray, scale: float, read: Read, ocr: Ocr) -> list[tuple[Rect, int]]:
    """监控区域里对方发来的语音，从上到下：（在窗口里的位置（点）, 几秒）。自己发的不要。"""
    x0, y0 = max(0, int(read.x * scale)), max(0, int(read.y * scale))
    crop = shot[y0:int((read.y + read.h) * scale), x0:int((read.x + read.w) * scale)]
    if crop.size == 0:
        return []
    notes = voice_notes.find(crop, words_in(crop, scale, ocr.read, getattr(ocr, "read_line", None)))
    if not notes:
        return []
    mine = [b for b in read_region(shot, scale, (read.x, read.y, read.w, read.h), ocr.read, skip=volatile,
                                   read_line=getattr(ocr, "read_line", None)) if b.who == ME]
    out = []
    for n in sorted(notes, key=lambda n: n.y):
        rect = ((x0 + n.x) / scale, (y0 + n.y) / scale, n.w / scale, n.h / scale)
        mid = rect[1] + rect[3] / 2
        if not any(b.y - rect[3] / 2 <= mid <= b.y + b.h + rect[3] / 2 for b in mine):
            out.append((rect, n.seconds))
    return out


def pick(found: list[tuple[Rect, int]], lengths: tuple[int, ...]) -> list[tuple[Rect, int]] | None:
    """要听的是最靠下的、长度对得上的那几条（挨着的）；对不上返回 None。"""
    n = len(lengths)
    for start in range(len(found) - n, -1, -1):
        if tuple(s for _, s in found[start:start + n]) == lengths:
            return found[start:start + n]
    return None


def hear(io: ScreenIO, ocr: Ocr, workflow: Workflow, read: Read, lengths: tuple[int, ...], speech: Speech | None, aloud: bool,
         play: Callable[..., list[Heard]] = voice_player.play) -> list[str]:
    if speech is None or not speech.available():
        raise VoiceUnheard("语音识别还没下载", "model")
    try:
        geo = io.locate_window(workflow.window_for(read.win), avoid=workflow.other_titles(read.win))
        if not voice_player.silent(geo) and not aloud:
            raise VoiceUnheard("这段聊天开在电脑上，听语音会从喇叭放出来", "aloud")
        shot = io.capture(geo)
        if read.find and (strip := title_strip((read.x, read.y, read.w, read.h))):
            x, y, w, h = (int(v * geo.scale) for v in strip)
            if not title_has(ocr.read(shot[y:y + h, x:x + w]), read.find):
                raise VoiceUnheard(NOT_HER_CHAT.format(name=read.find))
        notes = pick(theirs(shot, geo.scale, read, ocr), lengths)
        if notes is None:
            raise VoiceUnheard("画面变了，没找到那条语音")
        got = play(geo, [(rect, float(seconds)) for rect, seconds in notes], aloud=aloud)
    except (CalibrationError, ListenError) as e:
        raise VoiceUnheard(str(e)) from e
    if not any(h.started for h in got):
        raise VoiceUnheard("点了语音，没听到声音")
    try:
        said = ["".join(s.text for s in speech.transcribe(h.samples, h.rate)).strip() if h.started else "" for h in got]
    except SpeechUnavailable as e:
        raise VoiceUnheard(str(e), "model") from e
    log.info("听了 %d 条语音：%s 字", len(said), [len(t) for t in said])
    return said
