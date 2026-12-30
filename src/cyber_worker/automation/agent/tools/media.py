"""视频：下载、分析、找片段、剪辑、视频库"""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
import traceback
import unicodedata
import urllib.parse
from contextlib import suppress
from dataclasses import asdict, replace
from pathlib import Path

from cyber_worker.automation.agent.jobs import (
    job_progress,
)
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import (
    Job,
    Run,
)
from cyber_worker.automation.agent.tools import clip
from cyber_worker.automation.agent.tools.clip_cut import ClipCutTools
from cyber_worker.automation.agent.tools.which_video import WhichVideoTools
from cyber_worker.automation.media import library
from cyber_worker.automation.media.auto_edit import removals
from cyber_worker.automation.vision import motion_roi
from cyber_worker.automation.workers import Worker
from cyber_worker.engine import choice, planner
from cyber_worker.engine.links import find_links
from cyber_worker.engine.ports.llm import LLMCancelled
from cyber_worker.engine.units import file_size
from cyber_worker.engine.video_find import FOUND_RULE, Hit

VIDEO_ROW_MAX = 80  # 列视频时每条简介最多几个字：总结的头一句


HUMAN_CHECK = "解析网站要人机验证，后台过不去"  # parse_service.HUMAN_CHECK（子进程里报上来的那句）


HUMAN_CHECK_HINT = ("。换用你自己的浏览器做：open {page}（不带 background，用户要看着），把 {link} 填进贴链接的输入框、点解析；"
                    "解析出来的视频地址（s1 这样的编号）用 download_file 下，之前选了分析就下好以后 video_brief")


ANALYSED_SHOWN = 8  # 视频名没对上时，把做过分析的这么多个告诉模型
VIDEO_CMD = ["-m", "cyber_worker.automation.media.video_brief"]  # 视频简报（分镜 + 网格图 + 文字稿）的子进程入口


EDIT_CMD = ["-m", "cyber_worker.automation.media.auto_edit"]  # 自动精剪的子进程入口


# 自动剪辑剪掉的每一类：给模型和页面看的叫法（页面另有自己的一份，assistant.js EDIT_KINDS）
EDIT_KINDS = {"pause": "停顿", "head": "片头空白", "tail": "片尾空白", "fast_forward": "快进", "idle": "空闲",
              "hesitation": "卡壳", "filler_only": "口头禅", "retake": "说错重来", "manual": "你说剪掉的",
              "condense": "不太重要的", "wait": "等模型", "retry": "没成重来", "burst": "连着操作加速", "loop": "打转"}


VIDEO_OUT = Path("user_data/videos")  # 视频帮手下载、分析的视频（工作室给 video_dir；项目自己的文件夹，不要系统文件夹权限）


FETCH_CMD = ["-m", "cyber_worker.automation.media.video_fetch"]  # 下载视频的子进程入口


_WEB_LINK = re.compile(r"https?://\S+$", re.I)


BRIEF_MAX = 4000  # 交给模型的文字稿最多这么多字（太长的视频后面省略，完整的在文字稿文件里）


def url_label(url: str) -> str:
    """链接的简称（帮手栏上）：网站名。"""
    host = re.sub(r"^www\.", "", re.sub(r"^https?://", "", url, flags=re.I).split("/")[0])
    return host.split(".")[0] or "视频"


def pick_label(c: dict) -> str:
    """网页里找到的一个视频，给人看的一句：1080p · 12:34 · 386 MB。"""
    size = int(c.get("bytes") or 0)
    bits = [library.res_label(c.get("width") or 0, c.get("height") or 0), clock(float(c.get("seconds") or 0)),
            library.size_text(size) if size else ""]
    return " · ".join(b for b in bits if b)


def fetch_text(done: dict) -> str:
    """下载的结果交给模型：文件在哪、时长、清晰度、大小。"""
    sec = round(float(done.get("seconds") or 0))
    size = library.size_text(int(done.get("bytes") or 0))
    res = library.res_label(done.get("width") or 0, done.get("height") or 0)
    sharp = f"清晰度 {res}，" if res else ""
    return (f"下好了：「{done.get('path')}」，时长 {sec // 60} 分 {sec % 60} 秒，{sharp}大小 {size}"
            + ("" if done.get("audio", True) else "，没有声音")
            + (f"。{done['note']}（这句要告诉用户）" if done.get("note") else "")
            + "。用户还要知道视频讲了什么，就接着用 video_brief（path 填这个文件）；只要下载就用 finish 告诉用户文件在哪")


_THEN_DO = re.compile(r"剪|截|裁|做成|拼|发|存|导出")  # 找到以后还有事要做：不能拿找到的回答直接交差
# 用户要的是做出来的东西
_THEN_MAKE = re.compile(r"剪(?:成|出|下|掉|辑|短|细|一)[^，。；\n]{0,8}|(?:做|拼|合)成[^，。；\n]{0,8}|导出")


def talk_joined(rows: list[dict]) -> list[dict]:
    """口播的分镜：同一个重点分成几行的话并回一格（卡片上一格一条）；别的视频原样。"""
    out: list[dict] = []
    for r in rows:
        if r.get("talk") and r.get("repeat") and out:
            last = out[-1]
            out[-1] = last | {"end": r.get("end"), "text": (last.get("text") or "") + (r.get("text") or ""),
                              "turns": [*(last.get("turns") or []), *(r.get("turns") or [])]}
        else:
            out.append(r)
    return out


def video_card(done: dict, out: Path, root: Path, summary: dict | None) -> dict:
    """视频分析的结果卡片：页面上画网格图、每个分镜说的话、总结，点开看大图。图片路径都相对视频文件夹 root。"""
    def rel(path: str) -> str:
        try:
            return Path(path).resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            return ""

    shots = [{"n": r.get("index"), "start": r.get("at", r.get("start")) or 0, "text": r.get("text") or "",
              "turns": r.get("turns") or [],
              "continued": bool(r.get("continued")), "repeat": r.get("repeat"),
              "image": "" if r.get("repeat") else rel(r.get("image") or "")}  # 重复的画面不单独算一个分镜
             | ({"quotes": r["quotes"], "frame": rel(r.get("frame") or "")} if r.get("quotes") else {})
             for r in talk_joined(done.get("shots") or [])]
    return {"kind": "video", "title": Path(done.get("video") or out.name).stem, "seconds": done.get("seconds") or 0,
            "folder": rel(str(out)), "speech": bool(done.get("speech")), "speech_ok": bool(done.get("speech_ok", True)),
            "shots": shots, "grids": [g for g in (rel(x) for x in done.get("grids") or []) if g], "summary": summary}


