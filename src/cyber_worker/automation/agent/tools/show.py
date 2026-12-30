"""给用户看：卡片、标注、猜下一句"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from cyber_worker.automation.agent.base import (
    LiveError,
    Rect,
)
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import (
    Run,
)
from cyber_worker.automation.agent.tools import show_blocks
from cyber_worker.automation.agent.tools.feed_pics import expand_read, read_count
from cyber_worker.automation.agent.tools.look import page_frame
from cyber_worker.automation.agent.tools.media import (
    ANALYSED_SHOWN,
    VIDEO_OUT,
    video_card,
)
from cyber_worker.automation.agent.tools.places import window_of
from cyber_worker.automation.media import library
from cyber_worker.engine import planner
from cyber_worker.engine.planner import blocks as block_rules


def visible_part(rect: Rect, view: Rect | None) -> Rect | None:
    """露在可视区域（view）里的那部分；中心不在里面就算看不见（None）。view 是 None：不知道可视区域，原样。"""
    if view is None:
        return rect
    (x, y, w, h), (vx, vy, vw, vh) = rect, view
    if not (vx <= x + w / 2 <= vx + vw and vy <= y + h / 2 <= vy + vh):
        return None
    left, top, right, bottom = max(x, vx), max(y, vy), min(x + w, vx + vw), min(y + h, vy + vh)
    return left, top, right - left, bottom - top


MOMENT_R = 0.02  # 游戏高光闪的那一圈多大（画面宽的比例）


ROW_TITLE = 100     # show 列表一行的名称最多几个字（网页、帖子标题要看全）


LINK_MAX = 2000     # 一条链接最长几个字


def web_link(url) -> str:
    """一行上带的链接：只认 http(s) 网址，别的（javascript:、本地路径）不放进卡片。"""
    url = str(url or "").strip()
    return url[:LINK_MAX] if re.match(r"https?://[^\s]+$", url) else ""


MARKS_MAX = 5  # 同一屏里一起标的最多几条（便签放得下）；多的下一批再标


# 一条标注停多久：按要读的字数算（字幕的阅读速度：中文每秒 9 个字、英文每秒 17 个字母），再加找到它的 1 秒
READ_CPS_CJK, READ_CPS_LATIN, MARK_FIND = 9, 17, 1.0


MARK_MIN, MARK_MAX = 2.5, 20.0  # 同一屏一起标好几条时字多，最多停这么久


MARK_FADE = 0.45  # 页面上标注淡出要多久（assistant.js MARK_FADE 0.4 秒）：收掉以后等这么久画面再动


def reading_time(*texts: str) -> float:
    """读完这几段字要几秒（标注停留的时间）。"""
    cjk = sum(1 for t in texts for c in t if "\u3400" <= c <= "\u9fff")
    latin = sum(1 for t in texts for c in t if c.isalnum() and not "\u3400" <= c <= "\u9fff")
    return round(max(MARK_MIN, min(MARK_MAX, MARK_FIND + cjk / READ_CPS_CJK + latin / READ_CPS_LATIN)), 1)


class ShowTools:
    """LiveRunner 的一部分（mixin）：给用户看：卡片、标注、猜下一句"""

    def _window_box(self, run: Run, driver, screen: Rect) -> None:
        """正在用的程序窗口在画面里的范围（0–1）：卡片和便签放到窗口外的空地上。"""
        try:
            r = driver.frame()
        except LiveError:
            r = None
        sx, sy, sw, sh = screen
        box = None if r is None or not sw or not sh else (
            round((r[0] - sx) / sw, 4), round((r[1] - sy) / sh, 4), round(r[2] / sw, 4), round(r[3] / sh, 4))
        if box != run.window:
            with self._lock:
                run.window = box
                self.version += 1

    def _callouts(self, run: Run, picks: list[dict], driver, screen: Rect | None, reveal: bool = False,
                  add: bool = False) -> int:
        """画面标注（callout）：挑中的几条里画面上看得见的，关键句涂荧光、旁边贴便签「第几条 · 一句话」。
        关键句的位置问程序（text_bounds：那一段字的屏幕范围，拿不到就是整块控件），对不上的不标。返回标了几条。"""
        bounds = getattr(driver, "text_bounds", None)
        if screen is None or not picks:
            return 0
        sx, sy, sw, sh = screen
        view = page_frame(driver) or window_of(driver)  # 滚出这一块的用户看不见，不标
        marks = []
        for pick in picks:
            if len(marks) >= MARKS_MAX:
                break
            quote, ref = str(pick.get("quote") or "").strip(), str(pick.get("ref") or "")
            try:
                if ref:  # 程序找到的（find）：那个控件整块框出来
                    rect = driver.rect(ref)
                    got = (rect, "box") if rect else None
                else:
                    got = (bounds(quote, reveal=True) if reveal else bounds(quote)) if quote and bounds is not None else None
            except LiveError:
                got = None
            if not got:
                continue
            rect, kind, *rest = got
            shown = visible_part(rect, view)
            if shown is None:
                continue
            lines = [part for r in (rest[0] if rest else []) if (part := visible_part(r, view)) is not None]
            to01 = lambda r: tuple(round(v, 4) for v in ((r[0] - sx) / sw, (r[1] - sy) / sh, r[2] / sw, r[3] / sh))  # noqa: E731
            box = to01(shown)
            if box[0] + box[2] <= 0 or box[1] + box[3] <= 0 or box[0] >= 1 or box[1] >= 1:
                continue  # 不在画面上（滚走了）
            run.marked += 1
            marks.append({"id": run.marked, "box": box, "kind": kind, "lines": [to01(r) for r in lines],
                          "n": int(pick.get("n") or 0), "text": str(pick.get("note") or "")[:80]})
        if marks:
            with self._lock:  # add：接在画面上已有的后面（已有的编号不变，页面上不会重放一遍、闪一下）
                run.marks = [*run.marks, *marks] if add else marks
                self.version += 1
        return len(marks)

    def _moment_mark(self, run: Run, at: list, text: str) -> None:
        """游戏的高光（破纪录、大爆发、连着得分）：在它发生的地方闪一下 + 一句话，不连线（画面一直在动，标注贴不住）。
        at 是游戏窗口里的 0–1；窗口在画面上的位置是 run.window。"""
        box = run.window
        try:
            fx, fy = float(at[0]), float(at[1])
        except (TypeError, ValueError, IndexError):
            return
        if box is None or not (0 <= fx <= 1 and 0 <= fy <= 1):
            return
        x, y = box[0] + fx * box[2], box[1] + fy * box[3]
        with self._lock:
            run.marked += 1
            run.marks = [{"id": run.marked, "box": (round(x - MOMENT_R, 4), round(y - MOMENT_R, 4), MOMENT_R * 2, MOMENT_R * 2),
                          "kind": "moment", "lines": [], "n": 0, "text": str(text or "")[:40]}]
            self.version += 1

    def _await_marks(self, run: Run) -> None:
        """挑完以后标注线还在画面上一条条标：等它标完（看的人看得到挑中的每一条），再动手或交差。"""
        follower = run.marker
        if follower is None:
            return
        while follower.is_alive():
            self._check()
            follower.join(0.2)
        run.marker = None

    def _clear_marks(self) -> None:
        """收掉画面上的标注，等页面淡出（MARK_FADE）完再往下做：滚动、换下一批都在这之后。"""
        run = self._run
        if run is None or not run.marks:
            return
        with self._lock:
            run.marks = []
            self.version += 1
        self._sleep(MARK_FADE)

    def _spotlight(self, run: Run, picks: list[dict], driver, screen: Rect | None,
                   counted: list[dict] | None = None, counting: Callable[[], None] | None = None) -> None:
        """挑中的一条条标出来：滚到还没标的第一条，这时同一屏里看得见的几条一起涂荧光、各贴各的便签，
        按这几条要读的字数停够时间（reading_time），再滚到下一批。counted：数到第几条（每标一条加一，
        便签上的「第 N 条」和卡片上的「找到 N 条」一致）；counting：数变了以后更新卡片。标不出来的也照样计数。"""
        counted = [] if counted is None else counted
        left = list(picks)
        bounds = getattr(driver, "text_bounds", None)
        while left:
            self._check()
            self._clear_marks()  # 上一批先收掉、淡出完，画面再动（不能带着标注滚）
            first = left.pop(0)
            first["n"] = len(counted) + 1  # 编号先定好；标签出现的那一刻才算进「找到」（数字和标签同时出现）
            batch = [first]
            if bounds is not None and screen is not None and self._callouts(run, [first], driver, screen, reveal=True):
                for other in list(left):  # 滚过去以后同一屏里也看得见的：一起标
                    if len(batch) >= MARKS_MAX:
                        break
                    try:
                        seen = bounds(str(other.get("quote") or ""))
                    except LiveError:
                        seen = None
                    if seen:
                        left.remove(other)
                        other["n"] = first["n"] + len(batch)
                        batch.append(other)
                if len(batch) > 1:
                    self._callouts(run, batch[1:], driver, screen, add=True)
                counted.extend(batch)
                if counting is not None:
                    counting()
                self._sleep(reading_time(*(str(x.get(k) or "") for x in batch for k in ("quote", "note"))))
            else:
                counted.append(first)
                if counting is not None:
                    counting()
        self._clear_marks()

    def _show_card(self, run: Run, a: dict) -> str:
        """show：按模型挑的方式（拼图 / 列表 / 表格 / 大图）做一张卡片，接在回答后面。图是分析过的视频里的镜头。"""
        kind = str(a.get("kind") or "")
        if kind == "blocks":  # 积木自己搭：图换成真的图，别的照模型写的画
            try:  # 「放刚读到的那几条」换成一条条消息，再照常检查（放满了留前面的）
                tree = expand_read(a.get("blocks") or [], run.feed, run.page)
                a = {**a, "blocks": block_rules.check(tree, extra=read_count(tree))}
            except (ValueError, block_rules.BlockError) as e:
                return str(e)
            built, why = show_blocks.build(self, a)
            if built is None:
                return why
            with self._lock:
                run.cards.append(built)
                run.auto_show = None
                self.version += 1
            return (f"{planner.SHOWN}{planner.SHOW_NAMES[kind]}（卡片接在你的回答后面）。"
                    "下一步就用 finish 用一两句话回答用户问的，不要再 show，不要把卡片里的内容抄一遍，也不要说卡片在上面还是下面")
        card: dict = {"kind": "show", "view": kind, "heading": str(a.get("title") or "")[:60]}
        if a.get("layout") in planner.LIST_LAYOUTS:  # 用户说了要什么样（大图卡片 / 一行一个）；没说页面按条数自己定
            card["layout"] = a["layout"]
        rows = [r for r in a.get("rows") or [] if isinstance(r, dict)]
        if kind == "list" and a.get("videos") and not rows:  # 列下载的视频：名字、简介、封面由程序从视频库填，模型不用逐条抄
            rows = self._video_rows(a["videos"], covers=bool(a.get("covers")), fields=a.get("fields"))
            if not rows:
                return "show 失败：videos 里的名字一个都没对上下载的视频（先 app_query videos 看名字，全部就写 all）"
            card["heading"] = card["heading"] or f"下载的视频 · {len(rows)} 个"  # 模型没起标题：卡片也要有个头
        if kind == "list" and a.get("links") and not rows:  # 列抓到的清单：名字和链接由程序从清单里填，模型不用逐条抄
            got = self._link_rows(a["links"], a.get("items"))
            if got is None:
                return "show 失败：links 没对上抓到的清单（last = 最近抓的那份，或「最近抓到的清单」里的编号）"
            heading, rows = got
            card["heading"] = card["heading"] or heading
        # 不是某一个视频的镜头（比如列出所有视频）：不挂某个视频
        if kind == "list" and not any(r.get("shot") is not None for r in rows):
            videos = library.videos(Path(self.video_dir or VIDEO_OUT)) if any(r.get("video") for r in rows) else []
            card["rows"] = [{**({"title": str(r["title"])[:ROW_TITLE]} if r.get("title") else {}),
                             "time": str(r.get("time") or "")[:20],
                             "text": str(r.get("text") or "")[:120],
                             "small": str(r.get("small") or "")[:120], **self._cover_row(videos, r.get("video")),
                             **({"length": str(r["length"])[:12]} if r.get("length") else {}),
                             **({"url": u} if (u := web_link(r.get("url"))) else {})}
                            for r in rows]
        elif kind != "table":
            # 镜头可以来自几个视频（几集放一起）：每组 / 每行写自己的 video，没写就用外面的 video（再没写就是最近的）
            items = (a.get("groups") if kind == "grid" else rows if kind == "list" else []) or []
            own = [str(g.get("video") or "").strip() for g in items  # 只看带镜头的：空的那段不用对上哪个视频
                   if isinstance(g, dict) and (g.get("shots") if kind == "grid" else g.get("shot") is not None)]
            sets: list[dict] = []
            where: dict[str, int | None] = {}

            def set_of(name: str) -> int | None:
                name = name or str(a.get("video", ""))
                if name not in where:
                    folder = self._brief_folder(name)
                    if folder is None:
                        where[name] = None
                    else:
                        brief = json.loads((folder / library.BRIEF).read_text(encoding="utf-8"))
                        base = video_card(brief, folder, Path(self.video_dir or VIDEO_OUT), None)
                        same = next((i for i, x in enumerate(sets) if x["folder"] == folder), None)
                        if same is None:
                            sets.append({"folder": folder, "rel": base["folder"], "title": base["title"],
                                         "seconds": base["seconds"], "shots": base["shots"],
                                         "pics": {r["n"]: r for r in base["shots"] if r["image"]}})
                            same = len(sets) - 1
                        where[name] = same
                return where[name]
            missing = [n or str(a.get("video", "")) for n in (own or [""]) if set_of(n) is None]
            if missing:
                names = "、".join(f.name for f in self._analysed()[:ANALYSED_SHOWN]) or "没有"
                return (f"show 失败：没对上是哪个视频（「{'」「'.join(dict.fromkeys(missing))}」）。做过视频分析的有：{names}。"
                        "video 写其中一个的名字")
            self._last_brief = sets[0]["folder"]  # 正在给用户看的视频：接着问就是它
            card |= {"title": sets[0]["title"] if len(sets) == 1 else f"{len(sets)} 个视频",
                     "seconds": sets[0]["seconds"], "shots": sets[0]["shots"], "folder": sets[0]["rel"]}
            if len(sets) > 1:
                card["sets"] = [{k: x[k] for k in ("title", "seconds", "shots")} | {"folder": x["rel"]} for x in sets]

            def pic(n, at: int | None) -> dict | None:
                try:
                    r = sets[at]["pics"].get(int(n)) if at is not None else None
                except (TypeError, ValueError):
                    return None
                return {"n": r["n"], "image": r["image"], "start": r["start"], "set": at} if r else None
            if kind == "grid":
                groups = []
                for g in a.get("groups") or []:
                    if not isinstance(g, dict):
                        continue
                    at = set_of(str(g.get("video") or "").strip())
                    got = [p for n in g.get("shots") or [] if (p := pic(n, at))]
                    if got or not g.get("shots"):  # 没写镜头 = 这一段没有（放空图）；写了却一个都不对 = 写错了，不放
                        groups.append({"title": str(g.get("title") or "")[:40], "note": str(g.get("note") or "")[:80],
                                       "items": got})
                card["groups"] = groups
                if not any(g["items"] for g in groups):
                    return "show 失败：groups 里的镜头号都不在这个视频里，用工具给你的镜头号"
            elif kind == "list":
                card["rows"] = [{**(pic(r.get("shot"), set_of(str(r.get("video") or "").strip())) or {}),
                                 **({"title": str(r["title"])[:40]} if r.get("title") else {}),
                                 "time": str(r.get("time") or "")[:20],
                                 "text": str(r.get("text") or "")[:120], "small": str(r.get("small") or "")[:120]}
                                for r in rows]
            else:  # image
                at = set_of("")
                caps = list(a.get("captions") or [])
                card["images"] = [{**p, "caption": str(caps[i])[:60] if i < len(caps) else ""}
                                  for i, n in enumerate((a.get("shots") or [])[:2]) if (p := pic(n, at))]
                if not card["images"]:
                    return "show 失败：shots 里的镜头号不在这个视频里，用工具给你的镜头号"
        else:
            card["columns"] = [str(c)[:30] for c in (a.get("columns") or [])][:8]
            card["cells"] = [[str(x)[:120] for x in row][:8] for row in (a.get("cells") or []) if isinstance(row, list)][:60]
        if not a.get("videos") and (named := [str(r["video"]) for r in rows if r.get("video")]):
            self._last_listed = named  # 模型自己写的行里点了名的视频
        with self._lock:
            run.cards.append(card)
            run.auto_show = None
            self.version += 1
        return (f"{planner.SHOWN}{planner.SHOW_NAMES[kind]}（卡片接在你的回答后面）。下一步就用 finish 用一两句话回答用户问的，"
                "不要再 show 同一种，不要把卡片里的内容抄一遍，也不要说卡片在上面还是下面")


@tool("show")
def _do_show(rt, c: Turn) -> None:
    """把找到的东西给用户看：拼图 / 列表 / 表格 / 大图，卡片接在回答后面（也算一步）。带了回答就交差。"""
    run, d, a = c.run, c.d, c.args
    rt._begin(run, f"整理成{planner.SHOW_NAMES.get(str(a.get('kind')), '卡片')}", d.think)
    said = rt._show_card(run, a)
    failed = "失败" in said
    if failed and run.steps:
        run.steps[-1].failed = True
    if a.get("to_do") and not failed:  # 说了马上要做、还没做的（checks.about_to）：先去做，不催它交差
        said = f"{said.partition('下一步')[0]}你说的「{a['to_do']}」还没做：现在就用工具去做，做出来了再 finish"
    c.task.done.append(said)
    answer = str(a.get("answer") or "").strip()
    if failed or not answer:
        return
    if left := [p["text"] for p in run.parts if not p["done"]]:  # 卡片只是其中一件：顺手带的回答不算整件做完
        c.task.done[-1] = (f"{said.partition('下一步')[0]}清单上这几件还没报做完：{'；'.join(left)}。"
                           "没做的现在做，要写给用户看的写进 finish 的回答里；都做了就直接 finish")
        return
    # 带了回答：给完就交差，不再单独问一次 finish
    c.redo = planner.Decision(d.think, "finish", {"result": answer,
                                                  **({"files": a["files"]} if a.get("files") else {})})
