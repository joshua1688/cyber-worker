"""subtitle_stack：把做过视频分析的视频里连着的几句台词做成一张叠字幕图（automation/media/subtitle_stack）。

挑哪几句由这里按文字稿定（用户引的台词 + 大概的时间），截画面、认字幕条、拼图在子进程里做（PyAV 只在子进程里用）。
做好的图存进图片库（user_data/captures），用 show 一样的图片卡片接在回答后面；用户要的话另存一份到「下载」。
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import Run
from cyber_worker.automation.agent.tools import show_blocks
from cyber_worker.automation.media import captures, library
from cyber_worker.automation.media.subtitle_stack import pick_lines
from cyber_worker.engine.planner import blocks

CMD = ["-m", "cyber_worker.automation.media.subtitle_stack"]


def clock(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


class SubtitleTools:
    """LiveRunner 的一部分（mixin）。"""
    capture_dir: Path | None
    _lock: Any
    version: int
    _brief_folder: Callable[[str], Path | None]
    _which_video: Callable[..., tuple[Any, str]]
    _media_job: Callable[..., str]

    def _start_subtitle(self, run: Run, d) -> str:
        args = d.args
        named, taken = str(args.get("video") or "").strip(), ""
        if named:  # 说了是哪个：认出来，对上好几个就问
            one, taken = self._which_video(run, "subtitle_stack", named, analysed=True)
            if one is None:
                return taken
            folder: Path | None = one.folder
        else:
            folder = self._brief_folder("")
        if folder is None:
            return ("subtitle_stack 失败：没对上是哪个视频，或者它还没做过视频分析（要用分析时转好的台词）。"
                    "先 app_query videos 看名字；没分析过的先 video_brief")
        brief = json.loads((folder / library.BRIEF).read_text(encoding="utf-8"))
        start, end = args.get("from"), args.get("to")
        lines = pick_lines(brief.get("audio") or [], start, end, str(args.get("said") or ""))
        if not lines:
            where = f"{clock(start)} 前后" if start is not None else "这个视频里"
            return (f"subtitle_stack 失败：{where}没找到用户说的那几句台词。时间写得大概对吗？"
                    "用 video_find 按台词找到在哪，再来做")
        video = Path(str(brief.get("video") or ""))
        if not video.is_file():
            return f"subtitle_stack 失败：原视频「{video.name}」不在了（删掉或挪走了），截不了画面"
        self._last_brief = folder
        title = Path(brief.get("video") or folder.name).stem
        root = Path(self.capture_dir or "user_data/captures")
        out = root / ".tmp" / f"stack-{int(lines[0].start * 1000)}.jpg"
        span = f"{clock(lines[0].start)}–{clock(lines[-1].end)}"
        save = bool(args.get("save"))

        def told(done: dict) -> str:
            made = Path(str(done.get("path") or out))
            rel = captures.save(root, made.read_bytes(), ".jpg", "file", where=f"{title} {span}")
            made.unlink(missing_ok=True)
            tree = blocks.check([{"type": "images", "images": [{"capture": rel}]}])
            card, why = show_blocks.build(self, {"title": f"{title} · {span}", "blocks": tree})
            if card is None:
                return f"subtitle_stack 失败：{why}"
            with self._lock:
                run.cards.append(card)
                self.version += 1
            said = " / ".join(str(t) for t in done.get("texts") or [ln.text for ln in lines])
            how = ("字幕是画面上原有的（上面的台词是照画面上认的字，比文字稿准，回答时照这个说）" if done.get("burned") else
                   "画面里没有字幕，台词是照文字稿写上去的（语音转的字可能有错，照实告诉用户可以说哪句要改）")
            saved = ""
            if save:
                try:
                    dest = captures.copy_to(captures.resolve(root, rel), captures.downloads_dir(),
                                            library.safe_name(f"{title} · 叠字幕 {span.replace(':', '分')}"))
                    saved = f"另存了一份到「下载」文件夹：{dest.name}。"
                except OSError as e:
                    saved = f"存到「下载」文件夹没成（{e}）：告诉用户可以点图片卡片上的「存一份」。"
            return (f"叠字幕图做好了：{len(lines)} 句（{said}），{span}，{how}。{saved}"
                    "图片卡片接在你的回答后面：finish 一两句话说做好了、是哪几句"
                    + ("、放进下载了" if saved.startswith("另存") else "") + "，不要说卡片在上面还是下面")

        return self._media_job(run, d, "subtitle_stack", f"叠字幕图「{title}」{span}", title,
                               [*CMD, str(video), str(out), *(f"{ln.start},{ln.end},{ln.text}" for ln in lines)],
                               told, "几秒就好") + taken


@tool("subtitle_stack")
def _do_subtitle(rt, c: Turn) -> None:
    """不用窗口：视频帮手在后台做。"""
    c.done.append(rt._start_subtitle(c.run, c.d))
    c.acted = True
