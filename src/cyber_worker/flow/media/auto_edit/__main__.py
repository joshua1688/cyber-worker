"""自动精剪的子进程入口：python -m cyber_worker.flow.media.auto_edit 视频 输出目录 [语音模型目录] [--cut 开始-结束]… [--only]

--cut：口述要剪掉的一段（秒；结束写 end 就是剪到结尾），可以写好几个；--only：只剪这几段，不做自动精剪。
--target 秒：压到这么长（自动精剪之后还长，由模型逐段裁决删哪些，差一点再整体轻微加速）；
--max：target 是上限；--force：要紧的也删；--keep 开始-结束：用户说要留的一段；--decided：用户挑过了，不再问。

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
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cyber_worker.flow import run_trace

from .. import library
from . import agent_trace, arbiter, condense, disfluency, loops, plan, render, signals
from .disfluency import Cut

EVENT = "@cw "
EDIT = "edit.json"
INFO = "info.json"
COVER = "cover.jpg"
# 各阶段占总进度多少
WEIGHTS = {"听说话": 0.3, "看画面": 0.25, "判断剪哪里": 0.05, "出片": 0.4}
ONLY_WEIGHTS = {"出片": 1.0}  # 只剪指定的几段：只有出片
TARGET_WEIGHTS = {"听说话": 0.25, "看画面": 0.2, "判断剪哪里": 0.05, "挑重要的": 0.15, "出片": 0.35}  # 压到目标时长
FILL_LOW, FILL_HIGH = 0.95, 0.99  # 给了目标时长、剪完还短很多：放宽到目标的这个区间
HARD_MARGIN = 0.01                 # 上限模式压到目标的 99%
FILL_STEPS = 10                    # 找放宽多少最多试几次
LIMIT_SLACK = 1.0  # 上限允许超出的秒数（取整、渲染误差）
CORE_SHOWN = 5     # 问用户时列出还留着的几句
MANUAL = "manual"  # 口述剪掉的那几段在剪辑记录里的类别


def _say(**kw) -> None:
    sys.stdout.write(EVENT + json.dumps(kw, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class Meter:
    """按阶段报进度，最多一秒一次；ETA 按已经用的时间估（过了 5% 才给）。"""

    def __init__(self, weights: dict[str, float] = WEIGHTS) -> None:
        self.start, self.said, self.done = time.monotonic(), 0.0, 0.0
        self.weights = weights

    def at(self, stage: str, part: float, force: bool = False) -> None:
        w, order = self.weights, list(self.weights)
        before = sum(v for k, v in w.items() if order.index(k) < order.index(stage))
        pct = before + w[stage] * max(0.0, min(1.0, part))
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


def _manual(spans: list[tuple[float, float | None]], duration: float) -> list[Cut]:
    """口述的几段：结束没写（剪到结尾）补上片长，超出片长的截掉，倒着写的、太短的不要。"""
    out = []
    for a, b in spans:
        end = duration if b is None else min(b, duration)
        if end - a > 0.05:
            out.append(Cut(round(max(0.0, a), 3), round(end, 3), MANUAL, ""))
    return sorted(out, key=lambda c: c.start)


def make(video: Path, out: Path, models: Path, ask=None, manual: Sequence[tuple[float, float | None]] = (),
         only: bool = False, target: float | None = None, hard: bool = False, force: bool = False,
         keep: Sequence[tuple[float, float]] = (), decided: bool = False) -> dict:
    """hard：target 是上限（「以内」「不超过」），剪出来一定不超过。压不下来时不出片，回 choose 让用户挑：
    有模型拿不准的段（unsure）就问那几段删不删；只剩要紧内容还超（core）就问保留还是硬压。
    force：用户选了硬压，要紧的也删。keep：用户说要留的几段。decided：用户已经挑过，拿不准的一律留、不再问。"""
    out.mkdir(parents=True, exist_ok=True)
    if only and not target:
        return _finish(video, out, *_only(video, out, manual), True)
    meter = Meter(TARGET_WEIGHTS if target else WEIGHTS)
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
            + disfluency.retakes(sentences, ask) + _manual(list(manual), duration))
    trace = run_trace.load(video)  # 助手的录像有执行记录：按记录认干等、重试、连着的一串；别的视频按画面认打转
    waits = agent_trace.waits(trace, duration) if trace else []
    cuts += agent_trace.retries(trace, duration) if trace else loops.loops(vis, sentences)
    p = plan.decide(db, signals.HOP, vis, sentences, cuts, duration)
    unsure: list[dict] = []
    if target and p.kept < target * FILL_LOW:  # 剪完比目标短很多：空闲少剪一些，尽量用到目标时长，片子完整流畅
        p = _fill(lambda loose: plan.decide(db, signals.HOP, vis, sentences, cuts, duration, loose=loose),
                  target)
    elif target and p.kept > target:
        p, unsure = _shorten(video, p, db, vis, sentences, cuts, target, ask, meter,
                             Shorten(hard, force, waits, trace, keep, decided))
    if trace and not (target and p.kept < target):
        p = plan.speed_up(p, agent_trace.bursts(trace, duration), agent_trace.BURST_SPEED, agent_trace.BURST)
    over = target is not None and p.kept > target * (1 + (0 if hard else condense.MILD)) + LIMIT_SLACK
    if over and unsure:  # 拿不准的几段删了才够：先问用户
        return {"choose": True, "duration": p.duration, "kept": round(p.kept, 1), "target": target, "unsure": unsure}
    if target and hard and p.kept > target + LIMIT_SLACK:  # 只剩核心内容了还超：先不出片，问用户
        return {"choose": True, "duration": p.duration, "kept": round(p.kept, 1), "target": target,
                "core": _core_left(p, sentences)}
    return _finish(video, out, p, _render(video, out, p, meter), speech_ok, target)


def _fill(make_plan, target: float) -> plan.Plan:
    """二分找空闲原速留几成（loose），让剪后的长度落在目标的 FILL_LOW–FILL_HIGH 之间（不超过目标）。"""
    lo, hi = 0.0, 1.0
    best = make_plan(0.0)
    full = make_plan(1.0)
    if full.kept <= target * FILL_HIGH:  # 全留着也不超：空闲都原速留下
        return full
    for _ in range(FILL_STEPS):
        mid = (lo + hi) / 2
        p = make_plan(mid)
        if p.kept <= target * FILL_HIGH:
            best, lo = p, mid
            if p.kept >= target * FILL_LOW:
                break
        else:
            hi = mid
    return best


def _core_left(p: plan.Plan, sentences: list[dict]) -> list[str]:
    """还留着的几句（硬压就要删的是这些）：给用户挑时看个大概。"""
    kept = [s["text"] for s in sentences if any(a <= s["start"] < b for a, b in p.spans)]
    return kept[:CORE_SHOWN]


@dataclass
class Shorten:
    """压时长的选项（见 make）。"""
    hard: bool = False
    force: bool = False
    waits: Sequence[tuple[float, float]] = ()
    trace: dict | None = None
    keep: Sequence[tuple[float, float]] = ()
    decided: bool = False


def _shorten(video: Path, p: plan.Plan, db, vis, sentences: list[dict], cuts: list[Cut], target: float, ask,
             meter: Meter, o: Shorten) -> tuple[plan.Plan, list[dict]]:
    """自动精剪完还比目标长。先用不跳的办法：整体轻微加速、没人说话的部分快进（助手录像先压等模型的时候），
    画面一直连着；还不够才请模型逐段裁决（arbiter），删确定多余的；拿不准的、删了才够的交给用户。
    返回剪辑计划和拿不准的几段（用户没挑过、删了才够时长时才有）。"""
    sounds = plan.sound_spans(db, signals.HOP)
    slack = -HARD_MARGIN if o.hard else condense.MILD  # 上限：留一点余量给出片时的取整，剪出来不会多出一两秒

    def smooth(q: plan.Plan) -> plan.Plan:
        q.tempo = condense.tempo_for(q.kept, target * (1 + slack))
        if o.waits:
            q = condense.quicken(q, sentences, target * (1 + slack), o.waits, agent_trace.WAIT, sounds)
        return condense.quicken(q, sentences, target * (1 + slack), sounds=sounds)

    p = smooth(p)
    if p.kept <= target * (1 + slack):
        return p, []
    meter.at("挑重要的", 0, force=True)
    _say(step="挑重要的内容")
    base = plan.decide(db, signals.HOP, vis, sentences, cuts, p.duration)  # 裁决看的是没加速的样子
    about = str((library.load_json(video.parent, library.SUMMARY) or {}).get("overall") or "")  # 做过视频分析的有总结
    segs = arbiter.segments(sentences, o.trace, p.duration)
    verdicts = arbiter.judge(segs, base, target, about, ask, o.keep)
    marks = arbiter.marks(verdicts, o.decided)
    sure = [condense.sentence_cut(segs, i, p.duration, why) for i, (v, why) in enumerate(verdicts) if v == arbiter.DROP]
    if sure:
        p = smooth(plan.decide(db, signals.HOP, vis, sentences, cuts + sure, p.duration))
    unsure = [] if o.decided or p.kept <= target * (1 + slack) else arbiter.unsure_rows(segs, verdicts, p)
    if o.hard and p.kept > target and not unsure:
        more = [c for c in condense.choose(p, segs, marks, target, slack=0.0, core=o.force)
                if all(c.start != x.start for x in sure)]
        if more:
            p = smooth(plan.decide(db, signals.HOP, vis, sentences, cuts + sure + more, p.duration))
    meter.at("挑重要的", 1, force=True)
    return p, unsure


def _only(video: Path, out: Path, manual) -> tuple[plan.Plan, float]:
    """只剪口述的几段：不听不看，直接出片。"""
    from cyber_worker.flow.media.video_brief import duration_of
    duration = duration_of(video)
    p = plan.only_cuts(duration, _manual(list(manual), duration))
    return p, _render(video, out, p, Meter(ONLY_WEIGHTS))


def _render(video: Path, out: Path, p: plan.Plan, meter: Meter) -> float:
    meter.at("出片", 0, force=True)
    _say(step="出片")
    seconds = render.render(video, p, out / f"{video.stem}.mp4", lambda x: meter.at("出片", x), cover=out / COVER)
    meter.at("出片", 1, force=True)
    return seconds


def _finish(video: Path, out: Path, p: plan.Plan, seconds: float, speech_ok: bool, target: float | None = None) -> dict:
    file = out / f"{video.stem}.mp4"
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
            "target": target, "tempo": p.tempo,
            "retakes": [r["text"] for r in data["removed"] if r["kind"] == "retake"]}


def parse_cut(text: str) -> tuple[float, float | None]:
    """「80-140」「80-end」→ (80, 140) / (80, None)。"""
    a, _, b = text.partition("-")
    return float(a), None if b.strip() in ("", "end") else float(b)


def main(argv: list[str]) -> int:
    only = "--only" in argv
    hard, force, decided = "--max" in argv, "--force" in argv, "--decided" in argv
    keep: list[tuple[float, float]] = []
    manual, rest, i, target = [], [], 0, None
    while i < len(argv):
        if argv[i] == "--cut" and i + 1 < len(argv):
            manual.append(parse_cut(argv[i + 1]))
            i += 2
            continue
        if argv[i] == "--keep" and i + 1 < len(argv):
            a, b = parse_cut(argv[i + 1])
            keep.append((a, float("inf") if b is None else b))
            i += 2
            continue
        if argv[i] == "--target" and i + 1 < len(argv):
            target = float(argv[i + 1])
            i += 2
            continue
        if argv[i] not in ("--only", "--max", "--force", "--decided"):
            rest.append(argv[i])
        i += 1
    video, out = Path(rest[0]).expanduser(), Path(rest[1]).expanduser()
    models = Path(rest[2]) if len(rest) > 2 else Path("user_data/models/speech")
    if not video.is_file():
        _say(error=f"找不到这个视频文件：{video}")
        return 1
    try:
        quick = only and bool(manual) and not target
        done = make(video, out, models, None if quick else _ask_model(), manual, quick, target, hard, force, keep, decided)
    except Exception as e:  # noqa: BLE001 —— 子进程：出错告诉父进程一句话
        _say(error=f"{type(e).__name__}: {e}")
        return 1
    _say(done=done)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
