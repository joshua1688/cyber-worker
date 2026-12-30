"""视频简报（video brief）：一个视频 → 分镜图 + 网格图 + 按分镜对好的文字稿，看完就知道视频讲了什么。

  1. 切分镜：缩小解码每一帧，镜头边界检测（automation/vision/shots.py）；
  2. 代表帧：每个分镜取正中间那一帧（原尺寸，过宽的缩到 FRAME_WIDTH）；
  3. 网格图：代表帧按顺序拼成网格图（automation/vision/grid_image.py），格子按平方往上扩，一张最多 36 格，再多平均分成几张；
  4. 文字稿：音轨转成 16 kHz 单声道，语音识别（engine/ports/speech.py 的实现）出一句句带时间的文字，
     每句按开始时间放进它所在的分镜。

在子进程里跑（python -m cyber_worker.automation.media.video_brief 视频 输出目录）：解码用 PyAV，工作室进程不加载它
（和 OpenCV 自带的 FFmpeg 设备库在 macOS 上类名冲突）。stdout 每行 `@cw {JSON}`：{"step": 文字} 进度，
{"done": 结果} 结束，{"error": 文字} 出错。
"""
from __future__ import annotations

import json
import sys
import threading
import time
from bisect import bisect_right
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import ClassVar

import numpy as np

from cyber_worker.automation.media import library, talking_head
from cyber_worker.automation.vision import motion_roi
from cyber_worker.automation.vision.shots import Shot, analyze_size, detect
from cyber_worker.engine import highlights
from cyber_worker.engine.ports.llm import LLM, LLMUnavailable
from cyber_worker.engine.ports.speech import Segment, SpeechToText

EVENT = "@cw "
FRAME_WIDTH = 1280     # 分镜图最宽多少像素
GRAB_WORKERS = 4       # 取分镜画面时并行的解码器个数
JPEG_QUALITY = 90
ROI_SCALE = 2          # 只看一块时，整幅比平常放大几倍再裁


@dataclass
class Brief:
    video: str
    seconds: float
    shots: list[dict] = field(default_factory=list)      # {index, start, end, image, text}
    grids: list[str] = field(default_factory=list)
    transcript: str = ""                                  # 文字稿文件
    speech: bool = False                                  # 有没有识别到说话
    audio: list[dict] = field(default_factory=list)       # 一句句话和没人说话的声音（Segment 的字段）：按台词再核对说话人时用
    roi: list[float] | None = None                        # 画面里一直在变的那一块（录屏、小窗），占整幅的比例；普通视频没有
    note: str = ""                                        # 这次分析有什么没做成（重点台词没挑成），要告诉用户的
    speakers: dict = field(default_factory=dict)          # 认出名字的说话人：{"2": "张总"}；没认出的叫「说话人N」


_SAY = threading.Lock()  # 转文字的线程也会报（台词先交出去）：一行一行地写，不交错


def _say(**kw) -> None:
    line = EVENT + json.dumps(kw, ensure_ascii=False)
    with _SAY:
        print(line, flush=True)


def roi_of(path: Path, seconds: float) -> motion_roi.Box | None:
    """画面里一直在变的那一块（录屏、小窗）；普通视频是 None。"""
    import av
    pairs = []
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        v.thread_type = "AUTO"
        w, h = motion_roi.SIZE
        for a, b in motion_roi.times(seconds):
            c.seek(int(a / v.time_base), stream=v, backward=True)
            first = None
            for f in c.decode(v):
                if f.time is None or f.time < a:
                    continue
                if first is None:
                    first = f.to_ndarray(width=w, height=h, format="rgb24")
                elif f.time >= b:
                    pairs.append((first, f.to_ndarray(width=w, height=h, format="rgb24")))
                    break
    return motion_roi.region(pairs)


def _frames(path: Path, roi: motion_roi.Box | None = None):
    """(秒, 缩小后的 RGB) 逐帧；roi：只看这一块（整幅少缩一点，裁出来的那块才够清楚）。"""
    import av
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        v.thread_type = "AUTO"
        w, h = analyze_size(v.codec_context.width, v.codec_context.height)
        if roi is not None:
            k = min(v.codec_context.width / w, ROI_SCALE)
            w, h = round(w * k), round(h * k)
        left, top, right, bottom = motion_roi.pixels(roi or (0, 0, 1, 1), w, h)
        for f in c.decode(v):
            if f.time is not None:
                img = f.to_ndarray(width=w, height=h, format="rgb24")
                yield float(f.time), np.ascontiguousarray(img[top:bottom, left:right]) if roi is not None else img


