
"""自动精剪的子进程入口：python -m cyber_worker.automation.media.auto_edit 视频 输出目录 [语音模型目录] [--cut 开始-结束]…
    [--only]

--cut：口述要剪掉的一段（秒；结束写 end 就是剪到结尾），可以写好几个；--only：只剪这几段，不做自动精剪。
--clip 开始-结束：只要这一段，可以写好几个，别的都不要（直接出片）；--whole：时间是大概的，两头挪到整句话的边上；
--spoken：时间是按画面量准的，只有靠说话讲内容的才挪；
--taken 开始-结束：已经剪过的一段，挪的时候不挪进去；--title 名字：成片叫什么；
--target 秒：压到这么长（自动精剪之后还长，由模型逐段裁决删哪些，差一点再整体轻微加速）；
--max：target 是上限；--force：要紧的也删；--keep 开始-结束：用户说要留的一段；--decided：用户挑过了，不再问。

一行一个 `@cw {json}`：step（在做什么）、progress（{pct, stage, eta}）、error、done（结果）。
说错重来要问模型：按环境变量 CW_LLM_PROVIDER / CW_LLM_URL / CW_LLM_MODEL / CW_LLM_KEY 建（父进程按 设置 › 模型服务 给），
没有就不删说错重来。
输出目录里：<视频名>.mp4、cover.jpg（第一帧）、封面-横版.jpg 和 封面-竖版.jpg（带大字标题，见 covers）、
edit.json（剪辑计划 + 每一处剪了什么）、info.json（标题、原片）。
"""
from __future__ import annotations

import json
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cyber_worker.automation import run_trace
from cyber_worker.engine.ports.llm import LLMUnavailable

from .. import library
from . import agent_trace, arbiter, condense, covers, disfluency, loops, plan, render, signals, whole_sentences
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
NOTHING = 0.1  # 总共剪不到这么多秒就是没有可剪的：不出一份一样的
FILL_STEPS = 10                    # 找放宽多少最多试几次
ASK_OVER = 1.25  # 不是上限的目标：只剩要紧内容、还比目标长出这么多倍，就先问用户，不拿差很远的交差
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
    """说错重来的确认、起封面标题：按环境变量连模型；没配就 None。"""
    look = _look_model()
    return None if look is None else lambda system, user: look(system, user, ())


def _look_model():
    """带图问模型；没配就 None。"""
    from cyber_worker.engine.llm import ask_json
    from cyber_worker.engine.ports.llm import Message
    from cyber_worker.infra.llm.build import from_env
    llm = from_env()
    if llm is None:
        return None
    return lambda system, user, images: ask_json(
        llm, [Message("system", system), Message("user", user, images=images)], think=False, temperature=0)


def _dress(source: Path, done: dict, said: str) -> bool:
    """给剪好的视频配封面。配不成不影响成片。"""
    _say(step="配封面")
    file, title = Path(done["file"]), str(done["title"])
    about = str((library.load_json(source.parent, library.SUMMARY) or {}).get("overall") or "")
    try:
        from cyber_worker.automation.vision.ocr import Ocr
        read, frames = Ocr().read, covers.sample(file)
        try:
            return covers.make(file.parent, frames, title, f"{about}\n{said}".strip(), _ask_model(), _look_model(), read)
        except LLMUnavailable:  # 模型连不上：标题用原来的，画面按清晰度挑
            return covers.make(file.parent, frames, title, "", read=read)
    except Exception as e:  # noqa: BLE001 —— 视频已经剪好了，说一声就行
        _say(step=f"封面没配成：{type(e).__name__}: {e}")
        return False


def _speech(video: Path, models: Path, meter: Meter) -> tuple[list[dict], list[tuple[float, str]], bool]:
    """一句句话和每个字的时间；识别用不了给空（照样按声音和画面剪）。"""
    try:
        from cyber_worker.automation.media.video_brief import audio_of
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


def _whole(video: Path, clips: list[tuple[float, float | None]], duration: float, models: Path,
           taken: Sequence[tuple[float, float]] = (), spoken: bool = False) -> Sequence[tuple[float, float]]:
    """两头挪到整句话的边上，只听两头附近；识别用不了、没有声音就照原来的。
    spoken：时间是按画面量准的，只挪靠说话讲内容的。"""
    spans = [(a, duration if b is None else min(b, duration)) for a, b in clips]
    try:
        from cyber_worker.automation.media.video_brief import audio_of
        from cyber_worker.infra.speech.sense_voice import SenseVoice
        stt = SenseVoice(models, on_progress=lambda text: _say(step=text))
        samples = audio_of(video, stt.sample_rate)
    except Exception as e:  # noqa: BLE001 —— 模型没下好、用不了
        _say(step=f"语音识别用不了：{e}")
        return spans
    if samples is None or not len(samples):
        return spans

    def listen(lo: float, hi: float) -> list[dict]:
        part = samples[int(lo * stt.sample_rate):int(hi * stt.sample_rate)]
        return [{"start": s.start + lo, "end": s.end + lo, "text": s.text} for s in stt.transcribe(part) if s.text]

    return (whole_sentences.align_spoken if spoken else whole_sentences.align)(spans, duration, listen, taken)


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
    return outcome(video, out, p, sentences, meter, speech_ok, target, hard, unsure)


