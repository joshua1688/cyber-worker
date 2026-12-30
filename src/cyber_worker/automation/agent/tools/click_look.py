"""按看到的点（click_look）：要点的东西没有编号时（网页里一格格的图片、选图验证、点选验证）。
找到那一块、放大，按东西圈或按格子挑，再像人一样一个个点下去；点完以画面为准核对点没点上、整块换没换新图。"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import numpy as np

from cyber_worker.automation.act import human
from cyber_worker.automation.agent.base import (
    LiveError,
    Rect,
)
from cyber_worker.automation.agent.common import (
    HOLD_NOTE,
    PRESS_GAP,
    SETTLE,
    Sub,
    new_texts,
    same_part,
    sharp,
)
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import Run, Step
from cyber_worker.automation.agent.tools import candidates, confirm_pick, grid_pick
from cyber_worker.automation.agent.tools.look import ZOOM_PAD, ZOOM_SIDE, label_of, page_frame, with_verb
from cyber_worker.automation.agent.tools.look_image import (
    cell_has,
    cell_spot,
    grown,
    look_of,
    mark_of,
    marked,
    page_only,
    same_mark,
    spot_of,
)
from cyber_worker.automation.agent.tools.whole import MAIN, hold_point, ready, whole_of
from cyber_worker.automation.cycle_guard import CycleGuard
from cyber_worker.automation.verify import Verifier
from cyber_worker.automation.vision.segment import cells_of
from cyber_worker.automation.vision.tiles import find_tiles, grid_words, line_grid, numbered
from cyber_worker.engine import planner

LOOK_SWAPPED = 25.0  # 点完那一块平均每格差这么多：不是打了个勾，是整块换成了别的（实测打勾 7–23，换新图 26–95）


SWAP_ROUNDS = 6  # 格子题：点过的格子换了新图，最多再看几轮


CELL_CLICKS = 3  # 格子题：一次里同一格最多点几次（换了新图的同一格可能要再点；再多就是在来回点了）


SWAP_SETTLE = 1.0  # 秒：换新图有淡入，等它出来再看


_CLICK_CHARS = re.compile(r"(?:依次|按顺序|顺序)?点击?[：:]\s*(.+)$")


CHAR_SURE = 0.8  # 认字小模型的把握到这么高才直接点（不然交给大模型）


def chars_by_ocr(ocr, img: np.ndarray, task: str) -> list[tuple[str, tuple[float, float, float, float]]] | None:
    """「依次点击：花 火 天」这类题（要点的全是单个字）：认字小模型在放大的图上找，每个字正好找到一处、把握够高，
    就按题目的先后给出位置（0–1）；有一个没找到、找到好几处、没把握，返回 None，交给大模型看图做题。
    实测：普通的字小半能直接做（0.2–0.5 秒，大模型要 3–4 秒），杂色、歪得厉害的认不出就交出去，没有认错位置的。"""
    m = _CLICK_CHARS.search(task.strip())
    want = [w for w in re.split(r"[\s、，,；;]+", m.group(1)) if w] if m else []
    if not want or any(len(w) != 1 or not ("\u4e00" <= w <= "\u9fff") for w in want) or len(set(want)) != len(want):
        return None
    try:
        boxes = ocr(img)
    except Exception:  # noqa: BLE001 —— 认字出错：交给大模型
        return None
    h, w = img.shape[:2]
    found: dict[str, list] = {}
    for b in boxes:
        for i, ch in enumerate(b.text):
            if ch in want:  # 一个框里认出好几个字：按字在框里的位置估
                cw = b.w / max(1, len(b.text))
                found.setdefault(ch, []).append((b.x + i * cw, b.y, cw, b.h, b.score))
    if any(len(found.get(ch, [])) != 1 or found[ch][0][4] < CHAR_SURE for ch in want):
        return None
    return [(ch, (x / w, y / h, (x + bw) / w, (y + bh) / h)) for ch in want for x, y, bw, bh, _ in found[ch]]




class ClickLookTools:
    """click_look 一整套（LiveRunner 的 mixin）。"""

    # LiveRunner 上的这些由别的部分提供（这里只声明类型）
    locate: Callable[[bytes, str], tuple | None] | None
    locate_all: Callable[..., list] | None
    pick_cells: Callable[..., list[int] | None] | None
    same_cell: Callable | None
    is_it: Callable[[bytes, str], tuple[bool | None, str]] | None
    ocr: Callable | None
    hand: Any
    _hand_rng: Any
    _verifier: Verifier | None
    _sleep: Callable[[float], None]
    _begin: Callable[..., Step]
    _mark: Callable[..., float]
    _touch: Callable[[], None]
    _check: Callable[[], None]
    _settled: Callable[..., Any]
    _human_pace: Callable[..., bool]
    _still: Callable[..., Any]
    _image_embedder: Callable[[], Any]
    _look_area: Callable[..., Any]

    def _click_look(self, run: Run, d, driver, screen: Rect, areas: dict | None = None) -> str:
        """按看到的点（visual grounding）：要点的东西没有编号时（网页里一格格的图片、选图验证）。先找到那一块、
        截下来放大（在整个窗口截图上圈常多一张少一张），让模型一次圈出所有符合的，再像人一样一个个点下去。"""
        a = d.args
        task = str(a.get("task") or "").strip()  # 题目原文：连题目带图一起交给模型做（不先转述成要找什么）
        look, every, within = str(a.get("look") or task), bool(a.get("all")) or bool(task), str(a.get("within") or "")
        again = bool(a.get("again"))  # 明说要再点一次（取消选中）
        count = int(a.get("count") or 1)  # 每处连点几下（2 = 双击）
        solve = getattr(self, "solve", None)
        pick_cells = self.pick_cells or (lambda *_a, **_k: None)  # 只在 self.pick_cells 有时才会用到
        if driver is None or self.locate_all is None or self.locate is None or (task and solve is None):
            return f"按看到的点「{look}」失败：这里还看不了画面"
        name = planner.step_name(a)
        step = self._begin(run, with_verb("找", name) if name else f"找画面上的「{label_of(look)}」", d.think)
        try:
            import cv2
            geo, img = driver.geometry(), driver.capture()
            k = geo.scale or 1.0
            fine = sharp(driver)  # 手机、平板：给模型看设备上的原图，投屏窗口上的小图标是糊的
            ok, whole = cv2.imencode(".png", fine if fine is not None else page_only(img, geo, page_frame(driver)))
            # 同一批里连着点的东西多半在同一块里（依次点几样）：那一块只找一次（areas 是这一批共用的）
            area = areas.get(within) if areas is not None else None
            reused = area is not None
            if area is None and ok:
                whole_task = within or f"这道题「{task}」所在的那一整块：题目文字和要点的那张图（或那些格子）都框进去"
                area = self.locate(whole.tobytes(), whole_task) if task else self._look_area(whole.tobytes(), look, within)
                if areas is not None and area is not None:
                    areas[within] = area
            left, top, right, bottom = area or (0.0, 0.0, 1.0, 1.0)
            x, y = left * geo.width - ZOOM_PAD, top * geo.height - ZOOM_PAD
            w, h = (right - left) * geo.width + 2 * ZOOM_PAD, (bottom - top) * geo.height + 2 * ZOOM_PAD
            x0, y0 = max(0, int(x * k)), max(0, int(y * k))
            part = img[y0:max(y0 + 1, int((y + h) * k)), x0:max(x0 + 1, int((x + w) * k))]
            if not part.size:
                raise LiveError("这一块不在窗口里")
            grow = ZOOM_SIDE / max(part.shape[:2])
            clear = same_part(fine, img, part, x0, y0)
            big = cv2.resize(clear, (round(part.shape[1] * grow), round(part.shape[0] * grow)), interpolation=cv2.INTER_CUBIC)
            ok, buf = cv2.imencode(".png", big)
            # 点过的那块换了样子（换了一批图、刷新了）：那条记录作废
            run.pressed[:] = [p for p in run.pressed if same_mark(p[3], mark_of(img, geo, p))]
            # 这件事里点过的位置告诉模型（放大图上的比例）：选中了长什么样说不准，不说它会又圈回已经选了的那张
            cw, ch = part.shape[1] / k, part.shape[0] / k  # 那一块多大（点）
            ax, ay = geo.x + x0 / k, geo.y + y0 / k
            done_boxes = [((px - pr - ax) / cw, (py - pr - ay) / ch, (px + pr - ax) / cw, (py + pr - ay) / ch)
                          for px, py, pr, _ in run.pressed if ax <= px <= ax + cw and ay <= py <= ay + ch]
            whats: list[str] = []
            wrong: list[str] = []  # 看着像、核对后不是的那几处各是什么
            background: list[int] = []  # 要找的东西只在背景里露一点的格子（没选）
            cells = find_tiles(part) if ok and self.pick_cells is not None and not (every and again) else None
            picked: list[int] | None = None
            taken = [i for i, c in enumerate(cells, 1) if any(cell_has(c, geo, x0, y0, k, p[0], p[1])
                                                               for p in run.pressed)] if cells else []
            asked = grid_pick.numbers(a.get("cells"), look, cells) if cells else []
            partial = bool(asked)  # 只点写明的 / 一样东西占的那几格：不代表整题选完
            if asked:  # 写明了格子号：就点那几格（点过的不再点，除非 again）
                picked = asked if again else [i for i in asked if i not in taken]
            elif cells and every and not again:  # 一格一格的（选图题、相册）：按格子判断，只露一部分也算，不按东西圈
                good, shown = cv2.imencode(".png", numbered(big, [grown(c, grow) for c in cells]))
                pick_main = getattr(self, "pick_main", None)
                if good and line_grid(part) is not None and ready(self, run):
                    # 一张大图切成格子：认出那一个整体，按轮廓算它落在哪几格（只露一点的格子也数得准）；认不出再交给模型
                    mask = whole_of(self, big, look, f"题目「{task or look}」要的那个{MAIN}")
                    if mask is not None:
                        picked = [c for c in cells_of(mask, [grown(c, grow) for c in cells]) if c not in taken]
                if picked is None and good and not task and pick_main is not None:  # 按一样东西挑（不是整道题）：只算主角的格子
                    got = pick_main(shown.tobytes(), look, len(cells), taken)
                    picked, background = got if got is not None else (None, [])
                elif picked is None:
                    picked = pick_cells(shown.tobytes(), task or look, len(cells), (), taken) if good else None
            if picked is not None and cells:
                boxes = grid_pick.cell_boxes(picked, cells, part.shape)
                whats = [f"第 {i} 格" for i in picked]
            elif task and ok and solve is not None:
                # 看图做题：按点的先后，每处带「是什么」。先让认字小模型试（快），没把握再交给大模型
                solved = chars_by_ocr(self.ocr, big, task) if self.ocr is not None else None
                if solved is None:
                    solved = solve(buf.tobytes(), task, [] if again else done_boxes)
                whats, boxes = [w for w, _ in solved], [b for _, b in solved]
            else:
                boxes = self.locate_all(buf.tobytes(), look, [] if again else done_boxes) if ok else []
                if boxes and ready(self, run):  # 按轮廓找按得住的点：框的中心常落在空处（圆环、弯的东西）
                    boxes = [_held(self, big, b) for b in boxes]
                if not every and len(boxes) > 1:  # 只点一个、像的有好几个：挑最可能是要点的那个
                    ph0, pw0 = part.shape[:2]

                    def to_screen(b, ph0=ph0, pw0=pw0):
                        return (geo.x + (x0 + b[0] * pw0) / k, geo.y + (y0 + b[1] * ph0) / k,
                                (b[2] - b[0]) * pw0 / k, (b[3] - b[1]) * ph0 / k)
                    boxes = candidates.order(self, driver, geo, big, boxes, look, f"要用鼠标点的那个「{look}」", to_screen)
                if boxes and not every and getattr(self, "is_it", None) is not None:  # 画面上没有时也会挑一个像的：按下前核对
                    boxes, wrong = confirm_pick.confirmed(self.is_it, big, boxes, look, self._human_pace(driver))
                    self._touch()
                if cells and not every and boxes and grid_pick.spans_grid(boxes[0], cells, part.shape):
                    # 一样东西跨了好几格（大图切成的格子）：框的中心只落在一格，改成按格子挑它占的那几格
                    good, shown = cv2.imencode(".png", numbered(big, [grown(c, grow) for c in cells]))
                    picked = pick_cells(shown.tobytes(), look, len(cells), (), taken) if good else None
                    if picked is not None and grid_pick.too_many(picked, cells):  # 挑错了：照找到的位置点
                        picked = None
                    if picked is not None:
                        boxes, partial = grid_pick.cell_boxes(picked, cells, part.shape), True
                        whats = [f"第 {i} 格" for i in picked]
            if picked == []:  # 按格子看过了：一格都不用选
                step.name = f"「{label_of(look)}」没有要选的格子"
                self._touch()
                return (f"按格子判断「{look}」：{grid_words(cells or [])}"
                        + (f"，已经选上的第 {'、'.join(map(str, taken))} 格不算" if taken else "")
                        + (f"，第 {'、'.join(map(str, background))} 格背景里有一点（主要画的是别的，没选）" if background else "")
                        + ("，要点的格子都已经选上了（再点会取消，真要取消写 again: true）" if partial else
                           "，没有要选的了：这一题选完了，直接提交（点「验证」「下一步」这类按钮），不用回头再查"))
            if not boxes and reused and areas is not None:  # 上一下找的那一块里没有：可能不在同一块，重新找一块再试一次
                areas.pop(within, None)
                return self._click_look(run, d, driver, screen, areas)
        except (LiveError, OSError, ValueError, TypeError) as e:
            step.failed, step.think = True, str(e)
            return f"按看到的点「{look}」失败：{e}"
        if not boxes:
            step.name = f"画面上没找到「{label_of(look)}」"
            self._touch()
            return (f"按看到的点「{look}」：画面上没找到这样的东西（没有点）"
                    + (f"，像的那处核对过是「{'」「'.join(w for w in wrong if w) or '别的东西'}」，不是它。"
                       "先看清现在在哪一页、要找的东西在哪一页才有" if wrong else ""))
        ph, pw = part.shape[:2]
        spots = []
        for bl, bt, br, bb in boxes:
            # 框的中心：放大图上的比例 → 截图像素 → 屏幕上的点；半径取框的短边一半
            cx, cy = geo.x + (x0 + (bl + br) / 2 * pw) / k, geo.y + (y0 + (bt + bb) / 2 * ph) / k
            spots.append((cx, cy, min((br - bl) * pw, (bb - bt) * ph) / k / 2))
        # 点过的不再点：一格格能选的东西（选图验证、相册勾选）再点一下就是取消，模型要取消就明说 again
        fresh = spots if again else [p for p in spots if not any(
            (p[0] - x) ** 2 + (p[1] - y) ** 2 <= max(r, p[2]) ** 2 for x, y, r, _ in run.pressed)]
        skipped = len(spots) - len(fresh)
        fresh = fresh if every or picked else fresh[:1]
        if not fresh:
            step.name = f"「{label_of(look)}」都点过了"
            self._touch()
            return (f"按看到的点「{look}」：圈出的 {skipped} 处都是这件事里点过的，没有再点（再点会取消选中）。"
                    "还缺的话换个说法再找，或者 zoom 放大看清楚；真要取消选中写 again: true")
        seen = dict(driver.elements())
        clicked, dead = 0, 0
        nxt, moved = getattr(driver, "next_change", None), getattr(driver, "changed_at", None)
        named = dict(zip(spots, whats, strict=False)) if whats else {}
        guard, cycling = CycleGuard(), []  # 这一次里同一处来回变（选上又取消）：停下照实说

        def press(targets: list, base) -> list:
            """一个个点下去；回点完整块换成了别的内容（换新图）的那几处。base：点之前的截图。"""
            nonlocal clicked, dead
            changed = []
            for i, (cx, cy, radius) in enumerate(targets, 1):
                self._check()
                what = named.get((cx, cy, radius), "")
                verb = "双击" if count == 2 else "点"
                name = (f"{verb}「{label_of(what)}」（第 {i} 个）" if what else
                        f"{verb}「{label_of(look)}」" + (f"第 {i} 处" if every else ""))
                one = self._begin(run, name, d.think, "click")
                self._sleep(self._mark(one, screen, (cx - 4, cy - 4, 8, 8)))
                try:
                    side = radius * math.sqrt(2)  # 圆里的内接正方形：落点散开也不出这一块
                    px, py = human.aim((cx - side / 2, cy - side / 2, side, side), self._hand_rng, self.hand)
                    driver.click_at(px, py, count=count) if count > 1 else driver.click_at(px, py)
                except LiveError as e:
                    one.failed, one.think = True, str(e)
                    break
                one.hit = True
                clicked += 1
                # 以画面为准：点的那一块变了才算点上（选中、取消都是变化）；没变 = 没点上，不记，下次还能再点
                if nxt is not None:
                    nxt(SETTLE)
                took = moved((cx - radius, cy - radius, 2 * radius, 2 * radius)) if moved is not None else None
                spot = (cx, cy, radius)
                now, shown = marked(driver, self._sleep, base, geo, spot)  # 画面流漏掉的小勾、选中框也算点上
                shown = shown or took is True
                if took is False and not shown:
                    dead += 1
                    one.think = "点了，这一块没有变化"
                elif again:  # 明说再点一次：点过的那处取消了，从记录里拿掉
                    run.pressed[:] = [p for p in run.pressed
                                      if (p[0] - cx) ** 2 + (p[1] - cy) ** 2 > max(p[2], radius) ** 2]
                else:
                    with suppress(Exception):  # 记下点完后这一块的样子（截不到就不记）
                        after = look_of(now, driver.geometry(), spot)
                        if shown:  # 点上以后看得出变化（打勾、选中）才记：再点会取消。看不出变化的下次照常能点
                            run.pressed.append((cx, cy, radius, mark_of(now, driver.geometry(), spot)))
                        if self._swapped(base, now, geo, (cx, cy, radius)):
                            changed.append((cx, cy, radius))  # 不是打了个勾：整块换成了别的（选图验证点过的格子换新图）
                        if note := guard.note(what or f"({round(cx)}, {round(cy)}) 那一处", after):
                            cycling.append(note)
                            one.think = "来回在变，停下"
                            break
                self._touch()
                self._sleep(PRESS_GAP)
            return changed

        changed, base = press(fresh, img), img
        swapped, rounds = len(changed), 0
        more_cells: list[int] = []
        if cells and picked is not None:
            # 格子题：换了新图的格子程序自己再看，新图里还有就接着点，直到没有（像人一样点到一张都没有再提交）
            while changed and rounds < SWAP_ROUNDS and not cycling:
                self._sleep(SWAP_SETTLE)
                now = self._still(driver)
                # 点完那一下常在动画里（选中的格子缩小、打勾）：停稳了再和点之前比，真换了内容的才算换新图
                changed = [p for p in changed if self._swapped(base, now, geo, p)]
                if not changed:
                    break
                rounds += 1
                redo = sorted({i for i, c in enumerate(cells, 1)
                               for p in changed if cell_has(c, geo, x0, y0, k, p[0], p[1])})
                run.pressed[:] = [p for p in run.pressed  # 换上来的新图还没选，那几格的记录作废
                                  if not any(cell_has(cells[i - 1], geo, x0, y0, k, p[0], p[1]) for i in redo)]
                part2 = now[y0:y0 + part.shape[0], x0:x0 + part.shape[1]]
                big2 = cv2.resize(part2, None, fx=grow, fy=grow, interpolation=cv2.INTER_CUBIC)
                good, shown = cv2.imencode(".png", numbered(big2, [grown(c, grow) for c in cells]))
                hits = (pick_cells(shown.tobytes(), task or look, len(cells), redo, ()) or []) if good else []
                hits = [i for i in hits if (picked + more_cells).count(i) < CELL_CLICKS]  # 同一格最多点这么多次：不来回点
                more_cells += hits
                targets = [cell_spot(cells[i - 1], geo, x0, y0, k) for i in hits]
                named.update({sp: f"第 {i} 格" for sp, i in zip(targets, hits, strict=True)})
                changed, base = press(targets, now), now
        self._settled(driver, seen)
        if cells and picked is not None:
            main = not task and every and getattr(self, "pick_main", None) is not None
            how = "只算它是主角的格子" if main else "只露一部分的也算"
            return grid_pick.summary(look, cells, sorted(set(picked) | set(more_cells)), how=how, background=background,
                                     dead=dead, rounds=rounds, more=more_cells, cycling=cycling, changed=bool(changed),
                                     partial=partial, swap_rounds=SWAP_ROUNDS) + new_texts(
                seen, getattr(self, "_after", {}), getattr(self, "_flashes", {}))
        order = "，按顺序点的是：" + "、".join(w for w in whats if w) if whats else ""
        return (f"按看到的点「{look}」：点了 {clicked} 处{order}"
                + (f"，其中 {dead} 处点了那一块没有变化（可能没点上，可以再点）" if dead else "")
                + (f"；点过的 {swapped} 处整块换成了新的内容（不只是打勾），新内容里可能还有要找的：提交前再看一遍"
                   if swapped and every else
                   "；点完画面换了：先对照现在的画面，出来的是不是你要的；不是就还没做成，别接着往下做" if swapped else "")
                + (f"，跳过 {skipped} 处这件事里点过的（再点会取消选中；真要取消写 again: true）" if skipped else "")
                + new_texts(seen, getattr(self, "_after", {}), getattr(self, "_flashes", {})))

    def _swapped(self, before_img, after_img, geo, spot) -> bool:
        """点完这一块整块换成了别的内容（不只是选上、打了勾、亮了一下）：交给统一核对（画面 → 以图搜图 → 模型）；
        都看不出来再比像素。"""
        a, b = spot_of(before_img, geo, spot), spot_of(after_img, geo, spot)
        if a is None or b is None:
            return False
        if self._verifier is None:
            self._verifier = Verifier(embedder=self._image_embedder, ask=self.same_cell)
        verdict = self._verifier.replaced(a, b)
        if verdict.outcome != "unsure":
            return verdict.outcome == "replaced"
        before, after = look_of(before_img, geo, spot), look_of(after_img, geo, spot)
        return before is not None and after is not None and float(np.mean(np.abs(before - after))) > LOOK_SWAPPED


@tool("click_look", window=True)
def _do_click_look(rt, c: Turn) -> None:
    a = c.args
    looks = [str(x) for x in a.get("looks") or [] if str(x).strip()] or [str(a.get("look") or "")]
    areas: dict = {}  # 依次点几样：多半在同一块里，那一块只找一次
    rest = {k: v for k, v in a.items() if k not in ("look", "looks")}
    for i, look in enumerate(looks):
        if i and not rt._inbox.empty():  # 点到一半你说话了：先听你的
            c.done.append(HOLD_NOTE)
            break
        c.done.append(rt._click_look(c.run, Sub("click_look", {**rest, "look": look}, c.d.think), c.driver, c.screen,
                                     areas if len(looks) > 1 else None))
        if "没找到这样的东西" in c.done[-1] or "失败" in c.done[-1]:
            break


def _held(rt, big, b):
    """框（0–1）挪到以按得住的点为中心、大小不变；抠不出来照原样。"""
    H, W = big.shape[:2]
    at = hold_point(rt, big, (b[0] * W, b[1] * H, b[2] * W, b[3] * H))
    if at is None:
        return b
    cx, cy, hw, hh = at[0] / W, at[1] / H, (b[2] - b[0]) / 2, (b[3] - b[1]) / 2
    return (cx - hw, cy - hh, cx + hw, cy + hh)


