"""自动精剪的子进程入口：python -m cyber_worker.flow.media.auto_edit 视频 输出目录 [语音模型目录]

一行一个 `@cw {json}`：step（在做什么）、progress（{pct, stage, eta}）、error、done（结果）。
说错重来要问模型：地址从环境变量 CW_LLM_URL / CW_LLM_MODEL / CW_LLM_KEY 来（父进程按 设置 › 模型服务 给），
没有就不删说错重来。
输出目录里：<视频名>.mp4、cover.jpg、edit.json（剪辑计划 + 每一处剪了什么）、info.json（标题、原片）。
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from .. import library
from . import disfluency, plan, render, signals

EVENT = "@cw "
EDIT = "edit.json"
INFO = "info.json"
COVER = "cover.jpg"
# 各阶段占总进度多少
WEIGHTS = {"听说话": 0.3, "看画面": 0.25, "判断剪哪里": 0.05, "出片": 0.4}


def _say(**kw) -> None:
    sys.stdout.write(EVENT + json.dumps(kw, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class Meter:
    """按阶段报进度，最多一秒一次；ETA 按已经用的时间估（过了 5% 才给）。"""

    def __init__(self) -> None:
        self.start, self.said, self.done = time.monotonic(), 0.0, 0.0

    def at(self, stage: str, part: float, force: bool = False) -> None:
        before = sum(w for k, w in WEIGHTS.items() if list(WEIGHTS).index(k) < list(WEIGHTS).index(stage))
        pct = before + WEIGHTS[stage] * max(0.0, min(1.0, part))
        now = time.monotonic()
        if not force and now - self.said < 1.0:
            return
        self.said = now
        left = (now - self.start) / pct * (1 - pct) if pct >= 0.05 else None
        _say(progress={"pct": round(pct * 100), "stage": stage, "eta": round(left) if left is not None else None})


def _ask_model():
    """说错重来的确认：按环境变量连模型；没配就 None。"""
    url, model = os.environ.get("CW_LLM_URL", ""), os.environ.get("CW_LLM_MODEL", "")
    if not url or not model:
        return None
    from cyber_worker.engine.llm import ask_json
    from cyber_worker.engine.ports.llm import Message
    from cyber_worker.infra.llm.client import OpenAICompatLLM
    llm = OpenAICompatLLM(url, model, api_key=os.environ.get("CW_LLM_KEY") or None, timeout=60)
    return lambda system, user: ask_json(llm, [Message("system", system), Message("user", user)], think=False, temperature=0)


def _speech(video: Path, models: Path, meter: Meter) -> tuple[list[dict], list[tuple[float, str]], bool]:
    """一句句话和每个字的时间；识别用不了给空（照样按声音和画面剪）。"""
    try:
        from cyber_worker.flow.media.video_brief import audio_of
        from cyber_worker.infra.speech.sense_voice import SenseVoice
        stt = SenseVoice(models, on_progress=lambda text: _say(step=text))
    except Exception as e:  # noqa: BLE001 —— 模型没下好、用不了
        _say(step=f"语音识别用不了：{e}")
        return [], [], False
    samples = audio_of(video, stt.sample_rate)
    if samples is None or not len(samples):
        return [], [], True
    words: list[tuple[float, str]] = []
    segs = stt.transcribe(samples, lambda p: meter.at("听说话", p), words=words)
    return [{"start": s.start, "end": s.end, "text": s.text} for s in segs if s.text], sorted(words), True


def make(video: Path, out: Path, models: Path, ask=None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    meter = Meter()
    _say(step="听说话")
    sentences, words, speech_ok = _speech(video, models, meter)
    meter.at("看画面", 0, force=True)
    _say(step="看画面")
    db = signals.loudness(video)
    vis = signals.visual(video, lambda p: meter.at("看画面", p))
    meter.at("判断剪哪里", 0, force=True)
    _say(step="判断剪哪里")
    duration = max(len(db) * signals.HOP, float(vis.ts[-1]) + signals.STEP if len(vis.ts) else 0.0)
    cuts = (disfluency.word_cuts(words, db, signals.HOP) + disfluency.filler_only(sentences)
            + disfluency.retakes(sentences, ask))
    p = plan.decide(db, signals.HOP, vis, sentences, cuts, duration)
    meter.at("出片", 0, force=True)
    _say(step="出片")
    file = out / f"{video.stem}.mp4"
    seconds = render.render(video, p, file, lambda x: meter.at("出片", x), cover=out / COVER)
    meter.at("出片", 1, force=True)
    data = p.to_json()
    (out / EDIT).write_text(json.dumps({**data, "source": str(video.resolve()), "speech_ok": speech_ok},
                                       ensure_ascii=False, indent=1), encoding="utf-8")
    (out / INFO).write_text(json.dumps({"title": library.title_of(video), "source": str(video.resolve()),
                                        "at": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    counts: dict[str, int] = {}
    for r in data["removed"]:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    return {"file": str(file), "out": str(out), "title": library.title_of(video), "duration": data["duration"],
            "kept": round(seconds, 2), "counts": counts, "speech_ok": speech_ok,
            "retakes": [r["text"] for r in data["removed"] if r["kind"] == "retake"]}


def main(argv: list[str]) -> int:
    video, out = Path(argv[0]).expanduser(), Path(argv[1]).expanduser()
    models = Path(argv[2]) if len(argv) > 2 else Path("user_data/models/speech")
    if not video.is_file():
        _say(error=f"找不到这个视频文件：{video}")
        return 1
    try:
        done = make(video, out, models, _ask_model())
    except Exception as e:  # noqa: BLE001 —— 子进程：出错告诉父进程一句话
        _say(error=f"{type(e).__name__}: {e}")
        return 1
    _say(done=done)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