def outcome(video: Path, out: Path, p: plan.Plan, sentences: list[dict], meter: Meter, speech_ok: bool,
            target: float | None = None, hard: bool = False, unsure: Sequence[dict] = ()) -> dict:
    """剪辑计划定好以后：出片，或者先不出片（回 choose 让用户挑、回 nothing 说没有可剪的）。"""
    over = target is not None and p.kept > target * (1 + (0 if hard else condense.MILD)) + LIMIT_SLACK
    if over and unsure:  # 拿不准的几段删了才够：先问用户
        return {"choose": True, "duration": p.duration, "kept": round(p.kept, 1), "target": target, "unsure": list(unsure)}
    if target and p.kept > (target if hard else target * ASK_OVER) + LIMIT_SLACK:  # 只剩核心内容了还超：先不出片，问用户
        return {"choose": True, "duration": p.duration, "kept": round(p.kept, 1), "target": target,
                "core": _core_left(p, sentences)}
    if not target and p.kept > p.duration - NOTHING:
        return {"nothing": True, "duration": p.duration}
    return _finish(video, out, p, _render(video, out, p, meter), speech_ok, target, sentences)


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
    from cyber_worker.automation.media.video_brief import duration_of
    duration = duration_of(video)
    p = plan.only_cuts(duration, _manual(list(manual), duration))
    return p, _render(video, out, p, Meter(ONLY_WEIGHTS))


def keep_only(clips: Sequence[tuple[float, float | None]], duration: float) -> list[tuple[float, float | None]]:
    """只要这几段：反过来算要剪掉哪几段。"""
    cuts: list[tuple[float, float | None]] = []
    at = 0.0
    for a, b in sorted(clips, key=lambda x: x[0]):
        if a > at:
            cuts.append((at, a))
        at = max(at, duration if b is None else b)
    if at < duration:
        cuts.append((at, None))
    return cuts


def _render(video: Path, out: Path, p: plan.Plan, meter: Meter) -> float:
    meter.at("出片", 0, force=True)
    _say(step="出片")
    seconds = render.render(video, p, out / f"{video.stem}.mp4", lambda x: meter.at("出片", x), cover=out / COVER)
    meter.at("出片", 1, force=True)
    return seconds


def _finish(video: Path, out: Path, p: plan.Plan, seconds: float, speech_ok: bool, target: float | None = None,
            sentences: Sequence[dict] = ()) -> dict:
    file = out / f"{video.stem}.mp4"
    data = p.to_json()
    said = [s["text"] for s in sentences if any(a <= s["start"] < b for a, b in p.spans)]  # 剪后还留着的话：起封面标题用
    data["planned"], data["kept"] = data["kept"], round(seconds, 2)  # 片长写出片的实际长度：按计划算的会差一两秒（帧取整）
    (out / EDIT).write_text(json.dumps({**data, "source": str(video.resolve()), "speech_ok": speech_ok, "said": said},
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


def _name(out: Path, title: str) -> None:
    """给成片起自己的名字（剪下来的一段用它的内容）：不起就和原片同名，剪出几条分不清。"""
    info = json.loads((out / INFO).read_text(encoding="utf-8"))
    (out / INFO).write_text(json.dumps({**info, "title": title}, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv: list[str]) -> int:
    only = "--only" in argv
    hard, force, decided = "--max" in argv, "--force" in argv, "--decided" in argv
    keep: list[tuple[float, float]] = []
    manual, clips, rest, i, target, title = [], [], [], 0, None, ""
    taken: list[tuple[float, float]] = []
    while i < len(argv):
        if argv[i] == "--cut" and i + 1 < len(argv):
            manual.append(parse_cut(argv[i + 1]))
            i += 2
            continue
        if argv[i] == "--clip" and i + 1 < len(argv):
            clips.append(parse_cut(argv[i + 1]))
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
        if argv[i] == "--taken" and i + 1 < len(argv):
            a, b = parse_cut(argv[i + 1])
            taken.append((a, float("inf") if b is None else b))
            i += 2
            continue
        if argv[i] == "--title" and i + 1 < len(argv):
            title = argv[i + 1]
            i += 2
            continue
        if argv[i] not in ("--only", "--max", "--force", "--decided", "--whole", "--spoken"):
            rest.append(argv[i])
        i += 1
    video, out = Path(rest[0]).expanduser(), Path(rest[1]).expanduser()
    models = Path(rest[2]) if len(rest) > 2 else Path("user_data/models/speech")
    if not video.is_file():
        _say(error=f"找不到这个视频文件：{video}")
        return 1
    try:
        if clips:
            from cyber_worker.automation.media.video_brief import duration_of
            duration = duration_of(video)
            if "--whole" in argv or "--spoken" in argv:
                _say(step="听两头的话，不切在半句上")
                clips = list(_whole(video, clips, duration, models, taken, "--whole" not in argv))
                if not clips:
                    raise ValueError("避开已经剪过的几段以后，这一段没剩下什么")
            manual, only, target = keep_only(clips, duration), True, None
        quick = only and bool(manual) and not target
        done = make(video, out, models, None if quick else _ask_model(), manual, quick, target, hard, force, keep, decided)
        if clips:
            done["clips"] = clips
        if title:
            _name(out, title)
            done["title"] = title
        if done.get("file"):
            done["cover"] = _dress(video, done, "\n".join((library.load_json(out, EDIT) or {}).get("said") or []))
    except Exception as e:  # noqa: BLE001 —— 子进程：出错告诉父进程一句话
        _say(error=f"{type(e).__name__}: {e}")
        return 1
    _say(done=done)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