def duration_of(path: Path) -> float:
    import av
    with av.open(str(path)) as c:
        if c.duration:
            return c.duration / 1_000_000
        v = c.streams.video[0]
        return float(v.duration * v.time_base) if v.duration else 0.0


def _grab(path: Path, times: list[float]) -> list:
    """一个解码器按时间顺序取每个时间点上（或之后第一帧）的画面，PIL 图片。"""
    import av
    out = []
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        for t in times:
            c.seek(int(max(0.0, t) / v.time_base), stream=v, backward=True)
            pick = None
            for f in c.decode(v):
                pick = f
                if f.time is not None and f.time >= t:
                    break
            img = pick.to_image() if pick is not None else None
            if img is not None and img.width > FRAME_WIDTH:
                img = img.resize((FRAME_WIDTH, round(img.height * FRAME_WIDTH / img.width)))
            out.append(img)
    return out


def keyframes(path: Path, times: list[float], workers: int = GRAB_WORKERS) -> list:
    """取每个时间点的画面：按时间分成几段，几个解码器并行取（解码在 FFmpeg 里，不占 Python 的全局锁）。"""
    from concurrent.futures import ThreadPoolExecutor
    if len(times) <= workers:
        return _grab(path, times)
    size = -(-len(times) // workers)
    chunks = [times[i:i + size] for i in range(0, len(times), size)]
    with ThreadPoolExecutor(len(chunks)) as pool:
        return [img for part in pool.map(lambda ts: _grab(path, ts), chunks) for img in part]


def audio_of(path: Path, rate: int) -> np.ndarray | None:
    """音轨 → 单声道 float32（rate 采样率）；没有音轨返回 None。"""
    import av
    with av.open(str(path)) as c:
        if not c.streams.audio:
            return None
        rs = av.AudioResampler(format="flt", layout="mono", rate=rate)
        parts = [f.to_ndarray().reshape(-1) for fr in c.decode(c.streams.audio[0]) for f in rs.resample(fr)]
    return np.concatenate(parts) if parts else None


def assign(shots: list[Shot], segments: list[Segment]) -> list[list[Segment]]:
    """每句话按开始时间放进它所在的分镜（按 shots 的顺序，一个分镜一组）。"""
    starts = [s.start for s in shots]
    out: list[list[Segment]] = [[] for _ in shots]
    for seg in segments:
        if seg.text:
            out[max(0, bisect_right(starts, seg.start) - 1)].append(seg)
    return out


def spoken(shot: Shot, segments: list[Segment]) -> bool:
    """这个镜头里有没有人在说话（哪怕那句话是上一个镜头开始说的）。"""
    return any(seg.text and seg.start < shot.end and seg.end > shot.start for seg in segments)


def speaker_label(who: int, names: dict | None = None) -> str:
    """说话人的叫法：认出名字用名字，没有就「说话人N」（转写工具的通用写法）。"""
    names = names or {}
    return str(names.get(str(who)) or names.get(who) or f"说话人{who}")


def turns_of(said: list[Segment], main_lang: str, names: dict | None = None) -> list[dict]:
    """一个镜头里的话按说话人切成几段（换人就是下一段），不是主语种时带上语种。"""
    out: list[dict] = []
    for x in said:
        if out and out[-1]["who"] == x.speaker:
            out[-1]["parts"].append(x)
        else:
            out.append({"who": x.speaker, "parts": [x]})
    turns = []
    for t in out:
        parts = t["parts"]
        langs = {p.lang for p in parts if p.lang and p.lang != main_lang}
        turns.append({"who": t["who"], "name": speaker_label(t["who"], names) if t["who"] else "",
                      "text": "".join(p.text for p in parts),
                      "lang": next(iter(langs)) if len(langs) == 1 else ""})
    return turns


def turn_line(t: dict) -> str:
    """「张总（英文）：……」「说话人1：……」：没分说话人就不写，主语种不加括号。"""
    tags = t.get("lang") or ""
    head = (t.get("name") or speaker_label(t["who"]) if t.get("who") else "") + (f"（{tags}）" if tags else "")
    return f"{head}：{t['text']}" if t.get("who") else f"{head}{t['text']}"


def said_text(turns: list[dict]) -> str:
    """一个镜头的那段话（给人看、给模型看都是它）：几个人的话接着写。"""
    return " ".join(turn_line(t) for t in turns)


def fill(rows: list[dict], segments: list[Segment], names: dict | None = None) -> None:
    """按一句句话写好每个镜头的那段话（text / turns / continued）；说话人改过以后再调一次就跟着变。"""
    shots = [Shot(r["index"], r["start"], r["end"]) for r in rows]
    langs = [x.lang for x in segments if x.text and x.lang]
    main_lang = max(set(langs), key=langs.count) if langs else ""
    for r, shot, said in zip(rows, shots, assign(shots, segments), strict=True):
        turns = turns_of(said, main_lang, names)
        r.update(text=said_text(turns), turns=turns, continued=not said and spoken(shot, segments))
        r.pop("sounds", None)


def clock(t: float) -> str:
    """m:ss，一小时以上 h:mm:ss（同视频平台）。"""
    h, rest = divmod(int(t), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def transcript_md(title: str, rows: list[dict], speech: bool) -> str:
    lines = [f"# {title}", ""]
    if not speech:
        lines += ["（视频里没识别到说话）", ""]
    for r in rows:
        span = f"{clock(r['start'])}–{clock(r['end'])}"
        if r.get("talk"):  # 口播：重点从哪句开始讲，后面接着讲的只写时间
            lines.append(f"## {span}" + ("" if r.get("repeat") else f"（分镜 {r['index']}）"))
        elif r.get("repeat"):
            lines.append(f"## {span}（画面又回到镜头 {r['index']}）")
        else:
            same = "，同一个镜头接着拍" if r.get("part", 0) > 1 else ""
            lines.append(f"## 镜头 {r['index']}（{span}{same}）")
        quiet = "（接上一段）" if r.get("continued") else "（没有说话）"
        lines.append(r["text"] or quiet)
        lines.append("")
    return "\n".join(lines)


def transcribe(video: Path, stt: SpeechToText, progress=None) -> list[Segment]:
    samples = audio_of(video, stt.sample_rate)
    if samples is None or not len(samples):
        return []
    return stt.transcribe(samples, progress) if progress is not None else stt.transcribe(samples)


SHARE = 90  # 子进程这边的活占总进度的几成（百分数）


class Meter:
    """分析做到几成（找分镜和转文字同时做，各算一份），隔 EVERY 秒报一次 `@cw {"progress": {pct, stage, eta}}`。
    eta：照已经用的时间按比例估还要几秒（刚开始估不准就不给）。"""

    EVERY = 1.0
    WEIGHTS: ClassVar[dict[str, float]] = {"shots": 0.6, "speech": 0.3, "finish": 0.1}

    def __init__(self, say, speech: bool, clock=time.monotonic) -> None:
        self.say, self.clock = say, clock
        self.parts = {"shots": 0.0, "speech": 0.0 if speech else None, "finish": 0.0}
        self.stage = "找分镜"
        self.start, self.said = clock(), 0.0
        self._lock = threading.Lock()

    def set(self, part: str, done: float, stage: str = "", force: bool = False) -> None:
        with self._lock:
            self.parts[part] = max(self.parts.get(part) or 0.0, min(1.0, done))
            if stage:
                self.stage = stage
            now = self.clock()
            if not force and now - self.said < self.EVERY:
                return
            self.said = now
            pct = self.pct()
            left = (now - self.start) / pct * (1 - pct) if pct >= 0.05 else None
            # 这里做完只算到 SHARE（90%）：后面还有父进程写总结（请模型一次），那一段由它自己报
            self.say(progress={"pct": round(pct * SHARE), "stage": self.stage, "eta": round(left) if left is not None else None})

    def pct(self) -> float:
        weights = {k: w for k, w in self.WEIGHTS.items() if self.parts[k] is not None}
        return sum(self.parts[k] * w for k, w in weights.items()) / sum(weights.values())


NO_MOMENTS = "这个视频画面一直不变，本来要挑几句重点台词做分镜，这次没挑成（{why}），先照画面切的；再分析一次就会重挑"


def grab_size(video: Path) -> tuple[int, int]:
    """画面的（高, 宽）。"""
    import av
    with av.open(str(video)) as c:
        v = c.streams.video[0]
        return int(v.height), int(v.width)


BESIDE = 2   # 复查一段话时，带上前后各几个分句对照


def storyboard(video: Path, segments: list[Segment], seconds: float, llm: LLM, say, step
               ) -> tuple[list[talking_head.Moment], str]:
    """口播：请模型挑几个重点，做成一格格。挑不出来、做不成是空的（照旧按画面切），附一句为什么。"""
    said = [x for x in segments if x.text]
    say(step="画面一直没变、都在说话：挑最精彩的几句")
    try:
        fixed = talking_head.lasting(str(video), seconds)
        began = time.monotonic()
        shown = talking_head.on_screen(str(video), seconds, fixed)
        spoken = sum(any(s.start <= x.at < s.end for x in shown) for s in said)
        frame = grab_size(video)
        choices = talking_head.passages(said, shown if spoken * 2 >= len(said) else None,
                                        talking_head.room_of(*frame), highlights.most_for(seconds))
        looked = time.monotonic()
        around = [("".join(x.text for x in said[max(0, p.clauses[0] - BESIDE):p.clauses[0]]),
                   "".join(x.text for x in said[p.clauses[-1] + 1:p.clauses[-1] + 1 + BESIDE])) for p in choices]
        clean = [k for k, p in enumerate(choices) if not p.clipped]
        chosen = highlights.pick(llm, video.stem, [(said[p.clauses[0]].start, "".join(said[i].text for i in p.clauses))
                                                   for p in choices], seconds, around=around,
                                 first=clean if len(clean) < len(choices) else ())
        picks = [list(choices[k].clauses) for k in chosen]
        say(log=f"数字幕 {looked - began:.0f} 秒，挑重点 {time.monotonic() - looked:.0f} 秒，"
                f"{len(said)} 个分句里 {len(choices)} 段可选，挑了 {len(picks)} 处")
        if not picks:
            return [], NO_MOMENTS.format(why="模型没给出能用的")
        say(step="挑好了，把台词叠到画面上")
        found = talking_head.moments(str(video), said, picks, choices[0].count, highlights.most_for(seconds), fixed, step)
        return found, "" if found else NO_MOMENTS.format(why="台词没叠成")
    except LLMUnavailable as e:
        say(step=f"重点没做成，照画面切分镜：{e}")
        return [], NO_MOMENTS.format(why="连不上模型")
    except Exception as e:  # noqa: BLE001 —— 这一步做不成不该让整个分析失败
        say(step=f"重点没做成，照画面切分镜：{e}")
        return [], NO_MOMENTS.format(why="中间出错了")


def make(video: Path, out: Path, stt: SpeechToText | None, say=lambda **kw: None, shot_model: Path | None = None,
         llm: LLM | None = None) -> Brief:
    """语音识别和找分镜互不相干：识别在后台线程里和找分镜同时做（都在 onnxruntime / FFmpeg 里算，不占全局锁）。
    llm：画面一直不变的口播，用它挑重点台词；没给就照画面切。"""
    from concurrent.futures import ThreadPoolExecutor

    from cyber_worker.automation.vision import grid_image
    out.mkdir(parents=True, exist_ok=True)
    seconds = duration_of(video)
    say(step="找分镜，同时把说的话转成文字" if stt is not None else "找分镜")
    meter = Meter(say, stt is not None)
    pool = ThreadPoolExecutor(1, thread_name_prefix="speech")
    heard = pool.submit(transcribe, video, stt, lambda f: meter.set("speech", f)) if stt is not None else None
    if heard is not None:  # 文字一转完就交出去：按台词核对说话人和切分镜同时做，不用等画面
        heard.add_done_callback(lambda f: f.exception() is None and say(heard=[asdict(x) for x in f.result()]))

    roi = roi_of(video, seconds)

    still = talking_head.Stillness()

    def frames():
        for t, img in _frames(video, roi):
            meter.set("shots", t / seconds if seconds else 0.0, "找分镜")
            still.add(t, img)
            yield t, img

    shots = detect(frames(), seconds, model=shot_model)
    note = ""
    if llm is not None and heard is not None and roi is None and still.same():
        meter.set("shots", 1.0, "转文字", force=True)
        segments = heard.result()
        found: list[talking_head.Moment] = []
        if talking_head.talks(segments, seconds):
            found, note = storyboard(video, segments, seconds, llm, say, lambda k: meter.set("finish", 0.9 * k, "叠台词"))
        if found:
            pool.shutdown()
            meter.set("speech", 1.0)
            return _keep_talk(video, out, found, segments, seconds)
    meter.set("shots", 1.0, "取分镜的画面", force=True)
    unique = [s for s in shots if not s.repeat]
    say(step=f"找到 {len(unique)} 个分镜，取每个分镜的画面")
    images = keyframes(video, [s.keyframe for s in unique])
    library.clear_brief(out)  # 重新分析：上次的结果换掉
    shot_dir = out / library.SHOTS
    shot_dir.mkdir(parents=True, exist_ok=True)
    width = max(2, len(str(len(unique))))
    path_of: dict[int, Path] = {}
    for s, img in zip(unique, images, strict=True):
        p = shot_dir / library.shot_name(s.index, width)
        if img is not None:
            img.convert("RGB").save(p, quality=JPEG_QUALITY)
        path_of[s.index] = p
    say(step="拼网格图")
    meter.set("finish", 0.5, "拼网格图", force=True)
    grids = []
    shown = [(s, img) for s, img in zip(unique, images, strict=True) if img is not None]
    sheets = grid_image.pages([motion_roi.crop(img, roi) for _, img in shown], [s.index for s, _ in shown],
                              times=[s.start for s, _ in shown])
    for i, g in enumerate(sheets, 1):
        p = out / library.grid_name(i, len(sheets))
        g.save(p, quality=JPEG_QUALITY)
        grids.append(str(p))
    if heard is not None and not heard.done():
        say(step="等文字稿")
        meter.set("finish", 0.6, "转文字", force=True)
    segments: list[Segment] = heard.result() if heard is not None else []
    pool.shutdown()
    if heard is not None:
        meter.set("speech", 1.0)
    meter.set("finish", 0.9, "整理文字稿", force=True)
    rows = [{"index": s.index, "start": round(s.start, 2), "end": round(s.end, 2), "image": str(path_of.get(s.index, "")),
             "take": s.take, "part": s.part, "repeat": s.repeat} for s in shots]
    return _write(video, out, seconds, rows, grids, segments, roi, note)


def _keep_talk(video: Path, out: Path, found: list[talking_head.Moment], segments: list[Segment], seconds: float) -> Brief:
    """口播的结果：每个重点一格，存成和别的视频一样的简报。"""
    from PIL import Image

    from cyber_worker.automation.vision import grid_image
    library.clear_brief(out)
    shot_dir = out / library.SHOTS
    shot_dir.mkdir(parents=True, exist_ok=True)
    paths = talking_head.save(found, shot_dir, lambda k: library.shot_name(k, 2), JPEG_QUALITY)
    grids = []
    sheets = grid_image.pages([Image.fromarray(m.image) for m in found], times=[m.start for m in found])
    for i, g in enumerate(sheets, 1):
        p = out / library.grid_name(i, len(sheets))
        g.save(p, quality=JPEG_QUALITY)
        grids.append(str(p))
    rows = talking_head.rows_of(found, paths, segments, seconds)
    return _write(video, out, seconds, rows, grids, segments, None)


def _write(video: Path, out: Path, seconds: float, rows: list[dict], grids: list[str], segments: list[Segment],
           roi: motion_roi.Box | None, note: str = "") -> Brief:
    fill(rows, segments)
    script = out / library.TRANSCRIPT
    talk = any(x.text for x in segments)
    script.write_text(transcript_md(video.stem, rows, talk), encoding="utf-8")
    brief = Brief(str(video), round(seconds, 2), rows, grids, str(script), talk, [asdict(x) for x in segments],
                  list(roi) if roi else None, note)
    (out / library.BRIEF).write_text(json.dumps(asdict(brief), ensure_ascii=False, indent=1), encoding="utf-8")
    return brief


def fetch_shot_model(path: Path) -> Path | None:
    """镜头边界检测模型（TransNetV2）下好了就用；没下（下载要先问用户，由 infra/models 统一下）返回 None（退回内容差分）。"""
    from cyber_worker.infra import models
    return path if models.ready(path.parent.parent, path.parent.name) else None


def main(argv: list[str]) -> int:
    video, out = Path(argv[0]).expanduser(), Path(argv[1]).expanduser()
    models = Path(argv[2]) if len(argv) > 2 else Path("user_data/models/speech")
    shot_model = models.parent / "shots" / "transnetv2.onnx"
    if not video.is_file():
        _say(error=f"找不到这个视频文件：{video}")
        return 1
    stt = None
    try:
        from cyber_worker.infra.speech.sense_voice import SenseVoice
        stt = SenseVoice(models, on_progress=lambda text: _say(step=text))
    except Exception as e:  # noqa: BLE001 —— 识别用不了照样出分镜和网格图，结果里说明
        _say(step=f"语音识别用不了：{e}")
    try:
        from cyber_worker.infra.llm.build import from_env
        brief = make(video, out, stt, say=_say, shot_model=fetch_shot_model(shot_model), llm=from_env())
    except Exception as e:  # noqa: BLE001 —— 子进程：出错告诉父进程一句话
        _say(error=f"{type(e).__name__}: {e}")
        return 1
    _say(done={**asdict(brief), "speech_ok": stt is not None})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