def edit_card(done: dict, out: Path, root: Path) -> dict:
    """自动剪辑的结果卡片：剪前剪后、省多少、时间条上每一处（剪后的第几秒、哪一类）、各类几处。
    id 是 edits 下的文件夹（相对路径），核对视图按它取完整的剪辑计划。"""
    try:
        plan = json.loads((out / "edit.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        plan = {}
    try:
        rel = out.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        rel = out.name
    marks = [[r.get("out", 0), r.get("kind", "")] for r in removals.of_plan(plan)]
    return {"kind": "edit", "id": rel, "title": done.get("title") or out.name, "duration": done.get("duration") or 0,
            "kept": done.get("kept") or plan.get("kept") or 0, "counts": done.get("counts") or {}, "marks": marks}


def clock(t: float) -> str:
    """m:ss，一小时以上 h:mm:ss（同视频平台）。"""
    h, rest = divmod(int(t), 3600)
    m, sec = divmod(rest, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def name_clue(title: str) -> str:
    """线索：视频的名字是程序起的。模型看懂了内容，猜用户下一句时会用到，不替用户改。"""
    if not library.auto_named(title):
        return ""
    return (f"\n（线索：「{title}」这个名字是下载时自动起的，不是视频的真标题。可以按内容改个名；"
            "不用在回答里提，也不要替用户改）")


HIT_SAID = 1500  # 找到的镜头说的话一共给模型多少字（按找到几处平分）


AROUND_BEFORE, AROUND_AFTER, AROUND_MAX = 1, 2, 160  # 找到的镜头前后各带几个镜头说的话、最多几个字


def around(brief: dict, shot: int) -> str:
    """找到的那个镜头前后说的话（sentence-window retrieval）：原因、答案常在下一句（「被赶出来了」→ 下一句才说为什么）。"""
    rows = [r for r in brief.get("shots") or [] if not r.get("repeat") and r.get("index") is not None]
    at = next((i for i, r in enumerate(rows) if int(r["index"]) == shot), None)
    if at is None:
        return ""
    said = lambda part: "".join(str(r.get("text") or "") for r in part).strip()[:AROUND_MAX]  # noqa: E731
    before, after = said(rows[max(0, at - AROUND_BEFORE):at]), said(rows[at + 1:at + 1 + AROUND_AFTER])
    return (f"；前一句：{before}" if before else "") + (f"；后面接着说：{after}" if after else "")


SPAN_SAID = 600  # 一段里说的话最多给多少字（段少时）；段多时按段数分（数次数、列出场时不用每句都看）


def span_said(hits: list, brief: dict, spans: int) -> str:
    """连成一段的几个镜头说的话：整段都给（要点常在第二、三个镜头里），再带上这段之后接着说的。"""
    room = max(60, SPAN_SAID // max(1, spans))
    said = "".join(h.said for h in hits if h.said).strip()[:room]
    tail = around(brief, hits[-1].shot).partition("；后面接着说：")[2][:room // 3] if spans <= 3 else ""
    return (f"；说的话：{said}" if said else "") + (f"；后面接着说：{tail}" if tail else "")


def speech_clue(brief: dict) -> str:
    """线索：文字稿识别得很差（多半是音乐、或没认出来的语言），台词里找不到不是因为没说。"""
    if not library.speech_poor(brief):
        return ""
    return ("\n（线索：这个视频的文字稿几乎没识别出来（多半是音乐或没认出来的语言），按台词找不到不代表没说。"
            "别再按台词反复找：照实告诉用户文字稿没识别出来，看画面能答就答，答不了就提议上网查）")


def brief_text(done: dict, out: Path) -> str:
    """视频简报的结果交给模型：多少分镜、文件在哪、每个镜头说了什么（太长截断）。"""
    shots = done.get("shots") or []
    count = len([r for r in shots if not r.get("repeat")])
    head = (f"{count} 个分镜，视频 {round(float(done.get('seconds') or 0))} 秒。文件夹：{out}"
            f"（分镜图在「{library.SHOTS}」里，网格图 {len(done.get('grids') or [])} 张，文字稿「{library.TRANSCRIPT}」）。")
    if not done.get("speech_ok"):
        head += "语音识别用不了，没有文字稿。"
    elif not done.get("speech"):
        head += "视频里没识别到说话。"
    if done.get("note"):
        head += f"（告诉用户：{done['note']}。）"
    if any(r.get("quotes") for r in shots):
        head += ("这是一个人对着镜头讲、画面不变的视频：每个分镜是一个重点，图上叠着那几句原话。各分镜的重点："
                 + "；".join(f"{r.get('index')}「{' '.join(r['quotes'])}」" for r in shots if r.get("quotes")) + "。")
    lines = []
    for r in shots:
        said = r.get("text") or ("（接上一段）" if r.get("continued") else "（没有说话）")
        name = f"又回到镜头{r.get('index')}的画面" if r.get("repeat") else f"镜头{r.get('index')}"
        if r.get("talk") and r.get("repeat"):
            name = f"镜头{r.get('index')}接着讲"
        lines.append(f"{name}（{clock(r.get('start') or 0)}–{clock(r.get('end') or 0)}）：{said}")
    body = "\n".join(lines)
    if len(body) > BRIEF_MAX:
        body = body[:BRIEF_MAX] + "\n……（后面省略，完整的在文字稿里）"
    return head + "\n每个镜头说了什么：\n" + body


def video_row(item) -> dict:
    """视频页下载队列里助手下的那一项 → 卡片上的一行（和文件同一张卡片）。"""
    status = {"done": "done", "failed": "failed", "stopped": "stopped"}.get(item.status, "going")
    url = str(getattr(item, "url", "") or "")
    return {"id": f"v-{item.id}", "name": getattr(item, "name", "") or getattr(item, "title", "") or "视频", "kind": "video",
            "ext": "MP4", "size": getattr(item, "total", 0) or -1, "got": getattr(item, "got", 0), "status": status,
            "path": str((getattr(item, "_done", None) or {}).get("path") or ""), "error": getattr(item, "error", ""),
            "site": urllib.parse.urlparse(url).hostname or ""}


# 交还给助手时它收到的话（在等你回答时就是回答）：你输入的东西它看不到，也不用问
LYRICS_LABEL = "♪ 歌词"  # 背景歌曲唱的：文字稿里不当成一个说话人


def name_key(text: str) -> str:
    """比视频名用：全角半角、大小写统一，括号、标点、空格都去掉（模型把「「小白」…」写成「【小白】…」也算同一个）。"""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum())


# 视频帮手在忙时又来的视频活：排队，一个做完再做下一个（轮到时由模型定怎么做，拿不准再问）
_VIDEO_WORDS = re.compile(r"下载|下下来|分析|分镜|文字稿|视频")


BACKFILL_QUIET, BACKFILL_TICK = 60.0, 5.0  # 补写总结：你多久没说话才开始、每补一个歇多久


HIT_ROWS = 3  # 找到的超过这么多处：交给 show（拼图）给用户看，不一处一行



DOWNLOADING = "⬇️ 正在下载"  # 聊天软件状态消息第一行：真在下（有字节了）才这么写


class MediaTools(ClipCutTools, WhichVideoTools):
    """LiveRunner 的一部分（mixin）：视频：下载、分析、找片段、剪辑、视频库"""

    @staticmethod
    def _video_task(text: str) -> bool:
        """视频的活：带链接，只有链接或者说了下载、分析这类。"""
        return bool(find_links(text)) and (planner.only_input(text) or bool(_VIDEO_WORDS.search(text)))

    def _video_busy(self, busy: list[Worker]) -> bool:
        """有视频帮手在忙（已经在下、在分析，或者正在想怎么做一个视频的活）。"""
        return any(w.kind == "video" or self._video_task(w.run.text) for w in busy if not w.stopping)

    def _queue_video(self, text: str, persona: str) -> tuple[str, str]:
        with self._lock:
            self._video_queue.append((text, persona))
            self.queued_as, self.queued_place = text, len(self._video_queue) + 1
            self.version += 1
        self._tell_pages("queued")
        return "", "queued"

    def _next_video(self) -> None:
        """一个视频帮手做完了：排着队的视频活取下一个，派视频帮手去做。"""
        with self._lock:
            if not self._video_queue or self._video_busy(self._busy()):
                return
            text, persona = self._video_queue.pop(0)
            self.version += 1
        self._spawn(text, persona, kind="video")

    def _start_video(self, run: Run, d) -> str:
        """视频简报：一个视频拆成分镜图、网格图、按分镜对好的文字稿。后台任务：开了就返回编号，做完发完成通知。"""
        one, taken = self._which_video(run, "video_brief", str(d.args.get("path", "")))  # 名字、说法、路径都行；对上好几个就问
        if one is None:
            return taken
        video = one.path
        root = self.video_dir or VIDEO_OUT
        out = library.brief_dir(root, video)  # 视频库里的放进它自己的文件夹；别处的视频在库里建同名文件夹放结果
        models = str(self.speech_models or Path("user_data/models/speech"))
        early: dict = {}

        def heard(audio: list[dict]) -> None:
            """台词先转好了（画面还在切）：马上在后台按台词核对说话人，分析做完时直接用结果。"""
            said = [a for a in audio if a.get("text")]
            early["thread"] = threading.Thread(target=lambda: early.update(result=self._ask_speakers(said)),
                                               daemon=True, name="speaker-fix")
            early["thread"].start()

        def told(done: dict) -> str:
            """分析完：按台词核对说话人、写总结（模型），结果卡片挂到这次任务上（聊天里直接看），模型拿到文字版。"""
            summary = None
            self._check_speakers(run, done, out, video.stem, early)
            if self.summarize is not None:
                job_step = run.steps[-1] if run.steps else None
                if job_step is not None:
                    job_step.think = "写总结"
                    job_step.progress = {"pct": 95, "text": "正在写总结"}  # 请模型一次，没有真进度：停在这里，写完就收
                    self._touch()
                try:
                    summary = self.summarize(video.stem, done.get("shots") or [], float(done.get("seconds") or 0),
                                             library.silent_grids(done))
                except Exception:  # noqa: BLE001 —— 总结写不成，卡片照样出
                    traceback.print_exc()
            if summary:
                with suppress(OSError):  # 存进视频文件夹：以后问「讲了什么」直接读
                    library.save_json(out, library.SUMMARY, summary)
            with self._lock:
                run.cards.append(video_card(done, out, root, summary))
                self.version += 1
            self._last_brief = out
            text = brief_text(done, out)
            if summary:
                text += "\n总结（会单独显示在聊天里）：" + summary["overall"]
            text += name_clue(video.stem) + speech_clue(done)
            return text + ("\n总结和分镜卡片会接在你的回答后面显示："
                           "finish 只用一两句话说分析好了、讲的是什么，不要再重抄每段话，也不要说卡片在上面还是下面")

        again = bool(d.args.get("again"))
        # 分析过、只是那时还不存总结：只补写总结，不重切分镜
        if not again and (had := self._brief_without_summary(out, video)) is not None:
            self._begin(run, f"整理视频「{library.title_of(video)}」的总结", d.think)
            return told(had)
        if not again and (done := self._brief_done(out, video)) is not None:
            # 分析过了：直接把现成的分镜卡片拿出来（聊天窗口里和推送里都有），说「重新分析」才重切
            self._begin(run, f"拿出视频「{library.title_of(video)}」的分镜和文字稿", d.think)
            summary = library.load_json(out, library.SUMMARY)
            with self._lock:
                run.cards.append(video_card(done, out, root, summary if isinstance(summary, dict) else None))
                self.version += 1
            self._last_brief = out
            return ("这个视频之前分析过，现成的分镜和文字稿已经做成卡片，接在你的回答后面显示（不用重新分析；"
                    "用户明说要重新分析才带 again: true 再调一次）。\n" + brief_text(done, out)
                    + (f"\n总结：{summary['overall']}" if isinstance(summary, dict) and summary.get("overall") else "")
                    + "\nfinish 只用一两句话说讲的是什么，不要重抄每段话，也不要说卡片在上面还是下面")
        self._found.pop(str(out), None)  # 重新分析：镜头号变了，找过的结果作废（文件由分析子进程清掉）
        self._need_models(run, ("shots", "speech", "speakers"), "视频分析",
                          "照样切分镜（准确度差一点），说的话这次不转成文字、不分谁在说")
        told.heard = heard
        env = self.llm_env() if callable(self.llm_env) else None  # 口播要挑重点台词：子进程按设置里的模型连
        return self._media_job(run, d, "video_brief", f"分析视频「{library.title_of(video)}」", library.title_of(video),
                               [*VIDEO_CMD, str(video), str(out), models], told, "完成通知里有分镜和文字稿",
                               child=lambda job, tool, cmd, tld: self._media_child(job, tool, cmd, tld, env)) + taken

    def _start_edit(self, run: Run, d) -> str:
        """自动剪辑：停顿缩短，去掉卡壳（嗯、呃）、整句口头禅、说错重来的半句，录屏里没变化的长空闲快进；
        剪好的另存进「剪好的视频」（user_data/edits），原片不动。后台任务：开了就返回编号，做完发完成通知。"""
        one, taken = self._which_video(run, "video_edit", str(d.args.get("path", "")),
                                       what=str(d.args.get("what") or ""))
        if one is None:
            return taken
        video = one.path
        root = library.edits_root(Path(self.video_dir or VIDEO_OUT))
        out = library.folder_for(root, library.safe_name(library.title_of(video)))
        if d.args.get("clip") or d.args.get("what") or d.args.get("clips"):
            return self._start_clip(run, d, video, root) + taken
        models = str(self.speech_models or Path("user_data/models/speech"))
        if not (d.args.get("cuts") and d.args.get("only", True) and not d.args.get("target")):  # 只剪口述的几段：不用听说话
            self._need_models(run, ("speech",), "自动剪辑", "照样按声音和画面剪，这次剪不了语气词、结巴和说错重来")

        def told(done: dict) -> str:
            if done.get("nothing"):
                if out.is_dir() and not any(out.iterdir()):
                    out.rmdir()  # 给成片备的空文件夹
                return ("没有可剪的：没找到长停顿、卡壳和说错重来的地方，所以没有另存一份，原片没动。照实告诉用户；"
                        "用户想要更短，可以说要剪到多长（video_edit 的 target）")
            if done.get("choose") and done.get("unsure"):  # 有几段模型拿不准、删了才够时长：没出片，问用户
                rows = "\n".join(f"- {clock(r['from'])}–{clock(r['to'])}（剪后占 {round(r['save'])} 秒）：{r['text']}"
                                  + (f"（{r['why']}）" if r.get("why") else "") for r in done["unsure"])
                return (f"没出片：确定多余的已经删了，现在 {clock(round(float(done.get('kept') or 0)))}，"
                        f"要的是 {clock(round(float(done.get('target') or 0)))}。下面这几段拿不准该不该删：\n{rows}\n"
                        "用 ask_user 问用户：about 照上面列出这几段（时间 + 在做什么），选项给「这几段都删」「都留着」，"
                        "用户也可以只点名删其中几段。问完重新 video_edit：target、limit 照旧，要删的写进 cuts、要留的写进 keep，"
                        "only 写 false，decided 写 true")
            if done.get("choose"):  # 上限压不下来：没出片，问用户怎么办
                said = "；".join(f"「{t}」" for t in done.get("core") or [])
                return (f"没出片：按要紧程度删完、没说话的部分也快进了，还剩 {clock(round(float(done.get('kept') or 0)))}，"
                        f"比要的 {clock(round(float(done.get('target') or 0)))} 长。剩下的都是要紧内容"
                        + (f"（比如 {said}）" if said else "") + "。\n用 ask_user 问用户挑一个："
                        f"保留要紧内容、出来 {clock(round(float(done.get('kept') or 0)))}（重新 video_edit，target 写这个时长）；"
                        "或者硬压到要的时长、要紧的也删一些（重新 video_edit，limit 和 force 都写 true）")
            card = edit_card(done, Path(done.get("out") or out), root)
            with self._lock:
                run.cards.append(card)
                self.version += 1
            if callable(self.on_edit):
                self.on_edit()
            counts = "、".join(f"{EDIT_KINDS.get(k, k)} {n} 处" for k, n in (done.get("counts") or {}).items()) or "没有可剪的"
            retakes = "".join(f"\n删掉的说错重来：「{t}」" for t in (done.get("retakes") or [])[:3])
            saved = float(done.get("duration") or 0) - float(done.get("kept") or 0)
            goal = ""
            if done.get("target"):
                tempo = float(done.get("tempo") or 1)
                over = float(done.get("kept") or 0) - float(done["target"])
                sped = f"整体加速到 {tempo:g} 倍（声音不变调）补了差额；" if tempo > 1 else ""
                short = f"还比目标长 {round(over)} 秒：剩下的都是要紧内容，再删就伤内容了，照实告诉用户" if over > 5 else "到了"
                goal = f"\n目标 {clock(round(float(done['target'])))}；{sped}{short}"
            return (f"剪好了：{clock(round(float(done.get('duration') or 0)))} → {clock(round(float(done.get('kept') or 0)))}"
                    f"（省 {round(saved)} 秒）。剪了：{counts}。{retakes}{goal}\n剪好的在视频页「剪好的视频」里，原片没动。"
                    "结果卡片会接在你的回答前面（有时间条、各类几处、看剪后的、核对剪了哪里）："
                    "finish 只用一两句话说剪好了、主要剪了什么，不要再列每一处，也不要说卡片在上面还是下面"
                    + ("" if done.get("speech_ok", True) else "\n这次语音识别用不了，只按声音和画面剪了停顿和空闲"))

        env = self.llm_env() if callable(self.llm_env) else None  # 说错重来要问模型：子进程按设置里的模型连
        cuts = d.args.get("cuts") or []  # 口述要剪的几段（检查时已换成秒；None = 剪到结尾）
        flags = [x for a, b in cuts for x in ("--cut", f"{a:g}-{'end' if b is None else f'{b:g}'}")]
        only = bool(cuts) and d.args.get("only", True)
        flags += ["--only"] if only else []
        target = d.args.get("target")
        flags += ["--target", f"{target:g}"] if target else []
        flags += ["--max"] if target and d.args.get("limit") else []
        flags += ["--force"] if target and d.args.get("force") else []
        flags += [x for a, b in (d.args.get("keep") or []) for x in ("--keep", f"{a:g}-{'end' if b is None else f'{b:g}'}")]
        flags += ["--decided"] if target and d.args.get("decided") else []
        shown = library.title_of(video)  # 给人看的名字：助手的录像用录像的名字（做的那件事），不用文件名
        name = (f"剪掉{len(cuts)}段「{shown}」" if only
                else f"压到{clock(round(target))}「{shown}」" if target else f"自动剪辑「{shown}」")
        return taken + self._media_job(run, d, "video_edit", name, shown,
                               [*EDIT_CMD, str(video), str(out), models, *flags], told, "完成通知里有剪了多少、剪了什么",
                               child=lambda job, tool, cmd, tld: self._media_child(job, tool, cmd, tld, env))

    def _ask_speakers(self, said: list[dict]) -> tuple | None:
        """问模型按台词核对说话人、认名字、认歌词；只有一个人、没接模型、出错给 None（照音色分的用）。"""
        if self.fix_speakers is None or len({a.get("speaker") for a in said if a.get("speaker")}) < 2:
            return None
        try:
            return self.fix_speakers(said)
        except Exception:  # noqa: BLE001 —— 核对不成，照音色分的用
            traceback.print_exc()
            return None

    def _check_speakers(self, run: Run, done: dict, out: Path, title: str, early: dict | None = None) -> None:
        """音色拿不准的句子按台词核对（一问一答、称呼、接话），认名字、认歌词；改了就重写每个镜头的话、brief.json、文字稿。
        early：台词先转好时已经在后台问了，这里等它；没有就现在问。"""
        audio = done.get("audio") or []
        said = [a for a in audio if a.get("text")]
        if self.fix_speakers is None or len({a.get("speaker") for a in said if a.get("speaker")}) < 2:
            return
        job_step = run.steps[-1] if run.steps else None
        if job_step is not None:
            job_step.think = "按台词核对谁在说话、认名字、认歌词"
            job_step.progress = {"pct": 92, "text": "正在核对谁在说话"}
            self._touch()
        if early and early.get("thread") is not None:
            early["thread"].join()
            got = early.get("result")
        else:
            got = self._ask_speakers(said)
        changes, names, lyrics = got or ({}, {}, set())
        if self.name_speakers is not None:  # 叫法：名字 / 身份，要区分的看画面，再按声音补「男」「女」
            with suppress(Exception):
                names = self.name_speakers(said, names, lyrics, done.get("shots") or [])
        if not changes and not names and not lyrics:
            return
        names = {**names, **{str(v): LYRICS_LABEL for v in lyrics}}  # 背景歌曲的歌词：不当说话人
        from cyber_worker.automation.media import video_brief
        from cyber_worker.engine.ports.speech import Segment
        for i, to in changes.items():
            said[i]["speaker"] = to
        done["speakers"] = names
        video_brief.fill(done.get("shots") or [], [Segment(**a) for a in audio], names)
        with suppress(OSError):
            library.save_json(out, library.BRIEF, {k: v for k, v in done.items() if k != "speech_ok"})
            (out / library.TRANSCRIPT).write_text(
                video_brief.transcript_md(title, done.get("shots") or [], bool(done.get("speech"))), encoding="utf-8")

    def backfill_summaries(self, stop: threading.Event, quiet: float = BACKFILL_QUIET, tick: float = BACKFILL_TICK) -> int:
        """以前分析、那时还不存总结的视频：趁没事干、你一阵子没说话，一个个补写总结（后台建索引）。
        有了总结，按内容找视频（「海贼王那个」）、问讲了什么才答得上。返回补了几个。"""
        done, skipped = 0, set()  # 这次补不上的：跳过，下次启动再试
        while not stop.is_set():
            with self._lock:
                busy = bool(self._busy())
            idle = not busy and time.monotonic() - self._said_at >= quiet
            todo = next((f for f in self._analysed() if not (f / library.SUMMARY).exists() and f not in skipped),
                        None) if idle else None
            if self.summarize is None or (todo is None and idle):
                return done
            if todo is None:
                stop.wait(tick)
                continue
            brief = library.load_json(todo, library.BRIEF) or {}
            try:
                with self.idle_ask():
                    got = self.summarize(Path(str(brief.get("video") or todo.name)).stem, brief.get("shots") or [],
                                         float(brief.get("seconds") or 0), library.silent_grids(brief))
            except LLMCancelled:  # 给你的事让路：空下来再补这一个
                stop.wait(tick)
                continue
            except Exception:  # noqa: BLE001 —— 补不上这一个就跳过，下次启动再试
                traceback.print_exc()
                got = None
            if got:
                library.save_json(todo, library.SUMMARY, got)
                done += 1
            else:
                skipped.add(todo)
            stop.wait(tick)
        return done

    @staticmethod
    def _brief_done(out: Path, video: Path) -> dict | None:
        """这个视频已经分析好了（分析结果在、对得上这个视频）：返回分析结果；没有就 None。"""
        brief = library.load_json(out, library.BRIEF)
        if not brief or Path(str(brief.get("video") or "")).name != video.name or not brief.get("shots"):
            return None
        return {**brief, "speech_ok": bool(brief.get("speech", True))}

    def _brief_without_summary(self, out: Path, video: Path) -> dict | None:
        """这个视频的分析结果在、总结不在（存总结以前分析的）：返回分析结果（和分析子进程交回来的一样）；别的情况 None。"""
        if self.summarize is None or (out / library.SUMMARY).exists():
            return None
        brief = library.load_json(out, library.BRIEF)
        if not brief or Path(str(brief.get("video") or "")).name != video.name or not brief.get("shots"):
            return None
        return {**brief, "speech_ok": bool(brief.get("speech", True))}

    def _found_in(self, folder: Path, brief: dict) -> dict:
        """这个视频里找全过的 {找什么: [Hit]}：先看内存，没有就读视频文件夹里的 found.json（重启后也在）。"""
        key = str(folder)
        if key not in self._found:
            images = {int(r["index"]): r.get("image") or "" for r in brief.get("shots") or []
                      if r.get("index") is not None and not r.get("repeat")}
            saved = library.load_json(folder, library.FOUND) or {}
            if saved.get("rule") != FOUND_RULE:  # 以前的做法找的：重新找
                saved = {}
            self._found[key] = {what: [Hit(**h, image=images.get(int(h["shot"]), "")) for h in hits]
                                for what, hits in saved.items()
                                if isinstance(hits, list) and all(int(h.get("shot", -1)) in images for h in hits)}
        return self._found[key]

    @staticmethod
    def _keep_found(folder: Path, found: dict) -> None:
        """找全的结果存进视频文件夹（图片路径不存：改名时会变，读的时候按镜头号从 brief.json 补）。"""
        data = {what: [{k: v for k, v in asdict(h).items() if k != "image"} for h in hits] for what, hits in found.items()}
        data["rule"] = FOUND_RULE
        with suppress(OSError):
            library.save_json(folder, library.FOUND, data)

    def _analysed(self) -> list[Path]:
        """做过视频分析的视频文件夹，新的在前（最近分析的排第一）。"""
        root = Path(self.video_dir or VIDEO_OUT)
        briefs = sorted(library.briefs(root), key=lambda f: f.stat().st_mtime, reverse=True)
        return [f.parent for f in briefs]

    def _guessed_video(self, folder: Path, named: str, what: str) -> str:
        """没写视频、按刚才在聊的那个找时：要找的东西它里面根本没提到，就说出来，并点出提到它的别的视频。"""
        if named.strip() or not what.strip() or what.strip() in library.words_of(folder):
            return ""
        others = [f.name for f in library.by_content(Path(self.video_dir or VIDEO_OUT), what.strip()) if f != folder]
        return (f"（没写视频，按刚才在聊的「{folder.name}」找的，它里面没提到「{what}」"
                + (f"；名字、总结或文字稿提到它的有：{'、'.join(others[:3])}，要找的多半在那里，video 写它再找" if others
                   else "；要是问的不是这个视频，video 写那个视频；视频里不会有的事实用 web_search")
                + "）")

    def _other_videos(self, run: Run, folder: Path, named: str) -> str:
        """用户的叫法（「讲电脑的那个」）对得上好几个视频：这次找的是其中一个，回答时要说找的是哪个、还有哪些。"""
        named = named.strip()
        asked, listed = run.candidates
        run.candidates = ("", [])
        if folder.name in listed and len(listed) > 1:  # 上一次按叫法列出了好几个，这次挑了其中一个
            named = asked
            others = [x for x in listed if x != folder.name]
            return (f"（「{named}」对得上的视频不止一个，这次找的是「{folder.name}」，另外还有：{'、'.join(others[:3])}。"
                    "回答开头说一句你找的是哪个、另外还有哪几个，用户好换）")
        if not named or named == folder.name:
            return ""
        root = Path(self.video_dir or VIDEO_OUT)
        fits = [f for f in library.briefs(root) if name_key(named) and name_key(named) in name_key(f.parent.name)]
        fits = [f.parent for f in fits] or library.by_content(root, named)
        others = [f.name for f in fits if f != folder]
        if not others:
            return ""
        return (f"（「{named}」对得上的视频不止一个，这次找的是「{folder.name}」，另外还有：{'、'.join(others[:3])}。"
                "回答开头说一句你找的是哪个、另外还有哪几个，用户好换）")

    def _video_rows(self, want, covers: bool = False, fields=None) -> list[dict]:
        """show list 的 videos：all = 全部下载的视频，否则是名字列表；每条 = 名字 + 总结的头一句（没分析过就说一声），
        covers 再带上封面。"""
        videos = library.videos(Path(self.video_dir or VIDEO_OUT))
        names = want if isinstance(want, list) else [want]
        if any(str(n).strip().lower() == "last" for n in names):  # 刚才那张卡片上的那几个
            names = list(self._last_listed) or ["all"]
        if not any(str(n).strip().lower() in ("all", "全部") for n in names):
            picked = []
            for n in names:
                n = str(n).strip()
                hit = [v for v in videos if v.stem == n] or [v for v in videos if name_key(n) and name_key(n) in name_key(v.stem)]
                if len(hit) == 1 and hit[0] not in picked:
                    picked.append(hit[0])
            videos = picked
        self._last_listed = [v.stem for v in videos]
        rows = []
        for v in videos:
            summary = library.load_json(v.parent, "summary.json") or {}
            overall = str(summary.get("overall") or "").strip() if isinstance(summary, dict) else ""
            first = re.split(r"(?<=[。！？!?])", overall, maxsplit=1)[0][:VIDEO_ROW_MAX] if overall else "还没做视频分析"
            want_f = set(fields or ()) & set(planner.VIDEO_FIELDS) or {"name", "summary"}  # 模型挑这一列表要哪几样
            info = library.load_json(v.parent, library.INFO) or {}
            sec = float(info.get("seconds") or 0)
            rows.append({"text": v.stem if "name" in want_f else "", "small": first if "summary" in want_f else "", "time": "",
                         **({"length": clock(sec)} if "length" in want_f and sec else {}),  # 时长：有图标在图右下角
                         **({"video": v.stem} if covers else {})})
        return rows

    @staticmethod
    def _cover_row(videos: list[Path], name) -> dict:
        """列表的一行写了 video（下载的视频名）：带上它的封面，页面按视频 id（文件夹/文件）取缩略图。"""
        name = str(name or "").strip()
        if not name:
            return {}
        key = name_key(name)
        hits = [v for v in videos if v.stem == name] or [v for v in videos if key and key in name_key(v.stem)]
        if len(hits) != 1:
            return {}
        return {"cover": library.video_id(hits[0])}  # 视频编号：相对视频库

    def _brief_folder(self, name: str) -> Path | None:
        """要找的是哪个视频的分析结果（文件夹里有 brief.json）：给了路径 / 名字就照着找；没给就是最近分析的那个。"""
        root = Path(self.video_dir or VIDEO_OUT)
        name = name.strip().strip("'\"")
        if name:
            p = Path(name).expanduser()
            folder = p if p.is_dir() else library.brief_dir(root, p) if p.is_file() else None
            if folder is not None and (folder / library.BRIEF).exists():
                return folder
            key = name_key(name)
            hits = [f.parent for f in library.briefs(root) if key and key in name_key(f.parent.name)]
            if hits:
                return min(hits, key=lambda f: len(f.name))
            content = library.by_content(root, name)  # 用户叫的是内容（「海贼王那个」），名字常是网站起的
            return content[0] if len(content) == 1 else None
        if self._last_brief is not None and (self._last_brief / library.BRIEF).exists():
            return self._last_brief
        briefs = sorted(library.briefs(root), key=lambda f: f.stat().st_mtime)
        return briefs[-1].parent if briefs else None

    def _start_find(self, run: Run, d) -> str:
        """在分析过的视频里找东西：模型把用户的话填成结构化查询（找什么、线索、怎么挑、要几个、还要问什么），
        程序照着找、排先后、数数。后台任务，结果是带分镜图的卡片。"""
        from cyber_worker.engine.video_find import SPAN_GAP, Query
        q = Query.of(d.args)
        if not q.what:
            return "video_find 失败：what 要写用户想找的是什么（人、东西、事，或者那一段的样子）"
        if not q.ask and not (q.tally or q.count < 0):
            # 没写找到以后要答什么：拿你的原话问（搜索里看着找到的画面和台词答一次，几秒），答出来就直接交差，
            # 不用再问模型组织一遍（那一问二三十秒）。数次数、列全部的照旧由模型用卡片给你看
            q = replace(q, ask=" ".join(run.said or [run.text])[-200:])
        if self.find_moment is None:
            return "video_find 失败：现在没接模型，找不了"
        said, taken = str(d.args.get("video") or "").strip() or self._named_video(run), ""
        if said:
            one, taken = self._which_video(run, "video_find", said, analysed=True, what=q.what)
            if one is None:
                return taken
            folder = one.folder
        elif (folder := self._brief_folder("")) is None:
            return "video_find 失败：还没有做过视频分析的视频。先用 video_brief 做视频分析，再来找"
        else:  # 没写是哪个，接着刚才那个找：原话对得上好几个也要问
            one, taken = self._which_video(run, "video_find", str(folder), analysed=True, what=q.what)
            if one is None:
                return taken
        brief = json.loads((folder / library.BRIEF).read_text(encoding="utf-8"))
        guessed = taken + self._guessed_video(folder, said, q.what) + self._other_videos(run, folder, folder.name)
        self._last_brief = folder  # 现在在聊的就是这个视频：下一句没说哪个，就接着用它（不是最近分析的那个）
        root = Path(self.video_dir or VIDEO_OUT)
        title = Path(brief.get("video") or folder.name).stem
        if q.en and self.embed is None and self.make_embed is not None and self._need_models(
                run, ("clip",), "文字搜图", "一张张看网格图，慢一些（一集要两三分钟）"):
            self.embed = self.make_embed()

        def work(job: Job, tool: str, cmd, told) -> str:
            began = time.monotonic()

            def progress(pct: float, stage: str) -> None:
                spent = time.monotonic() - began
                eta = spent / pct * (1 - pct) if pct >= 0.05 else None
                job.step.progress = job_progress({"pct": round(pct * 100), "stage": stage, "eta": eta})
                self._touch()

            def read(path: str) -> bytes | None:
                p = Path(path)
                if not path or not p.is_file():
                    return None
                return motion_roi.crop_bytes(p.read_bytes(), roi if library.SHOTS in p.parts else None)

            roi = motion_roi.parse(brief.get("roi"))  # 录屏：只给模型看在变的那块（网格图拼的时候已经裁过）
            vectors = self._shot_vectors(folder, brief, read, progress) if q.en and self.embed is not None else None
            found = self._found_in(folder, brief)
            known = set(found)
            got = self.find_moment(q, brief.get("shots") or [], brief.get("grids") or [], read, progress, job.stop.is_set,
                                   vectors, found, library.about(folder, 600))
            if set(found) != known or got.described:  # 新找全的，或者给找全的补写了「在干嘛」
                self._keep_found(folder, found)
            if job.stop.is_set():
                return "停掉了"
            hits = got.hits
            base = video_card(brief, folder, root, None)  # 分镜都带上：点图片打开查看器，前后翻得到
            pics = {r["n"]: r["image"] for r in base["shots"] if r["image"]}
            many = len(hits) > HIT_ROWS
            if many:  # 很多处：怎么给用户看由模型用 show 定；它没给，做完时自动放按出场分段的拼图
                auto = {"kind": "show", "view": "grid", "heading": "", "title": base["title"], "seconds": base["seconds"],
                        "shots": base["shots"], "groups": [
                            {"title": f"{clock(a)}–{clock(b)}", "note": g[0].what,
                             "items": [{"n": h.shot, "image": pics.get(h.shot, ""), "start": h.start} for h in g]}
                            for a, b, g in got.spans()]}
            else:
                card = base | {"kind": "moments", "query": q.what, "total": got.total, "hits": [
                    {"n": h.shot, "start": h.start, "end": h.end, "what": h.what, "said": h.said, "image": pics.get(h.shot, "")}
                    for h in hits]}
            with self._lock:  # 卡片不自己出：模型用 show 挑怎么给用户看；它没给，做完时自动放这一张
                run.auto_show = auto if many else card
                self.version += 1
            notes = "".join(f"（{n}）" for n in got.notes) + guessed
            if not hits and q.in_pictures_too() and (places := self._scan(brief, q, job, progress)):
                rows = "、".join(f"{clock(a)}–{clock(b)}" for a, b in places[:4])
                run.auto_show = None
                return (f"在「{title}」里按分镜没找到「{q.what}」，又把整个视频每隔几秒看了一遍画面，"
                        f"找到了：{rows}"
                        f"（最像的在前，是大概的时间）{notes}。用户要剪下来就接着用 video_edit："
                        "what 照旧，clip 写第一处的时间；只是问在哪就直接回答")
            if not hits:
                return (f"在「{title}」里没找到「{q.what}」：台词和画面都对不上{notes}。照实告诉用户没找到，"
                        "可以请用户换个说法，或者多说一点记得的（大概说了什么、画面什么样、在哪件事前后）；"
                        "视频外的事（来历、背景、数据）可以提议上网查" + speech_clue(brief))
            head = f"在「{title}」里找「{q.what}」{notes}："
            if got.total is not None:  # 要个数 / 全部：镜头连成一段段（一次出场），模型照这个说
                spans = got.spans()
                lines = "\n".join(f"第 {k} 段 {clock(a)}–{clock(b)}：镜头 {', '.join(str(h.shot) for h in g)}"
                                  + (f"，{g[0].what}" if g[0].what else "")
                                  + span_said(g, brief, len(spans))
                                  for k, (a, b, g) in enumerate(spans, 1))
                text = (f"{head}一共 {got.total} 个镜头里有，连起来是 {len(spans)} 段（一段 = 一次出场，前后隔不到 "
                        f"{int(SPAN_GAP)} 秒的镜头算一段）：\n{lines}\n"
                        "接着用 show 给用户看，用哪种、怎么排你看内容和用户的话挑最合适的（按段看的话 groups 按上面几段，"
                        "每段的 shots 写那几个镜头号），回答一起写进 show 的 answer："
                        "先说一共几段、几个镜头，按时间简单说主要几段在几分几秒、在做什么")
            else:
                order = ("按时间从后往前" if q.order == "time" and q.from_end
                         else "按时间先后" if q.order == "time" else "最像的在前")
                room = max(80, HIT_SAID // max(1, len(hits)))  # 找到的少就多给：一镜到底的讲话，要的那句可能在几百字后面
                lines = "\n".join(f"镜头 {h.shot}（{clock(h.start)}–{clock(h.end)}）：{h.what}"
                                  + (f"；这段说的话：{h.said[:room]}" if h.said else "")
                                  + around(brief, h.shot) for h in hits)
                text = (f"{head}给出 {len(hits)} 处（{order}）：\n{lines}\n"
                        "接着用 show 给用户看，用哪种、怎么排你看内容和用户的话挑最合适的，"
                        "给用户的回答一起写进 show 的 answer")
            if q.ask:
                text += f"\n用户问「{q.ask}」，看画面的回答：{got.answer or '看不出来'}"
                if got.answer and not _THEN_DO.search(q.ask) and not re.search(r"看不出|没找到|不知道|不确定", got.answer):
                    run.final = got.answer  # 答出来了：不用再问模型组织一遍，直接用它交差
            if made := _THEN_MAKE.search(" ".join(run.said or [run.text])):
                if got.total is not None:
                    run.found_pieces[str(folder.resolve())] = got.pieces()
                pieces = json.dumps([[round(a, 2), round(b, 2)] for a, b in got.pieces()])
                text += (f"\n用户还要你「{made.group(0)}」：找到只是第一步，show 先不写 answer，"
                         "接着用工具做出来，做好了再回答。剪成一条用 video_edit，clip 照抄这份（精确到镜头，中间没找到的不带上；"
                         f"有明显不对的就去掉那段，不要自己并成一大段）：{pieces}")
            return (text + "\n这些片段的分镜图会接在你的回答后面显示：finish 用一两句话回答用户问的，"
                    "不要说图片在上面还是下面" + name_clue(title) + speech_clue(brief))

        return self._media_job(run, d, "video_find", f"在「{title}」里找", title, [], None,
                               "完成通知里有找到的结果", work)

    def _scan(self, brief: dict, q, job: Job, progress) -> list[tuple[float, float]]:
        """分镜里没有：整个视频每隔几秒看一张画面再找一遍（切分镜时漏掉的也看得到）。"""
        video = Path(str(brief.get("video") or ""))
        if self.clip_range is None or not video.is_file() or job.stop.is_set():
            return []
        progress(0.95, "把整个视频的画面再看一遍")
        roi = clip.roi_of(video)
        try:
            return self.clip_range.locate("，".join(x for x in (q.what, q.looks) if x), float(brief.get("seconds") or 0),
                                          lambda times: clip.grab(video, times, roi), job.stop.is_set)
        except (RuntimeError, subprocess.TimeoutExpired):  # 读不了原片：就按没找到说
            return []

    def _need_models(self, run: Run, keys: tuple[str, ...], what: str, without: str) -> bool:
        """这件事要用到本机模型：都在就 True。缺了先问你下不下（不问不下）：下好了 True；不下、下不了 False，
        调用方退回不用模型的办法（without：不下的话会怎样，一句话）。"""
        if self.models is None:
            return True
        lack = [m for m in self.models.missing(keys) if m.key not in self._skip_models]
        if not lack:
            return not self.models.missing(keys)
        size = sum(m.size for m in lack)
        mb = file_size(size)
        uses = "；".join(m.purpose for m in lack)  # 说用来做什么，不重复模型名（名字常和要做的事一样，读着像说了两遍）
        options = [{"title": "下载", "detail": f"共约 {mb}，下完接着做，以后不用再下"},
                   {"title": "先不用", "detail": f"{without}；以后可以在 设置 › 功能组件 里下"}]
        count = "一个" if len(lack) == 1 else f" {len(lack)} 个"
        question = f"要{uses}，得先下载{count}本机小模型（约 {mb}），现在下吗？"
        reply = self._wait_answer(run, question, options)
        at = choice.pick(reply or "", options)
        if at != 0:
            self._skip_models.update(m.key for m in lack)
            self._begin(run, "先不下载功能组件", "以后想用，可以在 设置 › 功能组件 里下")  # 选项收起后也看得到去哪下
            self._finish_step(run)
            return False
        step = self._begin(run, "下载本机模型", "下载" + "、".join(f"「{m.title}」" for m in lack))
        step.doing = "等待中"
        self._status(run)
        began, base = time.monotonic(), 0
        try:
            for m in lack:
                def tell(got: int, total: int, base: int = base) -> None:
                    spent = time.monotonic() - began
                    now = base + got
                    eta = spent / now * (size - now) if now and spent > 2 else None
                    step.progress = job_progress({"got": now, "total": size, "eta": eta})
                    self._touch()
                self.models.download(m.key, tell, lambda: self._w.cancel.is_set())
                base += m.size
        except Exception as e:  # noqa: BLE001 —— 下不了：照实记在这一步，这件事退回不用模型的办法
            step.failed, step.think = True, str(e)
            step.progress = None
            self._finish_step(run)
            return False
        step.progress = None
        self._finish_step(run)
        return True

    def _shot_vectors(self, folder: Path, brief: dict, read, progress) -> dict | None:
        """这个视频每个镜头的画面向量：分析时存过就读，没存（以前分析的）就现在算一遍存起来。没有画面搜索模型就是 None。"""
        from cyber_worker.engine.video_find import embed_shots
        numbers = sorted({int(r["index"]) for r in brief.get("shots") or []
                          if not r.get("repeat") and r.get("index") is not None})
        if (got := library.load_vectors(folder, numbers)) is not None:
            return got
        if self.embed is None:
            return None
        progress(0.02, "第一次在这个视频里文字搜图，先看一遍所有镜头")
        try:
            got = embed_shots(brief.get("shots") or [], read, self.embed)
            library.save_vectors(folder, got)
        except Exception:  # noqa: BLE001 —— 算不了就按原来的办法一张张看网格图
            traceback.print_exc()
            return None
        return got

    def _start_fetch(self, run: Run, d) -> str:
        """下载视频：网上的视频链接 → 视频页「下载的视频」里的一个视频文件。后台任务，做完发完成通知。"""
        url = str(d.args.get("url", "")).strip().strip("'\"")
        if not _WEB_LINK.match(url):
            return "video_download 失败：要一个 http:// 或 https:// 开头的视频链接。本机上的视频文件直接用 video_brief"
        from cyber_worker.automation.media.video_fetch import downloaded
        if had := downloaded(Path(self.video_dir or VIDEO_OUT), url):  # 下过的不重下：直接给那个文件
            return "这个链接之前下过了，没有重下。" + fetch_text({**had[1], "path": str(had[0]), "bytes": had[0].stat().st_size})
        queue = self.downloads() if callable(self.downloads) else self.downloads
        series = " ".join(str(d.args.get("series") or "").split())[:60]
        try:
            episode = int(d.args.get("episode") or 0)
        except (TypeError, ValueError):
            episode = 0
        child = (lambda job, tool, cmd, told: self._queued_fetch(run, queue, job, tool, url, told, series, episode)) \
            if queue is not None else None
        return self._media_job(run, d, "video_download", "下载视频", url_label(url),
                               [*FETCH_CMD, url, str(self.video_dir or VIDEO_OUT),
                                *(["--episode", str(episode)] if episode > 0 else [])], fetch_text, "完成通知里有文件路径", child)

    def _queued_fetch(self, run: Run, queue, job: Job, tool: str, url: str, told, series: str = "", episode: int = 0) -> str:
        """下载交给视频页的下载队列：视频页上看得到、停得了，进度两边一样；这里只把那一项的进度抄到这一步上。
        series / episode：一次下好几个同一部剧的，放进剧集文件夹，叫「剧名 第01集」。"""
        item = queue.follow(url, by="assistant", series=series, episode=episode)
        last, asked, also = None, False, None
        shown: dict[str, tuple] = {}

        def sync():  # 和浏览器下的文件排在同一张「下载的文件」卡片里（开始下了才有这一行）；挑了几个的，每个一行
            for one in (item, *(also or [])):
                row = (one.status, one.got)
                if row != shown.get(one.id) and (one.got or one.status in ("done", "failed", "stopped")):
                    shown[one.id] = row
                    self._files_row(run, video_row(one))

        while True:
            sync()
            if asked and also is None and item.status != "choose":  # 挑好了：同一个网页挑中的其余几个也算这件事的，等它们一起下完
                also = [i for i in queue.items if i is not item and getattr(item, "group", "")
                        and getattr(i, "group", "") == item.group and i.status in ("queued", "running")]
                with self._lock:  # 页面把挑选卡片收成一问一答（打字回的「两个都下」也一样）
                    for c in run.cards:
                        if c.get("kind") == "pick" and c.get("id") == item.id:
                            c["picked"] = len(also) + 1
                    self.version += 1
            if job.stop.is_set():
                queue.stop(item.id)
                return "停掉了"
            if item.status == "choose":  # 网页里有好几个视频：聊天里出挑选卡片（和视频页弹窗里的是同一项），等用户挑
                job.step.name = "找视频"
                job.step.verb = "👆 等你挑要下哪几个"
                if not asked:
                    asked = True
                    with self._lock:
                        run.cards.append({"kind": "pick", "id": item.id, "title": item.page_title, "page": item.url,
                                          "items": list(item.choices)})
                        self.version += 1
                    # 聊天软件里也出同一张挑选卡片（窗口里就在这时出现），回序号就是挑
                    card = self._push_cards(run)
                    if card:
                        self._emit("ask", run_id=run.id, title=run.text, text="", options=[], **card)
                    job.note = (f"网页里有 {len(item.choices)} 个视频，等用户在卡片上勾选"
                                "（用户说了要哪几个就用 app_do video.pick）："
                                + "；".join(f"{k}. {pick_label(c)}" for k, c in enumerate(item.choices, 1)))
                job.step.think = "等你挑要下哪几个"
                job.step.progress = {"pct": None, "text": "等你挑要下哪几个", "step": True}
            elif item.status == "queued":
                job.note = ""
                job.step.verb = "⏳ 排队中"
                job.step.progress = {"pct": None, "text": "视频页里还有视频在下", "step": True}
            elif item.status == "running" and item.got:
                job.step.name = "下载视频"  # 标题跟着现在在做的：找到了、开始下了
                job.step.verb, job.step.subject = DOWNLOADING, item.name
                job.step.count = (1, len(also) + 1) if also else None
                eta = (item.total - item.got) / item.speed if item.speed > 0 and item.total else None
                job.step.progress = job_progress({"got": item.got, "total": item.total, "eta": eta})
            elif item.status == "running" and item.stage:
                job.step.name = "找视频"  # 还在网页里找、看清晰度：标题别写「下载视频」，和下面那行对不上
                job.step.verb = "🔎 正在找视频"  # 小字写在找什么（打开网页、看清晰度…），没有进度条
                job.step.think = item.stage
                job.step.progress = {"pct": None, "text": item.stage, "step": True}
            elif item.status == "done":
                waiting = [i for i in also or [] if i.status in ("queued", "running", "choose")]
                if not waiting:
                    sync()  # 最后一个刚下完：卡片上那一行也写成下好了
                    return self._fetched_all(item, also or [], told)
                n = len(also) + 1
                now_on = next((i for i in waiting if i.status == "running" and i.got), None)
                job.step.count = (n - len(waiting) + 1, n)  # 状态消息第一行：正在下载 2/3
                if now_on is not None:  # 挑中的另几个在下：进度跟着正在下的那个
                    eta = (now_on.total - now_on.got) / now_on.speed if now_on.speed > 0 and now_on.total else None
                    job.step.verb, job.step.subject = DOWNLOADING, now_on.name
                    job.step.progress = job_progress({"got": now_on.got, "total": now_on.total, "eta": eta})
                else:
                    job.step.progress = {"pct": None, "text": f"下好 {n - len(waiting)} / {n} 个，还在下其余的", "step": True}
            elif item.status == "stopped":
                job.stop.set()  # 在视频页停下的：这件事算停掉了
                return ("停掉了：用户自己在视频页把这次下载停掉了，不是下不了。照实告诉用户已经停了，不要猜别的原因；"
                        "下了一半的留着，用户说要接着下就再用 video_download，会从断的地方接着下")
            elif item.status == "failed":
                tail = ("。照实告诉用户下不了和原因，不要找别的网站或办法绕过" if item.blocked else
                        HUMAN_CHECK_HINT.format(page=item.error.split("：", 1)[-1].strip(), link=item.url)
                        if (item.error or "").startswith(HUMAN_CHECK) else "")
                return f"{tool} 失败：{item.error or '没有输出'}{tail}"
            if (now := (item.status, item.got, item.stage)) != last:  # 变了才让页面重画
                last = now
                self._touch()
            self._sleep(0.3)

    @staticmethod
    def _fetched_all(item, also: list, told) -> str:
        """挑了几个一起下：每个下好的都给出文件（后面要分析就每个都分析），没下成的照实说。"""
        if not also:
            return told(item._done)
        lines = [f"用户在这个网页挑了 {len(also) + 1} 个视频，都算这件事要的（后面要分析就每个都分析）："]
        for k, i in enumerate([item, *also], 1):
            lines.append(f"{k}. " + (told(i._done) if i.status == "done" and getattr(i, "_done", None)
                                     else f"没下成：{i.error or i.status}"))
        return "\n".join(lines)

    def _video_facts(self) -> list[str]:
        """分析过的视频的名字和总结（规划时给模型看的视频清单就来自这里）。"""
        root = Path(self.video_dir or VIDEO_OUT)
        return [f"{b.parent.name} {library.about(b.parent, 2000)}" for b in library.briefs(root)]


@tool("video_brief", "video_edit", "video_download", "video_find")
def _do_video(rt, c: Turn) -> None:
    """不用窗口：视频帮手在后台做。"""
    start = {"video_brief": rt._start_video, "video_edit": rt._start_edit, "video_download": rt._start_fetch,
             "video_find": rt._start_find}
    c.done.append(start[c.d.tool](c.run, c.d))
    c.acted = True
