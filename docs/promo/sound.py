"""照着画面的时间点合成音效和背景音乐，全部现算，不用任何现成素材。"""
import wave
from pathlib import Path

import numpy as np

RATE = 44100
STYLES = {  # 曲风：每分钟拍数、主旋律用什么弹、摇摆感、鼓的轻重
    "轻快": (112, "marimba", 0.0, 1.0),
    "慵懒": (84, "piano", 0.16, 0.6),
    "游戏机": (126, "chip", 0.0, 0.8),
}
DEFAULT = "轻快"
_noise = np.random.default_rng(7)


def _t(seconds):
    return np.arange(int(seconds * RATE)) / RATE


def _soft(x, attack=0.004):
    """开头结尾都压到零，免得有「啪」的一声。"""
    a, b = int(attack * RATE), min(len(x), int(0.01 * RATE))
    x[:a] *= np.linspace(0, 1, a)
    x[-b:] *= np.linspace(1, 0, b)
    return x


def note(freq):
    """音名换成频率：C4 = 60。"""
    return 440 * 2 ** ((freq - 69) / 12)


def marimba(freq, seconds=0.7):
    t = _t(seconds)
    return _soft(np.sin(2 * np.pi * freq * t) * np.exp(-7 * t) + 0.35 * np.sin(2 * np.pi * freq * 3.93 * t) * np.exp(-28 * t))


def piano(freq, seconds=1.4):
    t = _t(seconds)
    return _soft(0.8 * np.sin(2 * np.pi * freq * t + 1.6 * np.exp(-5 * t) * np.sin(2 * np.pi * freq * t)) * np.exp(-2.6 * t))


def chip(freq, seconds=0.28):
    t = _t(seconds)
    return _soft(0.5 * sum(np.sin(2 * np.pi * freq * k * t) / k for k in (1, 3, 5, 7)) * np.exp(-7 * t))


def bass(freq, seconds=0.5):
    t = _t(seconds)
    return _soft((np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(4 * np.pi * freq * t)) * np.exp(-4 * t))


def pad(freq, seconds):
    t = _t(seconds)
    x = sum(np.sin(2 * np.pi * freq * k * d * t) / k ** 2 for k in (1, 2, 3) for d in (0.997, 1.003))
    return x * np.minimum(1, np.minimum(t / 0.35, (seconds - t) / 0.35)).clip(0)


def drum(high, low, seconds, decay):
    t = _t(seconds)
    return _soft(np.sin(2 * np.pi * np.cumsum(low + (high - low) * np.exp(-28 * t)) / RATE) * np.exp(-decay * t), 0.002)


def tap(seconds, decay, smooth=1):
    """极短的沙沙声，只用来做按键和镲片。"""
    x = _noise.standard_normal(int(seconds * RATE))
    if smooth > 1:
        x = np.convolve(x, np.ones(smooth) / smooth, "same") * smooth ** 0.5
    return _soft(x * np.exp(-decay * _t(seconds)), 0.001)


def run(notes, gap, voice=marimba):
    parts = [(int(i * gap * RATE), voice(note(n))) for i, n in enumerate(notes)]
    out = np.zeros(max(a + len(x) for a, x in parts))
    for a, x in parts:
        out[a:a + len(x)] += x
    return out


