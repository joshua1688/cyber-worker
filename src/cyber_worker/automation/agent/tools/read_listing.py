"""read_all 读触屏设备上的列表（评论、动态）：一行行读控件，逐屏接上，「共 N 条回复」点开读完再回来。

字都是控件里的原文，不认图；哪一屏没接上、哪几楼没点开、没回到原处，都照实写进结果。
读不到列表的应用返回 None，调用的地方照旧截长图。"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from cyber_worker.automation.agent.base import Driver, LiveError
from cyber_worker.automation.agent.continuation import END, REPLIES, count_of, kind_of
from cyber_worker.automation.agent.feed_record import SEP, distinct, record_of
from cyber_worker.automation.agent.shot_cue import ShotCue
from cyber_worker.automation.agent.state import Run
from cyber_worker.automation.agent.tools.feed_pics import save_pics
from cyber_worker.automation.agent.tools.places import program_of, window_of
from cyber_worker.automation.agent.tools.read import (
    END_MARK,
    LOAD_WAIT,
    READ_ALL_MAX,
    both_ends,
    card_progress,
    keep_in_order,
    read_progress,
)
from cyber_worker.automation.feed import listing
from cyber_worker.automation.feed.listing import Leaf, Listing, Row

STEP = 0.7  # 每下滚看得见高度的这么多：留三成重叠好接
SMALL = 0.4  # 列表只占外面那层这么点：先把视频、标题收上去
FEW = 2  # 一屏里带时间的条目不到这么多：不像一串评论、动态
SETTLE = 3.0  # 滚完、点完最多等画面停这么久
POLL = 0.1
STILL = 0.4
BACKS = 2  # 从回复那页退回来最多按几次返回
_BUTTON = re.compile(r"^(查看对话|查看原图|立即购买.*|关注|[+＋]\s*关注)$")
_DONE = re.compile(r"没有(更多)?(啦|了)\W*$|到底(啦|了)")
_FOLDED = re.compile(r"(…|\.{3})\s*(展开|全文)$")


def record(row: Row) -> dict:
    return record_of(SEP.join(t for t in row.texts if not _BUTTON.match(t) and kind_of(t) != REPLIES))


def is_entry(rec: dict) -> bool:
    return bool(rec["time"] and (rec["text"] or rec["who"]))


def fold_of(row: Row) -> tuple[Leaf, int] | None:
    """这一行里「共 N 条回复」的那段字和条数（没写几条算 1 条）。"""
    for leaf in row.leaves:
        if kind_of(leaf.text) == REPLIES and re.search(r"回复|repl", leaf.text, re.I):
            return leaf, count_of(leaf.text) or 1
    return None


def feed_of(acc: list[Row]) -> list[dict]:
    """接好的各行 → 一条条：回复挂在它那条下面（parent = 上级在结果里的序号）。"""
    out: list[dict] = []
    last: int | None = None

    def add(row: Row, parent: int | None) -> bool:
        rec = record(row)
        if not is_entry(rec):
            return False
        if row.pics and not rec["text"]:
            rec["text"] = "[图片]"
        out.append({**rec, "pics": list(row.saved), "parent": parent})
        return True

    for row in acc:
        if add(row, None):
            last = len(out) - 1
        for r in row.replies:
            add(r, last)
    return distinct(out)


class ListingReadTools:
    """LiveRunner 的一部分（mixin）。"""

    capture_dir: Path | None
    _cancel: Any
    _check: Callable[[], None]
    _sleep: Callable[[float], None]
    _touch: Callable[[], None]
    _progress: Callable[..., None]
    _op: Callable[..., None]

    def _read_listing(self, run: Run, driver: Driver, viewed: dict, stop: re.Pattern | None, limit: int | None,
                      budget: float, cap: int, notes: list[str], go_on: bool = False) -> str | None:
        look = getattr(driver, "device_list", None)
        if look is None or (first := self._list_still(look)) is None:
            return None
        if first.page is not None and first.box[3] < SMALL * first.page[3]:  # 上面的视频占着大半屏：先收起来
            driver.scroll_by("down", first.page[3] * STEP / 2)  # type: ignore[attr-defined]
            first = self._list_still(look) or first
        if sum(is_entry(record(r)) for r in first.rows) < FEW:
            return None
        if stop is not None and not go_on:  # 只写了读到哪（今天的读到「昨天」）：从最上面读起
            driver.scroll_edge("up")  # type: ignore[attr-defined]
            first = self._list_still(look) or first
        began = time.monotonic()
        part = getattr(self, "_list_part", None)
        acc: list[Row] = list(part[1]) if go_on and part is not None else []
        # 完整露出来的一条在上次读到的里面，才是同一个列表；切掉一半的行只剩按钮，认不准
        whole_rows = [r for r in first.rows if not (r.top_cut or r.bottom_cut) and is_entry(record(r))]
        if not any(r.content == a.content for r in whole_rows for a in acc):
            acc = []
        if limit is not None:
            limit += len(feed_of(acc))  # 接着读的：再读这么多条
        missed: list[int] = []  # 没点开的楼：各有几条回复
        state = {"gaps": 0, "opened": 0}

        def enough(rows: list[Row]) -> str:
            if stop is not None and any(stop.search(t) for r in rows for t in r.texts):
                return "range"
            if limit is not None and len(feed_of(rows)) >= limit:
                return "limit"
            return "time" if time.monotonic() - began > budget else ""

        def progress() -> None:
            self._progress(run, read_progress(len(feed_of(acc)), None, began))

        cue = ShotCue(run, self._op, driver)
        try:
            why = self._sweep_list(driver, look, first, acc, state, enough, progress, cap, missed, cue)
            if cue.box is not None:  # 边滚边切了配图：一路框着，读完响一声，不是切一张响一声
                cue.shutter(cue.box)
        finally:
            cue.cancel()
        self._list_part = (program_of(driver), acc) if why in ("time", "limit", "many") else None
        if why == "range" and stop is not None:
            at = next(i for i, r in enumerate(acc) if any(stop.search(t) for t in r.texts))
            del acc[at:]
        missed += [f[1] for r in acc if not r.opened and (f := fold_of(r)) is not None]  # 停下时还没轮到点的
        feed = feed_of(acc)
        if limit is not None:
            feed = feed[:limit]
        run.feed, run.page = feed, None
        shown = [f"{'　回复：' if f.get('parent') is not None else ''}{f['who'] or '（没写名字）'}（{f['time']}）：{f['text']}"
                 + (f"（{f['likes']} 赞）" if f.get("likes") else "")
                 + (f"（配图：{'、'.join('截图编号 ' + p for p in f['pics'])}）" if f["pics"] else "") for f in feed]
        keep_in_order(viewed, shown)
        self._progress(run, card_progress(f"读完了 {len(feed)} 条", pct=100 if why == "end" else None))
        self._touch()
        return self._listing_report(feed, shown, acc, why, state, missed, notes)

    @staticmethod
    def _listing_report(feed: list[dict], shown: list[str], acc: list[Row], why: str, state: dict, missed: list[int],
                        notes: list[str]) -> str:
        under = sum(1 for f in feed if f.get("parent") is not None)
        whole = why == "end" and not state["gaps"] and not missed
        head = {"end": END_MARK, "range": "读到了要的时间 / 标记为止", "limit": "读够要的条数就停了，后面还有",
                "time": "时间到了，后面还有没读的", "lost": "中途列表不见了，后面的没读到"}.get(why, "后面可能还有没读的")
        inner = f"，其中 {under} 条是点开 {state['opened']} 处回复读到的" if under else ""
        parts = [f"读列表（{head}）：一共 {len(feed)} 条{inner}"]
        if whole:
            parts.append("每一屏都接上了，回复也都点开了。页面上写的总数要是和这个差几条，多半是被删、被隐藏的：照实说读到了几条")
        if state["gaps"]:
            parts.append(f"有 {state['gaps']} 处前后两屏没接上，那里可能漏了几条")
        if missed:
            parts.append(f"有 {len(missed)} 楼的回复没读到（约 {sum(missed)} 条）：要看写 replies: all 再读")
        if cut := sum(bool(_FOLDED.search(f["text"])) for f in feed):
            parts.append(f"有 {cut} 条正文太长被应用折叠了，只读到前半")
        if why in ("time", "many"):
            parts.append("够回答就直接往下做；不够再接着往下读：read_all 写 more: true（读过的不再算）")
        if not whole:
            parts.append("回答时照实说读到了几条、哪里没读到，不能说全部看完了")
        return ("；".join(parts + notes) + f"。内容都在「这件事里看过的内容」里（按页面从上到下排），照着回答{both_ends(shown)}"
                f"。按顺序编了号（1–{len(feed)}）：要把它们列给用户看，用 show 的 blocks 放一块 {{\"type\": \"read\"}}"
                "（只要其中几条加 from / to），名字、时间、回复谁程序会填，不要自己一条条抄")

    # ---- 一屏一屏读 ----

    def _sweep_list(self, driver: Driver, look: Callable[[], Listing | None], now: Listing, acc: list[Row], state: dict,
                    enough: Callable[[list[Row]], str], progress: Callable[[], None], cap: int, missed: list[int],
                    cue: ShotCue) -> str:
        """从 now 这一屏往下读到头，接在 acc 后面。返回为什么停：end / range / limit / time / lost / many。
        cap：回复不超过这么多条的楼才点开（0 = 都不点）。"""
        step, retried = 0.0, False
        for _ in range(READ_ALL_MAX):
            self._check()
            start = listing.append(acc, now.rows)
            if start is None:
                if step and not retried:  # 滚过头了：退半下，接上中间那截再往下
                    retried = True
                    self._scroll_list(driver, now, -step / 2)
                    now = self._list_still(look) or now
                    continue
                state["gaps"] += 1
                start = len(acc)
                acc.extend(now.rows)
            retried = False
            self._save_row_pics(driver, now, acc, start, cue)
            progress()
            if why := enough(acc):
                return why
            opened = self._open_replies(driver, look, now, acc, start, state, enough, progress, cap, missed, cue)
            if opened is None:
                return "lost"
            if isinstance(opened, Listing):  # 回复在原处展开了，或者回来以后画面挪了：这一屏重新读
                now = opened
                continue
            if why := enough(acc):
                return why
            step = now.box[3] * STEP
            before = now.look()
            self._scroll_list(driver, now, step)
            after = self._list_still(look)
            if after is None:
                return "lost"
            if after.look() == before and not any(kind_of(t) == END or _DONE.search(t) for r in after.rows for t in r.texts):
                end = time.monotonic() + LOAD_WAIT  # 滚不动：可能在加载下一批
                while after is not None and after.look() == before and time.monotonic() < end:
                    self._check()
                    self._sleep(POLL * 2)
                    after = look()
            if after is None:
                return "lost"
            if after.look() == before:
                return "end"
            now = after
        return "many"

    def _open_replies(self, driver: Driver, look: Callable[[], Listing | None], now: Listing, acc: list[Row], start: int,
                      state: dict, enough: Callable[[list[Row]], str], progress: Callable[[], None], cap: int,
                      missed: list[int], cue: ShotCue) -> Listing | bool | None:
        """这一屏完整露出来的「共 N 条回复」挨个点开读完。False = 没有动过画面；Listing = 画面变了从它接着读；
        None = 点开后没能回到原来的列表。"""
        for i in range(len(now.rows)):
            row = acc[start + i]
            fold = None if row.opened else fold_of(now.rows[i])
            if fold is None:
                continue
            leaf, n = fold
            x, y, w, h = leaf.box
            top, bottom = now.box[1], now.box[1] + now.box[3]
            if y <= top + 1 or y + h >= bottom - 1:
                continue  # 只露出一半：滚过来再点
            row.opened = True
            if n > cap:
                missed.append(n)
                continue
            if enough(acc) == "time":
                missed.append(n)
                row.opened = False
                break
            self._check()
            driver.click_at(x + w / 2, y + h / 2)
            then = self._list_still(look, unlike=now)
            if then is None or then.look() == now.look():  # 点了没反应
                missed.append(n)
                continue
            if then.same_page(now) and listing.same(then.rows[0], now.rows[0]):  # 就在原处展开
                state["opened"] += 1
                del acc[start + 1:]
                return then
            got: list[Row] = []

            def whole(rows: list[Row], n: int = n) -> str:  # 楼里第一条是被回复的那条，不算
                return "end" if sum(is_entry(record(r)) for r in rows) > n else "time" if enough([]) == "time" else ""

            why = self._sweep_list(driver, look, then, got, state, whole, lambda: None, 0, [], cue)
            head = next((r for r in reversed(acc[:start + i + 1]) if is_entry(record(r))), None)
            row.replies = [r for r in got if is_entry(record(r)) and not (head is not None and listing.same(r, head))]
            state["opened"] += 1
            if why != "end":
                missed.append(max(1, n - len(row.replies)))
            progress()
            back = self._back_to(driver, look, now)
            if back is None:
                return None
            if back.look() != now.look():  # 回来后停的位置变了：从现在这一屏重新接
                return back
        return False

    def _back_to(self, driver: Driver, look: Callable[[], Listing | None], was: Listing) -> Listing | None:
        """按返回，等原来的列表出来。还停在回复那页才再按一次；退到了别的页面就不再往回按。"""
        here = self._list_still(look)
        for _ in range(BACKS):
            driver.press_key("back")
            end = time.monotonic() + SETTLE
            while True:
                got = self._list_still(look)
                if got is not None and got.same_page(was) and any(listing.same(a, b) for a in got.rows for b in was.rows):
                    return got
                if time.monotonic() >= end:
                    break
            if got is None or here is None or not got.same_page(here):
                return None
        return None

    # ---- 小动作 ----

    def _scroll_list(self, driver: Driver, now: Listing, points: float) -> None:
        driver.scroll_list(now.box, points)  # type: ignore[attr-defined]

    def _list_still(self, look: Callable[[], Listing | None], unlike: Listing | None = None) -> Listing | None:
        """等列表停下来：STILL 秒里读到的都一样才算（弹层滑出来的动画中途，位置也会有一两次读到一样的）。
        unlike：先等它变得和这个不一样（点完以后）。"""
        end = time.monotonic() + SETTLE
        last, since = look(), time.monotonic()
        while time.monotonic() < end and not self._cancel.is_set():
            self._sleep(POLL)
            got = look()
            if got is None or last is None or got.look() != last.look() or got.box != last.box:
                last, since = got, time.monotonic()
            elif time.monotonic() - since >= STILL and (unlike is None or got.look() != unlike.look()):
                return got
        return last

    def _save_row_pics(self, driver: Driver, now: Listing, acc: list[Row], start: int, cue: ShotCue) -> None:
        """这一屏完整露出来的配图切下来存进图片库。"""
        want = [i for i, r in enumerate(now.rows) if len(r.pics) > len(acc[start + i].saved)]
        frame = window_of(driver)
        if not want or frame is None:
            return
        try:
            shot: np.ndarray = driver.capture()
        except LiveError:
            return
        k = shot.shape[1] / frame[2]

        def px(r) -> tuple[float, float, float, float]:
            return (r[0] - frame[0]) * k, (r[1] - frame[1]) * k, r[2] * k, r[3] * k

        posts = [(i, px(now.rows[i].box)[1], px(now.rows[i].box)[3], [px(b) for b in now.rows[i].pics]) for i in want]
        try:
            saved = save_pics(Path(self.capture_dir or "user_data/captures"), shot, posts, program_of(driver))
        except (OSError, ValueError):
            return
        if saved and cue.box is None:
            x, y, w, h = now.box
            cue.frame(((x - frame[0]) / frame[2], (y - frame[1]) / frame[3],
                       (x + w - frame[0]) / frame[2], (y + h - frame[1]) / frame[3]))
        for i, pics in saved.items():
            acc[start + i].saved = pics
