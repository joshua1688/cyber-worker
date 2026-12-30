"""video_edit 的「剪下来」：把一段或几段内容各剪成一条，后台做。几段一次交代完，程序一条接一条剪，不用每剪一条再问模型。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cyber_worker.automation.agent.jobs import Job
from cyber_worker.automation.agent.state import Run
from cyber_worker.automation.agent.tools import clip
from cyber_worker.automation.media import library
from cyber_worker.automation.media.auto_edit import whole_sentences
from cyber_worker.engine.planner.tools.media import said_times

NAME_MAX = 24  # 成片名字用这段的内容，最多几个字

DONE_HOW = ("剪好的在视频页「剪好的视频」里，原片没动。结果卡片会接在你的回答前面："
            "finish 只用一两句话说剪的是哪段（几分几秒到几分几秒）、多长、前后各多留了多少（没留就不提），"
            "不要说卡片在上面还是下面")
DONE_ALL_HOW = ("剪好的在视频页「剪好的视频」里，原片没动。结果卡片会接在你的回答前面，不要说卡片在上面还是下面："
                "finish 里每条一行，写讲的是什么、多长；没剪成的照实说是哪条、为什么")


def name_of(what: str) -> str:
    """成片的名字：这段的内容，太长就在最后一个停顿处断开，不切在半个词上。"""
    if len(what) > NAME_MAX:
        at = max(what.rfind(c, NAME_MAX // 3, NAME_MAX + 1) for c in "，、。；：,;")
        what = what[:at if at > 0 else NAME_MAX]
    return what.strip(" ，、。；：,;")


class ClipCutTools:
    def _start_clip(self: Any, run: Run, d, video: Path, root: Path) -> str:
        """把内容剪下来：说的是内容（what）就先把它的开头结尾找全，前后按用户说的多留；要凑够总长就看画面分前后。
        clips：几段各剪成一条。"""
        parts = d.args.get("clips") or [d.args]
        shown = library.title_of(video)

        def work(job: Job, tool: str, _cmd: list[str], _told) -> str:
            lines = []
            for n, part in enumerate(parts, 1):
                if job.stop.is_set():
                    break
                if len(parts) > 1:
                    job.step.count = (n, len(parts))
                got = self._cut_part(run, job, tool, video, root, part)
                lines.append(f"第 {n} 条「{part.get('what') or shown}」：{got}" if len(parts) > 1 else got)
            if job.stop.is_set():
                return "\n".join(["停掉了", *lines]) if len(parts) > 1 else "停掉了"
            if len(parts) == 1:
                return lines[0] if lines[0].startswith(f"{tool} 失败") else f"{lines[0]}\n{DONE_HOW}"
            if all(f"：{tool} 失败" in x for x in lines):
                return f"{tool} 失败：一条都没剪成\n" + "\n".join(lines)
            return "\n".join([*lines, DONE_ALL_HOW])

        what = str(d.args.get("what") or "")
        title = f"剪出 {len(parts)} 条" if len(parts) > 1 else f"剪下「{what}」" if what else f"剪下一段「{shown}」"
        return self._media_job(run, d, "video_edit", title, shown, [], None, "完成通知里有剪的是几分几秒", child=work)

    def _cut_part(self: Any, run: Run, job: Job, tool: str, video: Path, root: Path, args: dict) -> str:
        """剪一条：返回给模型看的结果，没剪成以「video_edit 失败」开头。"""
        from cyber_worker.automation.agent.tools.media import EDIT_CMD, edit_card
        what, given = str(args.get("what") or ""), [tuple(x) for x in args.get("clip") or []]
        exact = said_times([run.text, *(t["you"] for t in run.talk)], given)  # 用户亲口给的时间：一秒都不挪
        found = [] if exact else run.found_pieces.get(str(video.parent.resolve()), [])
        tight = clip.only_found(given, found)
        by_shot = bool(found) and all(x in found for x in tight)  # 剪的就是找到的一处处：边都在换镜头的地方，不再挪
        given = tight
        job.step.think = "正在找这一段的开头和结尾" if what else "正在剪下这一段"
        self._touch()
        got = clip.plan(video, what, given, args, self.clip_range, job.stop.is_set)
        if job.stop.is_set():
            return "停掉了"
        if got.error:
            return f"{tool} 失败：{got.error}"
        with self._lock:  # 定下来就登记：别的段才避得开
            taken = run.clipped.setdefault(str(video), [])
            before = list(taken)
            spans = got.spans if exact else whole_sentences.apart(got.spans, before)
            taken.extend(spans)
        if not spans:
            return f"{tool} 失败：这一段在这件事里已经剪过了，换一段别的，几段之间画面不要重复"
        fit = [] if exact or got.fixed or by_shot else ["--whole" if got.rough else "--spoken"]
        name = name_of(what) or library.title_of(video)
        out = library.folder_for(root, library.safe_name(name))

        def told(done: dict) -> str:
            with self._lock:
                run.cards.append(edit_card(done, Path(done.get("out") or out), root))
                self.version += 1
            if callable(self.on_edit):
                self.on_edit()
            cut = [(a, b) for a, b in done.get("clips") or []]
            moved = len(cut) != len(spans) or any(abs(x - y) > 0.05 for p, q in zip(cut, spans, strict=False)
                                                  for x, y in zip(p, q, strict=True))
            with self._lock:  # 换成实际剪的起止
                taken[:] = [x for x in taken if x not in spans] + (cut or spans)
            where = "、".join(f"{clip.clock(a)}–{clip.clock(b)}" for a, b in cut)
            told_where = where and fit and (moved or got.rough)
            return (f"剪下来了，成片 {round(float(done.get('kept') or 0))} 秒"
                    + (f"，实际剪的是原片的 {where}（两头挪到了整句话的边上，回答照这个说）" if told_where else "") + "。")

        flags = [x for a, b in spans for x in ("--clip", f"{a:.3f}-{b:.3f}")]
        models = str(self.speech_models or Path("user_data/models/speech"))
        result = self._media_child(job, tool, [*EDIT_CMD, str(video), str(out), models, *flags, "--title", name,
                                               *fit,
                                               *(x for a, b in before for x in ("--taken", f"{a:.3f}-{b:.3f}"))], told)
        if job.stop.is_set() or result.startswith(f"{tool} 失败"):
            with self._lock:  # 没剪成：这段让出来
                taken[:] = [x for x in taken if x not in spans]
            return result
        return f"{result}{got.note}"