def sample(name):
    """现成的声音文件（双声道，和成片同一个采样率）。slam.wav 是 CC0 音效：freesound.org/s/408141。"""
    with wave.open(str(Path(__file__).with_name(name)), "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()), "<i2").reshape(-1, 2).T / 32768


def effect(kind, x):
    """一种声音：x 是同类里的第几个（或进度），让连着响的不死板。"""
    scale = (72, 74, 76, 79, 81, 84, 86, 88)
    if kind == "key":
        return 0.07 * tap(0.02, 190, 3)
    if kind == "send":
        return 0.24 * run([79, 84], 0.05)
    if kind == "pop":
        return 0.24 * run([72], 0.05)
    if kind == "ding":
        return 0.18 * run([84, 91], 0.08)
    if kind == "click":
        return 0.30 * tap(0.015, 300, 2)
    if kind == "tick":
        return 0.09 * marimba(note(scale[min(7, int(8 * x))]), 0.15)
    if kind == "snip":
        return 0.09 * marimba(note(55 + x % 3 * 2), 0.09)
    if kind == "good":
        return 0.20 * run([88, 93], 0.06)
    if kind == "coin":
        return 0.20 * run([scale[x] + 0, scale[x] + 7], 0.07)
    if kind == "shutter":
        return 0.22 * run([91, 96], 0.05)
    if kind == "boom":
        return 0.42 * drum(110, 48, 0.4, 8)
    if kind == "turn":  # 换段：木琴往上滑一串
        return 0.17 * run([60, 64, 67, 72, 76, 79, 84], 0.055)
    if kind == "fall":  # 时间线收拢：往下滑
        return 0.15 * run([91, 88, 84, 81, 79, 76, 72, 69, 67, 64, 60], 0.12)
    if kind == "win":
        return 0.20 * run([72, 76, 79, 84, 88, 91], 0.08)
    if kind == "cinema":
        return 0.09 * sum(pad(note(n), 3) for n in (41, 48, 57))
    raise KeyError(kind)


CHORDS = [(41, (65, 69, 72, 76)), (43, (67, 71, 74, 79)), (40, (64, 67, 71, 74)), (45, (64, 69, 72, 76))]
TUNE = [(81, 0, 84, 0, 86, 84, 0, 81), (79, 0, 83, 0, 86, 0, 83, 79), (79, 0, 83, 0, 88, 86, 0, 83), (84, 0, 81, 0, 79, 0, 76, 0),
        (81, 81, 0, 84, 0, 86, 0, 88), (86, 0, 83, 0, 79, 0, 83, 86), (88, 0, 86, 83, 0, 79, 0, 83), (84, 0, 0, 81, 84, 0, 0, 0)]


def music(seconds, marks, style):
    bpm, lead, swing, drums = STYLES[style]
    voice, beat = {"marimba": marimba, "piano": piano, "chip": chip}[lead], 60 / bpm
    out = np.zeros((2, int((seconds + 6) * RATE)))
    ends = [at for _, at in marks[1:]] + [seconds]

    def put(at, x, side=0.0):
        a = int(at * RATE)
        out[0, a:a + len(x)] += x * (1 - side)
        out[1, a:a + len(x)] += x * (1 + side)

    def section(start, stop, tune, beatbox):   # 每段从头起拍，换段时正好收住
        for bar in range(int((stop - start) / (4 * beat)) + 1):
            root, chord = CHORDS[bar % 4]
            top = start + bar * 4 * beat
            if top >= stop - 0.3:
                break
            for n in chord[:3]:
                put(top, 0.016 * pad(note(n - 12), min(4 * beat, stop - top)))
            for i in range(8):
                at = top + (i + (swing if i % 2 else 0)) * beat / 2
                if at >= stop - 0.12:
                    break
                if tune and TUNE[bar % 8][i]:
                    pitch = TUNE[bar % 8][i] - (12 if lead == "piano" else 0)
                    put(at, 0.075 * tune * voice(note(pitch)), 0.25 if i % 4 else -0.15)
                put(at, 0.026 * voice(note(chord[(0, 2, 1, 3)[i % 4]])), -0.4)
                if i in (0, 3, 4, 6):
                    put(at, 0.11 * bass(note(root), 0.45))
                if beatbox:
                    if i in (0, 4):
                        put(at, 0.24 * drums * drum(150, 50, 0.25, 14))
                    if i in (2, 6):
                        put(at, 0.045 * drums * tap(0.09, 50, 2))
                    put(at, 0.010 * drums * tap(0.03, 140), 0.3)

    for (name, at), stop in zip(marks, ends, strict=True):
        if name in ("iq", "cut"):
            section(at, stop, 1, True)
        elif name == "reach":   # 四块屏一块块看：先轻，拼到一起再全进来
            section(at, at + 23.57, 0.6, False)
            section(at + 23.57, stop, 1, True)
        elif name == "sleep":   # 夜里轻轻的，天亮了再全进来
            section(at, at + 21.43, 0.5, False)
            section(at + 21.43, stop, 1, True)
        elif name == "watch":   # 开始播剧，音乐让位
            section(at, at + 19.8, 1, True)
            section(at + 21, stop, 0, False)
        elif name == "night":   # 深夜聊天：安静一点
            section(at, stop, 0.55, False)
        elif name == "end":
            for i, n in enumerate((67, 74, 71, 79)):   # 前两拍还是原来的伴奏
                put(at + (i + (swing if i % 2 else 0)) * beat / 2, 0.021 * voice(note(n)), -0.4)
            for i in (0, 3):
                put(at + (i + (swing if i % 2 else 0)) * beat / 2, 0.088 * bass(note(43), 0.45))
            # 小字往下走，一串鼓从高滚到低：音高、轻重、左右
            fill = ((230, 0.7, -0.3), (230, 0.55, -0.2), (185, 0.8, 0), (150, 0.9, 0.1), (150, 0.7, 0.2), (115, 1.1, 0.3))
            for i, (high, loud, side) in enumerate(fill):
                put(at + (2 + i / 4) * beat, 0.2 * loud * drum(high, high * 0.55, 0.28, 11), side)
            for i, n in enumerate((48, 55, 60, 64, 67, 72)):
                put(at + 2.143, 0.07 * piano(note(n), 3), (i - 2.5) * 0.1)
        elif name == "intro":
            section(at + 0.35, stop, 0, False)
    return out


def room(x, seconds=0.9, wet=0.16):
    """一点房间回声，声音不干巴。"""
    size = 1 << int(np.ceil(np.log2(x.shape[1] + seconds * RATE)))
    t, out = _t(seconds), x.copy()
    for side in range(2):
        tail = _noise.standard_normal(len(t)) * np.exp(-7 * t)
        tail = np.convolve(tail, np.ones(12) / 12, "same")
        tail /= np.sqrt((tail ** 2).sum())
        out[side] += wet * np.fft.irfft(np.fft.rfft(x[side], size) * np.fft.rfft(tail, size), size)[:x.shape[1]]
    return out


def write(path: Path, seconds, cues, marks, style=DEFAULT):
    out = music(seconds, marks, style)
    for at, kind, x in cues:
        if kind == "slam":
            continue
        s, a = effect(kind, x), int(at * RATE)
        out[:, a:a + len(s)] += s
    out = room(out)[:, :int(seconds * RATE)]
    fade = int(1.0 * RATE)
    out[:, -fade:] *= np.linspace(1, 0, fade)
    out = np.tanh(1.1 * out / np.percentile(np.abs(out), 99.8) * 0.75) * 0.9
    for at, kind, _ in cues:   # 片尾的重击最后才混进来，不跟着收尾一起变小；太响的地方压圆，不破音
        if kind == "slam":
            s, a = sample("slam.wav"), int((at - 0.006) * RATE)
            s = s[:, :out.shape[1] - a]
            out[:, a:a + s.shape[1]] += s
            loud = np.abs(out) > 0.8
            out[loud] = np.sign(out[loud]) * (0.8 + 0.18 * np.tanh((np.abs(out[loud]) - 0.8) / 0.18))
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes((out.T * 32767).astype("<i2").tobytes())
