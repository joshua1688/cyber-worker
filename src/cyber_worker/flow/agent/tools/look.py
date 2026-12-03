"""看画面动手：放大看、按看到的点 / 拖、描线"""

from __future__ import annotations

import re
from contextlib import suppress

import numpy as np

from cyber_worker.engine import planner
from cyber_worker.flow import stroke
from cyber_worker.flow.agent.base import (
    Driver,
    LiveError,
    Rect,
)
from cyber_worker.flow.agent.common import (
    DRAG_HOLD,
    HOLD_NOTE,
    PRESS_GAP,
    SETTLE,
    Sub,
    human_drag,
    new_texts,
    on_screen,
    shot,
)
from cyber_worker.flow.agent.guards import scene
from cyber_worker.flow.agent.registry import Turn, tool
from cyber_worker.flow.agent.state import (
    Run,
)
from cyber_worker.flow.agent.tools.drag_cells import drag_cells
from cyber_worker.flow.agent.tools.drag_path import drag_path, press_along
from cyber_worker.flow.agent.tools.look_image import (
    behind,
    beyond,
    blocked_side,
    bounced,
    cell_has,
    cell_spot,
    covers,
    crop_box,
    find_near,
    fit_into,
    follow_line,
    followed,
    grown,
    ink_note,
    look_of,
    own_box,
    redrawn,
    same_look,
    spot_of,
    tight,
    toward,
)
from cyber_worker.flow.cycle_guard import CycleGuard
from cyber_worker.flow.verify import Verifier
from cyber_worker.flow.vision.tiles import find_tiles, grid_words, numbered

PROBE = 24.0  # 按住以后先挪这么多点，看谁跟着动


REACH_PAD = 8.0  # 量挪了多少时，变了的那块按手挪的距离放宽以后再多放这么多点


STILL_DIFF = 10.0  # 试挪前后差不到这么多的像素算没动


PROBE_PEAK = 0.02  # 相位相关的峰至少这么高才拿它的位移去核对


MIN_BODY = 64      # 核对「整块挪了」至少要这么多个像素是那块东西本身


PROBE_SAME = 18.0  # 挪过去以后和原来的样子平均每像素差不到这么多，算同一块（整块跟着挪了）


SERVO_MAX = 5  # 边拖边看：拖过去以后最多再看着补几下


SERVO_DONE = 1.5  # 还差不到这么多点就算对准了


STROKE_NAMES = {"path": "一笔", "line": "直线", "rect": "矩形", "ellipse": "圆", "polygon": "多边形", "follow": "沿线描"}


FOLLOW_SURE = 0.7  # 沿线描时找出的路至少这么多贴着线，才算认准了线




STROKE_SETTLE = 0.3  # 松手后等程序把这一笔画完再比


LOOK_SWAPPED = 25.0  # 点完那一块平均每格差这么多：不是打了个勾，是整块换成了别的（实测打勾 7–23，换新图 26–95）


SWAP_ROUNDS = 6  # 格子题：点过的格子换了新图，最多再看几轮


CELL_CLICKS = 3  # 格子题：一次里同一格最多点几次（换了新图的同一格可能要再点；再多就是在来回点了）


SWAP_SETTLE = 1.0  # 秒：换新图有淡入，等它出来再看


def _same_named(driver, ref: str) -> list[str]:
    """画面上和这一项同名的其它编号（名字一样，模型分不清是哪个）。"""
    try:
        items = list(driver.elements())
    except (LiveError, AttributeError):
        return []
    name = dict(items).get(ref)
    return [r for r, t in items if t == name and r != ref] if name else []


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


def sure_text(ocr, img) -> str:
    """认字的小模型认出的字（从上到下、从左到右）；没认出、或者有一行没把握，就空（交给模型看）。"""
    try:
        boxes = list(ocr(img))
    except Exception:  # noqa: BLE001 —— 认不了就交给模型
        return ""
    if not boxes or min(float(b.score) for b in boxes) < ZOOM_OCR_SURE:
        return ""
    boxes.sort(key=lambda b: (round(b.y / max(1.0, b.h)), b.x))
    return "\n".join(str(b.text).strip() for b in boxes if str(b.text).strip())


ZOOM_PAD = 12    # 放大时往圈出的框四周多截几点：边上的字常被切掉


ZOOM_MIN = 64    # 截的一块至少这么大（点）


ZOOM_LABEL = 12  # 模型没给短名字时，步骤名里写要看的东西最多几个字（label_of）


_CLAUSE_END = "，,。；;！!？?"


_LABEL_TRIM = "，,。.；;、：:！!？? "


_VERB_HEAD = ("找", "点", "选", "看", "放大", "拖", "读", "认")


_ASIDE = re.compile(r"\s*[（(][^（）()]*(?:[）)]|$)")  # 括号里的补充说明（没写完的括号也算）


def with_verb(verb: str, name: str) -> str:
    """步骤名 = 动作 + 模型给的短名字；短名字自己就以动作开头（「选甜甜圈图」）就原样用，不叠成「找选甜甜圈图」。"""
    return name if name.startswith(_VERB_HEAD) else verb + name


def label_of(text: str, n: int = ZOOM_LABEL) -> str:
    """步骤名里写的那几个字：括号里的补充说明去掉；放得下就整句；放不下取第一个完整的小句（到逗号、句号为止）；
    第一句也太长就截断加省略号。结尾的标点去掉，不会出现「…内容，」这种半句。"""
    t = _ASIDE.sub("", " ".join(str(text or "").split())).strip(_LABEL_TRIM)  # 括号里是解释：不进步骤名
    if len(t) <= n:
        return t
    head = t[:n + 1]
    cut = max(head.rfind(c) for c in _CLAUSE_END)
    if cut >= 4:
        return head[:cut].rstrip(_LABEL_TRIM)
    return t[:n].rstrip(_LABEL_TRIM) + "…"


ZOOM_TIMES = 4   # 最多放大几倍


ZOOM_SIDE = 1024  # 放大到长边大约这么多像素就够看清


ZOOM_OCR_SURE = 0.9  # 认字的小模型每一行都有这么大把握，才直接用它认的（验证码这类歪扭的字常没把握：交给模型看）


class LookTools:
    """LiveRunner 的一部分（mixin）：看画面动手：放大看、按看到的点 / 拖、描线"""

    def _stroke(self, run: Run, d, driver: Driver, screen: Rect, seen: dict) -> str:
        """描线：按住、按人手的速度沿路线走完、松开；直播窗的光标照同一条路走。画完前后一比，看出没出墨。"""
        a = d.args
        shape = str(a.get("shape") or "path")
        target = str(a.get("target") or "")
        ref = next((r for r, t in seen.items() if target in (r, t)), None) if target else None
        drawn = "沿着线描" if shape == "follow" else f"画{STROKE_NAMES.get(shape, '一笔')}"
        what = drawn + (f"（在「{seen.get(ref, target)}」里）" if ref else "")
        step = self._begin(run, what, d.think, "drag")
        area = driver.rect(ref) if ref else driver.frame()
        if area is None or not hasattr(driver, "mouse_event"):
            step.failed = True
            return f"{what} 失败：这个程序里画不了"
        before = shot(driver)
        traced = ""
        looks = [str(x) for x in a.get("looks") or [] if str(x).strip()] if shape == "follow" else []
        sizes: list[float] | None = None
        try:
            if looks:  # 起点、终点按看到的找（visual grounding）：比模型报坐标准，也不会把放大图上的比例当成窗口坐标
                found = self._spots(driver, looks)
                path, sizes = [(x, y) for x, y, _ in found], [r for _, _, r in found]
            else:
                path = stroke.place(stroke.expand(
                    shape, a.get("points"), a.get("box"), smooth=bool(a.get("smooth")), close=bool(a.get("close"))), area)
            if shape == "follow":
                step.record = {"waypoints": [[round(x), round(y)] for x, y in path], "looks": looks,
                               "sizes": [round(r, 1) for r in sizes] if sizes else None, "close": bool(a.get("close"))}
                path, on = follow_line(driver, before, area, path, bool(a.get("close")), sizes)
                step.record["on"] = round(on, 2)
                path = stroke.catmull_rom(path) if len(path) > 2 else path
                traced = (f"（沿线找到的路 {round(on * 100)}% 贴着线）" if on >= FOLLOW_SURE else
                          f"（只有 {round(on * 100)}% 贴着线，多半没认准线：放大看清线在哪，起点、终点写准，"
                          "拐弯多的在路上多给几个点）")
            path = stroke.resample(path)
        except (stroke.StrokeError, LiveError, OSError, TypeError, ValueError) as e:
            step.failed = True
            return f"{what} 失败：{e}"
        x0, y0 = path[0]
        self._sleep(self._mark(step, screen, (x0, y0, 0.0, 0.0)))
        self._check()
        press_along(self, step, driver, screen, path, stroke.seconds_for(path))
        self._sleep(STROKE_SETTLE)
        return what + traced + ink_note(driver, before, shot(driver), path)

    def _zoom(self, run: Run, d, driver) -> str:
        """放大看：先把整个窗口的截图交给模型，让它圈出要看的东西（位置以它在截图上圈的为准，编号只当提示），
        再截那一块放大交给模型看，回答当读到的内容交回。"""
        a = d.args
        target, ask = str(a.get("target") or ""), str(a.get("ask") or "")
        label = self._seen_label(driver, target) if target else label_of(ask)
        name = planner.step_name(a)  # 模型给的短名字（这一步放大的是哪一块）：字幕上写它，不抄那一长句
        step = self._begin(run, with_verb("放大看", name) if name else f"放大看「{label}」", d.think)
        if driver is None or self.look is None:
            step.failed, step.think = True, "这里放大不了"
            return f"{planner.ZOOMED}{label}」失败：这里放大不了"
        try:
            reveal = getattr(driver, "reveal", None)
            if target and reveal is not None:
                reveal(target)  # 要看的那一项在画面外：先滚进来，截图里才有它
            geo, img = driver.geometry(), driver.capture()
            k = geo.scale or 1.0
            import cv2
            ok, whole = cv2.imencode(".png", img)
            hint = f"{ask}（界面里相近的一项叫「{label}」，只是提示，以你在图上看到的为准）" if target else ask
            box = own_box(driver, target, geo) if target else None  # 程序知道它在哪：省一次问模型
            if box is not None:  # 同名的还有几个（「图标（右上方）」两个）：一起框进来，模型才比得出是哪个
                for other in _same_named(driver, target):
                    more = own_box(driver, other, geo)
                    if more is not None:
                        box = (min(box[0], more[0]), min(box[1], more[1]), max(box[2], more[2]), max(box[3], more[3]))
            if box is None and ok and not a.get("text") and self.look_whole is not None:
                answer, box = self.look_whole(whole.tobytes(), ask)  # 先看整张：看得清一次答完，看不清它顺手框出放大哪块
                self._touch()
                if answer:  # box 是回答依据的那一块：记下它，换题时比它（整个窗口换题时只变百分之一二，比不出来）
                    H, W = img.shape[:2]
                    area = (int(box[0] * W), int(box[1] * H), int(box[2] * W), int(box[3] * H)) if box else (0, 0, W, H)
                    scene.remember(run.looked, name or label, img, area)
                    return f"{planner.ZOOMED}{label}」（整张看），看到：\n{planner.as_data(answer)}"
            if box is None:
                box = self.locate(whole.tobytes(), hint) if ok and self.locate is not None else None
            if box is None:
                raise LiveError("在画面上没找到要看的东西")
            left, top, right, bottom = box
            x, y = left * geo.width - ZOOM_PAD, top * geo.height - ZOOM_PAD
            w, h = (right - left) * geo.width + 2 * ZOOM_PAD, (bottom - top) * geo.height + 2 * ZOOM_PAD
            if w < ZOOM_MIN or h < ZOOM_MIN:  # 圈得太细（只剩一条边）：以它的中心截一块够看的
                cx, cy = x + w / 2, y + h / 2
                w, h = max(w, ZOOM_MIN), max(h, ZOOM_MIN)
                x, y = cx - w / 2, cy - h / 2
            x0, y0 = max(0, int(x * k)), max(0, int(y * k))
            x1, y1 = max(x0 + 1, int((x + w) * k)), max(y0 + 1, int((y + h) * k))
            part = img[y0:y1, x0:x1]
            if not part.size:
                raise LiveError("这一块不在窗口里")
            scene.remember(run.looked, name or label, img, (x0, y0, x1, y1))
            grow = max(1.0, min(ZOOM_TIMES, ZOOM_SIDE / max(part.shape[:2])))
            big = cv2.resize(part, None, fx=grow, fy=grow, interpolation=cv2.INTER_CUBIC) if grow > 1 else part
            ok, buf = cv2.imencode(".png", big)
            if not ok:
                raise LiveError("截图存不了")
        except (LiveError, OSError, ValueError, TypeError) as e:
            step.failed, step.think = True, str(e)
            return f"{planner.ZOOMED}{label}」失败：{e}"
        cells = find_tiles(part)  # 一格一格的（选图题、相册）：几行几列由程序数，告诉模型
        grid = (f"这一块是 {grid_words(cells)} 的宫格图（格子号按行从左到右、从上到下数，1 开始）；"
                if cells and len(cells) >= 4 else "")
        read = sure_text(self.ocr, big) if a.get("text") and self.ocr is not None else ""
        if read:  # 认字的小模型有把握：直接用（零点几秒），不再问模型
            self._touch()
            return f"{planner.ZOOMED}{label}」（放大 {grow:.1f} 倍，认字），看到：\n{planner.as_data(read)}"
        seen = self.look(buf.tobytes(), ask)
        self._touch()
        if not seen:
            return f"{planner.ZOOMED}{label}」（放大 {grow:.1f} 倍）：{grid}还是看不清"
        return f"{planner.ZOOMED}{label}」（放大 {grow:.1f} 倍），{grid}看到：\n{planner.as_data(seen)}"

    def _spots(self, driver, looks: list[str]) -> list[tuple[float, float, float]]:
        """画面上几样东西（「绿色圆点」）各自的中心和半径，屏幕坐标；有一样没找到就报出来。"""
        import cv2
        if self.locate_many is None:
            raise LiveError("这里还看不了画面，写 points 坐标")
        geo, img = driver.geometry(), driver.capture()
        k, (H, W) = geo.scale or 1.0, img.shape[:2]
        boxes = self.locate_many(cv2.imencode(".png", img)[1].tobytes(), looks)
        missing = [x for x, b in zip(looks, boxes, strict=True) if b is None]
        if missing:
            raise LiveError(f"画面上没找到「{'」「'.join(missing)}」，换个说法（颜色、形状、在哪）再试")
        return [(geo.x + (b[0] + b[2]) / 2 * W / k, geo.y + (b[1] + b[3]) / 2 * H / k,
                 min((b[2] - b[0]) * W, (b[3] - b[1]) * H) / k / 2) for b in boxes]

    def _click_look(self, run: Run, d, driver, screen: Rect, areas: dict | None = None) -> str:
        """按看到的点（visual grounding）：要点的东西没有编号时（网页里一格格的图片、选图验证）。先找到那一块、
        截下来放大（在整个窗口截图上圈常多一张少一张），让模型一次圈出所有符合的，再像人一样一个个点下去。"""
        a = d.args
        task = str(a.get("task") or "").strip()  # 题目原文：连题目带图一起交给模型做（不先转述成要找什么）
        look, every, within = str(a.get("look") or task), bool(a.get("all")) or bool(task), str(a.get("within") or "")
        again = bool(a.get("again"))  # 明说要再点一次（取消选中）
        count = int(a.get("count") or 1)  # 每处连点几下（2 = 双击）
        solve = getattr(self, "solve", None)
        if driver is None or self.locate_all is None or self.locate is None or (task and solve is None):
            return f"按看到的点「{look}」失败：这里还看不了画面"
        name = planner.step_name(a)
        step = self._begin(run, with_verb("找", name) if name else f"找画面上的「{label_of(look)}」", d.think)
        try:
            import cv2
            geo, img = driver.geometry(), driver.capture()
            k = geo.scale or 1.0
            ok, whole = cv2.imencode(".png", img)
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
            big = cv2.resize(part, None, fx=grow, fy=grow, interpolation=cv2.INTER_CUBIC)
            ok, buf = cv2.imencode(".png", big)
            # 点过的那块换了样子（换了一批图、刷新了）：那条记录作废
            run.pressed[:] = [p for p in run.pressed if same_look(p[3], look_of(img, geo, p))]
            # 这件事里点过的位置告诉模型（放大图上的比例）：选中了长什么样说不准，不说它会又圈回已经选了的那张
            cw, ch = part.shape[1] / k, part.shape[0] / k  # 那一块多大（点）
            ax, ay = geo.x + x0 / k, geo.y + y0 / k
            done_boxes = [((px - pr - ax) / cw, (py - pr - ay) / ch, (px + pr - ax) / cw, (py + pr - ay) / ch)
                          for px, py, pr, _ in run.pressed if ax <= px <= ax + cw and ay <= py <= ay + ch]
            whats: list[str] = []
            cells = find_tiles(part) if every and not again and ok and self.pick_cells is not None else None
            picked: list[int] | None = None
            taken: list[int] = []
            if cells:  # 一格一格的（选图题、相册）：按格子判断，只露一部分也算，不按东西圈
                taken = [i for i, c in enumerate(cells, 1)
                         if any(cell_has(c, geo, x0, y0, k, p[0], p[1]) for p in run.pressed)]
                good, shown = cv2.imencode(".png", numbered(big, [grown(c, grow) for c in cells]))
                picked = self.pick_cells(shown.tobytes(), task or look, len(cells), (), taken) if good else None
            if picked is not None:
                ph_, pw_ = part.shape[:2]
                boxes = [(c[0] / pw_, c[1] / ph_, c[2] / pw_, c[3] / ph_) for c in (cells[i - 1] for i in picked)]
                whats = [f"第 {i} 格" for i in picked]
            elif task and ok:  # 看图做题：按点的先后，每处带「是什么」。先让认字小模型试（快），没把握再交给大模型
                solved = chars_by_ocr(self.ocr, big, task) if self.ocr is not None else None
                if solved is None:
                    solved = solve(buf.tobytes(), task, [] if again else done_boxes)
                whats, boxes = [w for w, _ in solved], [b for _, b in solved]
            else:
                boxes = self.locate_all(buf.tobytes(), look, [] if again else done_boxes) if ok else []
            if picked == []:  # 按格子看过了：一格都不用选
                step.name = f"「{label_of(look)}」没有要选的格子"
                self._touch()
                return (f"按格子判断「{look}」：{grid_words(cells)}"
                        + (f"，已经选上的第 {'、'.join(map(str, taken))} 格不算" if taken else "")
                        + "，没有要选的了：这一题选完了，直接提交（点「验证」「下一步」这类按钮），不用回头再查")
            if not boxes and reused:  # 上一下找的那一块里没有：可能不在同一块，重新找一块再试一次
                areas.pop(within, None)
                return self._click_look(run, d, driver, screen, areas)
        except (LiveError, OSError, ValueError, TypeError) as e:
            step.failed, step.think = True, str(e)
            return f"按看到的点「{look}」失败：{e}"
        if not boxes:
            step.name = f"画面上没找到「{label_of(look)}」"
            self._touch()
            return f"按看到的点「{look}」：画面上没找到这样的东西（没有点）"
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
        fresh = fresh if every else fresh[:1]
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
                    driver.click_at(cx, cy, count=count) if count > 1 else driver.click_at(cx, cy)
                except LiveError as e:
                    one.failed, one.think = True, str(e)
                    break
                one.hit = True
                clicked += 1
                # 以画面为准：点的那一块变了才算点上（选中、取消都是变化）；没变 = 没点上，不记，下次还能再点
                if nxt is not None:
                    nxt(SETTLE)
                took = moved((cx - radius, cy - radius, 2 * radius, 2 * radius)) if moved is not None else None
                if took is False:
                    dead += 1
                    one.think = "点了，这一块没有变化"
                elif again:  # 明说再点一次：点过的那处取消了，从记录里拿掉
                    run.pressed[:] = [p for p in run.pressed
                                      if (p[0] - cx) ** 2 + (p[1] - cy) ** 2 > max(p[2], radius) ** 2]
                else:
                    with suppress(Exception):  # 记下点完后这一块的样子（截不到就不记）
                        now = driver.capture()
                        after = look_of(now, driver.geometry(), (cx, cy, radius))
                        run.pressed.append((cx, cy, radius, after))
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
        swapped, rounds, more_cells = len(changed), 0, []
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
                hits = (self.pick_cells(shown.tobytes(), task or look, len(cells), redo, ()) or []) if good else []
                hits = [i for i in hits if (picked + more_cells).count(i) < CELL_CLICKS]  # 同一格最多点这么多次：不来回点
                more_cells += hits
                targets = [cell_spot(cells[i - 1], geo, x0, y0, k) for i in hits]
                named.update({sp: f"第 {i} 格" for sp, i in zip(targets, hits, strict=True)})
                changed, base = press(targets, now), now
        self._settled(driver, seen)
        if cells and picked is not None:
            chosen = sorted(set(picked) | set(more_cells))
            tail = ""
            if rounds:
                tail = (f"；点过的格子换了新图，又看了 {rounds} 轮" +
                        (f"，新图里又选了第 {'、'.join(map(str, more_cells))} 格" if more_cells else "，新图里没有要选的"))
            finished = (f"。停下了，在打转：{'；'.join(cycling)}。别再点这一格，看清它现在是不是已经选上，选上了就直接提交"
                        if cycling else
                        "。现在没有要选的了，这一题选完了：直接提交（点「验证」「下一步」这类按钮），不用回头再查" if not changed
                        else f"。换了 {SWAP_ROUNDS} 轮还在出新图，再用 click_look 看一次")
            return (f"按格子判断「{look}」（{grid_words(cells)}，只露一部分的也算）：选了第 {'、'.join(map(str, chosen))} 格"
                    + (f"，其中 {dead} 格点了没有变化（可能没点上，可以再点）" if dead else "") + tail + finished
                    + new_texts(seen, getattr(self, "_after", {}), getattr(self, "_flashes", {})))
        order = "，按顺序点的是：" + "、".join(w for w in whats if w) if whats else ""
        return (f"按看到的点「{look}」：点了 {clicked} 处{order}"
                + (f"，其中 {dead} 处点了那一块没有变化（可能没点上，可以再点）" if dead else "")
                + (f"；点过的 {swapped} 处整块换成了新的内容（不只是打勾），新内容里可能还有要找的：提交前再看一遍"
                   if swapped else "")
                + (f"，跳过 {skipped} 处这件事里点过的（再点会取消选中；真要取消写 again: true）" if skipped else "")
                + new_texts(seen, getattr(self, "_after", {}), getattr(self, "_flashes", {})))

    def _drag_look(self, run: Run, d, driver, screen: Rect) -> str:
        """按看到的拖：拖住 look，让 moving（不写就是 look 自己）对准 to_look（滑块拼图：拖滑块，让拼图块对准缺口）。
        看图框出这几样；moving 和 to_look 一样大时（拼图块和缺口）拿它的轮廓在 to_look 附近比对出准确位置；
        像人一样按住拖过去，先不松手，截图看还差多少，补上再松手。"""
        a = d.args
        if a.get("from_cell") is not None:  # 按格子号拖：格子由程序数，不靠看图估位置
            return drag_cells(self, run, d, driver, screen)
        if a.get("path"):  # 沿通道拖：路由程序认出来、找出来，中途不松手
            return drag_path(self, run, d, driver, screen)
        look, target = str(a.get("look") or ""), str(a.get("to_look") or "")
        moving = str(a.get("moving") or "")
        side = None  # 它只能往哪边挪（按住试推时才知道）
        if driver is None or self.locate_many is None or not hasattr(driver, "mouse_event"):
            return f"按看到的拖「{look}」失败：这里还拖不了"
        step = self._begin(run, f"找「{label_of(look)}」和「{label_of(target)}」", d.think)
        import cv2
        try:
            geo, img = driver.geometry(), driver.capture()
            k = geo.scale or 1.0
            names = [f"{look}（能按住拖动的那个把手、按钮）", target, *([moving] if moving else [])]
            boxes = self.locate_many(cv2.imencode(".png", img)[1].tobytes(), names)
        except (LiveError, OSError, ValueError, TypeError) as e:
            step.failed, step.think = True, str(e)
            return f"按看到的拖「{look}」失败：{e}"
        H, W = img.shape[:2]
        px = [None if b is None else (b[0] * W, b[1] * H, b[2] * W, b[3] * H) for b in boxes]
        grip, goal, mover = px[0], px[1], (px[2] if moving else px[0])
        if mover is None:  # 模型没认出要动的那块：先当是把手，按住试挪时看画面上谁跟着动，那块才是
            mover = grip
        if grip is None or goal is None:
            missing = "、".join(n for n, b in zip(names[:2], px[:2], strict=True) if b is None)
            step.failed, step.think = True, f"画面上没找到：{missing}"
            return f"按看到的拖「{look}」失败：画面上没找到 {missing}"
        center = lambda b: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)  # noqa: E731
        patch = crop_box(img, mover)
        aim = fit_into(img, patch, mover, goal) if patch is not None else None  # 轮廓比对出的准确位置
        gx, gy = aim or center(goal)
        mx, my = center(mover)
        dx, dy = (gx - mx) / k, (gy - my) / k  # 要挪多远（屏幕上的点）
        sx, sy = geo.x + center(grip)[0] / k, geo.y + center(grip)[1] / k
        one = self._begin(run, f"按住「{label_of(look)}」", d.think, "click")
        self._sleep(self._mark(one, screen, (sx - 4, sy - 4, 8, 8)))
        mx0, my0, mx1, my1 = (v / k for v in mover)
        mover_pts = (geo.x + mx0, geo.y + my0, mx1 - mx0, my1 - my0)  # 要动的那块（屏幕上的点）
        moved = getattr(driver, "changed_at", None)
        nxt = getattr(driver, "next_change", None)

        boxes_now = getattr(driver, "changed_boxes", None)

        def grabbed() -> bool | None:
            """拖住东西没有，以画面为准：认出的要动的那块变了，或者按下那一点以外有东西变了（把手自己跟着走了）都算。
            不只信模型认的那块：它认错了（把不动的坑当成要动的），东西明明在动也会被当成没拖住。"""
            if moved is None:
                return None
            if nxt is not None:
                nxt(0.3)
            if moved(mover_pts):
                return True
            here = (geo.x + grip[0] / k, geo.y + grip[1] / k, (grip[2] - grip[0]) / k, (grip[3] - grip[1]) / k)
            return any(beyond(b, here) for b in (boxes_now() or [])) if boxes_now is not None else False
        try:
            driver.mouse_event("down", sx, sy)
            one.hit = True
            self._touch()
            first_x, first_y = sx, sy  # 按下的地方：直播窗里从这里拉线
            # 先挪一小段，看画面上谁跟着挪了同样的距离：那才是真正跟着动的（形状一样的假坑模型会认错）
            real = self._probe_mover(driver, img, geo, sx, sy, dx, dy, grip, mover)
            if real is False:  # 什么都没动：多半按在了字上。松开，自己再找一次能按住的把手，按住再试
                driver.mouse_event("up", sx, sy)
                alt = self.locate(cv2.imencode(".png", img)[1].tobytes(),
                                  f"「{look}」那一条上，可以用鼠标按住拖动的那个小按钮或把手（不是上面写的字）")
                if alt is not None:
                    grip = (alt[0] * W, alt[1] * H, alt[2] * W, alt[3] * H)
                    sx, sy = geo.x + center(grip)[0] / k, geo.y + center(grip)[1] / k
                    self._sleep(self._mark(one, screen, (sx - 4, sy - 4, 8, 8)))
                    driver.mouse_event("down", sx, sy)
                    first_x, first_y = sx, sy
                    real = self._probe_mover(driver, img, geo, sx, sy, dx, dy, grip, mover)
            if real is False:
                driver.mouse_event("up", sx, sy)
                one.failed, one.think = True, "按住挪了一下，什么都没跟着动"
                return (f"按看到的拖「{look}」：按住挪了一下，画面上什么都没跟着动，多半没按在能拖的东西上。"
                        "换个说法再找要按住的地方（比如滑轨上的按钮、把手）")
            free: tuple[bool, bool] = (True, True)
            gain = [1.0, 1.0]  # 手挪 1 点它挪几点（每个方向分开）
            home = mover  # 要挪的那块原来在哪（截图像素）：松手后看它弹没弹回来
            if real is not None:
                # 手挪了、它跟着挪了、它挪之前的框和画面、横竖跟没跟着动
                (wx, wy), _hand, (tx, ty), mover, img, free = real
                home = mover
                side = blocked_side(dx, dy, wx, wy, free)  # 朝目标推不动、反过来才动：它顶在头上，只能往反方向走
                if side and behind(mover, goal, side):  # 认出的目标在它走不到的那一边：多半认错了，在能走的那边再找
                    goal = self._goal_toward(img, target, moving or look, mover, side)
                    if goal is None:
                        driver.mouse_event("up", sx + wx, sy + wy)
                        one.failed, one.think = True, f"它只能往{side[2][0]}挪，目标却在另一边"
                        return (f"按看到的拖「{look}」：「{moving or look}」只能往{side[2][0]}挪，认出的「{target}」却在另一边，"
                                f"多半认错了；它{side[2]}也没找到像「{target}」的地方。看清楚要对准的是哪一块，换个说法再描述")
                gain = [tx / wx if abs(wx) > 2 and free[0] else 1.0, ty / wy if abs(wy) > 2 and free[1] else 1.0]
                patch = crop_box(img, mover)
                own = covers(goal, mover)  # 模型把要挪的那块自己当成了目标（拼图块认成缺口）
                aim = fit_into(img, patch, mover, None if own else goal, free) if patch is not None else None
                if own and aim is None:
                    driver.mouse_event("up", sx + wx, sy + wy)
                    one.failed, one.think = True, "认出的目标就是要挪的那块自己"
                    return (f"按看到的拖「{look}」：认出的「{target}」就是要挪的那块自己，它能走的那条线上也没比出位置。"
                            "换个说法描述要对准的地方（比如图上凹进去、颜色发暗的那个空位）")
                sx, sy = sx + wx, sy + wy
                mover = (mover[0] + tx * k, mover[1] + ty * k, mover[2] + tx * k, mover[3] + ty * k)  # 它现在在这
            gx, gy = aim or center(goal)

            def hand_for(err_x: float, err_y: float) -> tuple[float, float]:
                """它还差 (err_x, err_y) 点：手要挪多少（按它跟手的比例；跟不动的方向不挪）。"""
                return (err_x / gain[0] if free[0] else 0.0, err_y / gain[1] if free[1] else 0.0)
            mx, my = center(mover)
            dx, dy = hand_for((gx - mx) / k, (gy - my) / k)
            # 拖的那一段：光标在直播窗里沿着同样的路游过去，事件按同样的时间发
            seg = self._begin(run, f"拖到「{label_of(target)}」", d.think, "drag")
            seg.drag = on_screen(screen, first_x, first_y)
            took = self._mark(seg, screen, (sx + dx - 4, sy + dy - 4, 8, 8))
            got = human_drag(driver, self._sleep, sx, sy, dx, dy, seconds=took, grabbed=grabbed if real is None else None)
            if got is None:
                driver.mouse_event("up", sx + dx * 0.2, sy + dy * 0.2)
                seg.failed, seg.think = True, "按住拖了，但它没跟着动"
                return (f"按看到的拖「{look}」：按住拖了，但「{moving or look}」没跟着动，多半没按在能拖的东西上。"
                        "换个说法再找要按住的地方（比如滑轨上的按钮、把手）")
            ex, ey = got
            # 边拖边看（visual servoing）：不松手，截图看它实际到了哪，按它实际跟手的比例补；挪了手它不动的方向从此不挪
            left = None
            if patch is not None:
                was, moved_hand = (mx, my), (dx, dy)
                guess = (mover[0] + gx - mx, mover[1] + gy - my, mover[2] + gx - mx, mover[3] + gy - my)
                for _ in range(SERVO_MAX):
                    now = find_near(driver.capture(), patch, guess)
                    if now is None:
                        break
                    both = free[0] and free[1]
                    for axis in (0, 1):  # 刚才手挪了、它实际挪了多少：更新比例；手挪了它没动 = 这个方向动不了
                        if abs(moved_hand[axis]) > 2:
                            went = (now[axis] - was[axis]) / k
                            if abs(went) < 0.2 * abs(moved_hand[axis]):
                                free = (False, free[1]) if axis == 0 else (free[0], False)
                            else:
                                gain[axis] = went / moved_hand[axis]
                    if both and free[0] != free[1]:
                        # 拖着才看出它只能沿一条线走：目标只可能在这条线上，沿线按轮廓重找（别处形状一样的假缺口不算）
                        on_line = fit_into(img, patch, home, None, free)
                        if on_line is not None:
                            gx, gy = on_line
                            guess = (mover[0] + gx - mx, mover[1] + gy - my, mover[2] + gx - mx, mover[3] + gy - my)
                    left = ((gx - now[0]) / k, (gy - now[1]) / k)
                    rx, ry = hand_for(*left)
                    if (rx * rx + ry * ry) ** 0.5 <= SERVO_DONE:
                        break
                    ex, ey = human_drag(driver, self._sleep, ex, ey, rx, ry, steps=6) or (ex + rx, ey + ry)
                    was, moved_hand = now, (rx, ry)
                    nx, ny = now[0] + rx * gain[0] * k, now[1] + ry * gain[1] * k  # 补完它该在的地方
                    half_w, half_h = (mover[2] - mover[0]) / 2, (mover[3] - mover[1]) / 2
                    guess = (nx - half_w, ny - half_h, nx + half_w, ny + half_h)
            # 松手前读一次画面：松手那一下冒出来的提示（「验证失败，请重试」，随后换新题就没了）才算新出现的
            seen = dict(driver.elements())
            self._sleep(DRAG_HOLD)
            driver.mouse_event("up", ex, ey)
            dx, dy = ex - first_x, ey - first_y
        except LiveError as e:
            one.failed, one.think = True, str(e)
            with suppress(Exception):
                driver.mouse_event("up", sx, sy)
            return f"按看到的拖「{look}」失败：{e}"
        seg.hit = True
        self._touch()
        self._settled(driver, seen)
        off = f"（松手时看着还差 {round(left[0])}, {round(left[1])} 点）" \
            if left is not None and (left[0] ** 2 + left[1] ** 2) ** 0.5 > 3 * SERVO_DONE else ""
        with suppress(Exception):  # 看不出来就照常报
            after = driver.capture()
            if redrawn(img, after, home, goal):  # 过了（进了下一关）和没过（换了新题）都会整块重画：不算失败，照页面上说的
                off += "；松手后这一块画面整个换了（过了就是到了下一步，没过就是换了新题），看页面上的提示和现在的画面再定"
            elif bounced(img, after, home, goal):
                seg.failed, seg.think = True, "拖完又弹回原处"
                off += "；松手后它又弹回了原处，没成（多半没对准；看清它和要对准的地方差多少再拖）"
        return (f"按看到的拖「{look}」：让「{moving or look}」对准「{target}」，拖了 {round(dx)}, {round(dy)} 点"
                + ("（按轮廓对准）" if aim else "") + off
                + new_texts(seen, getattr(self, "_after", {}), getattr(self, "_flashes", {})))

    def _seer(self):
        """以图搜图的模型：已经有就用；模型文件刚下好（设置里下的）就现在造一个；没下就 None。"""
        if self.see is None and self.make_see is not None and self.models is not None and not self.models.missing(("dino",)):
            self.see = self.make_see()
        return self.see

    def _swapped(self, before_img, after_img, geo, spot) -> bool:
        """点完这一块整块换成了别的内容（不只是选上、打了勾、亮了一下）：交给统一核对（画面 → 以图搜图 → 模型）；
        都看不出来再比像素。"""
        a, b = spot_of(before_img, geo, spot), spot_of(after_img, geo, spot)
        if a is None or b is None:
            return False
        if self._verifier is None:
            self._verifier = Verifier(see=self._seer, ask=self.same_cell)
        verdict = self._verifier.replaced(a, b)
        if verdict.outcome != "unsure":
            return verdict.outcome == "replaced"
        before, after = look_of(before_img, geo, spot), look_of(after_img, geo, spot)
        return before is not None and after is not None and float(np.mean(np.abs(before - after))) > LOOK_SWAPPED

    def _goal_toward(self, img, target: str, mover_name: str, mover, side):
        """要对准的地方只在要拖的那块的 side 那一边重新找一次（截图像素的框）；找不到、还在反方向都算没有。"""
        import cv2
        try:
            box = self.locate_many(cv2.imencode(".png", img)[1].tobytes(), [toward(target, mover_name, side)])[0]
        except (LiveError, OSError, ValueError, TypeError, IndexError):
            return None
        if box is None:
            return None
        H, W = img.shape[:2]
        goal = (box[0] * W, box[1] * H, box[2] * W, box[3] * H)
        return None if behind(mover, goal, side) else goal

    def _probe_mover(self, driver, img, geo, sx: float, sy: float, dx: float, dy: float, grip, mover=None):
        """按住以后朝目标拖出头一小段（PROBE 点，就是正式拖动的开头；推不动就反过来推一下，不往别的方向试），
        看画面上哪一块整块跟着挪了、实际挪了多少：
        返回 (手挪了的 (x, y) 点, 同上, 那块实际挪了的 (x, y) 点, 它原来的框·截图像素, 挪之前的画面,
        它在横、竖方向上跟没跟着动)；什么都没变 = False（没按住能拖的东西）；看不出来（没接画面流、对不上）= None。
        不预设它和手挪得一样：有的东西只能沿一个方向走，手斜着挪它也只沿那个方向动。"""
        boxes = getattr(driver, "changed_boxes", None)
        if boxes is None:
            return None
        n = (dx * dx + dy * dy) ** 0.5
        ux, uy = (dx / n, dy / n) if n else (1.0, 0.0)
        hand = (ux * PROBE, uy * PROBE)
        human_drag(driver, self._sleep, sx, sy, *hand, steps=6)
        nxt = getattr(driver, "next_change", None)
        if nxt is not None:
            nxt(0.4)
        changed = boxes()
        if changed is None:
            return None
        if not changed:
            # 朝目标推不动：可能是按住了、只是这个方向走不了（顶到头、只能沿别的方向走）。先别松手（松手可能就算一次），
            # 反过来推一下：也不动才是没按住能拖的东西
            human_drag(driver, self._sleep, sx + hand[0], sy + hand[1], -2 * hand[0], -2 * hand[1], steps=8)
            hand = (-hand[0], -hand[1])  # 从按下的地方算，手一共挪了这么多
            if nxt is not None:
                nxt(0.4)
            changed = boxes()
            if changed is None:
                return None
            if not changed:
                return False
        # 变化检测常只报出那块东西的一条边（里面挪前挪后颜色差不多）：量它挪了多少之前，按手挪的距离把范围往四周放宽，
        # 整块都框进来（它最多挪手那么远）
        reach = max(abs(hand[0]), abs(hand[1])) + REACH_PAD
        wide = [(x - reach, y - reach, w + 2 * reach, h + 2 * reach) for x, y, w, h in changed]
        after = driver.capture()
        # 先找被把手带着动的那块；没认出来就看把手自己怎么动（只横着走 = 只能水平拖，第一下就不斜着拖）
        got = self._moved_block(img, after, geo, wide, grip) or self._moved_block(img, after, geo, wide, grip, skip_grip=False)
        if got is None and mover is not None:  # 变化里认不出整块平移的：在挪后的画面里直接找认出的那块，量它挪了多少
            got = followed(img, after, mover, geo.scale or 1.0)
        if got is None:
            return None
        (tx, ty), box = got
        free = (abs(hand[0]) > 2 and abs(tx) > 0.3 * abs(hand[0]), abs(hand[1]) > 2 and abs(ty) > 0.3 * abs(hand[1]))
        return hand, hand, (tx, ty), box, img, free

    @staticmethod
    def _moved_block(img, after, geo, changed, grip, skip_grip: bool = True):
        """变了的那几块里，哪一块是整块平移了的：((挪了的 x, y 点), 它原来的框·截图像素)。
        skip_grip：把手自己不算（要找的是被它带着动的）；别的都没认出来时，再看把手自己怎么动。"""
        import cv2
        k = geo.scale or 1.0
        gx0, gy0, gx1, gy1 = grip
        for bx, by, bw, bh in changed:
            x0, y0 = int((bx - geo.x) * k), int((by - geo.y) * k)  # 屏幕上的点 → 截图像素
            x1, y1 = int(x0 + bw * k), int(y0 + bh * k)
            if skip_grip and x0 < gx1 and gx0 < x1 and y0 < gy1 and gy0 < y1:  # 把手自己不算：要找的是被它带着动的
                continue
            was, now = img[y0:y1, x0:x1], after[y0:y1, x0:x1]
            if was.shape != now.shape or min(was.shape[:2]) < 16:
                continue
            a, b = (cv2.cvtColor(x, cv2.COLOR_BGR2GRAY).astype(np.float32) for x in (was, now))
            # 满屏杂色这类不动的背景会把相关峰压得很低（实测 0.04）：门槛放低，挪得对不对由下面只看那块东西的核对来把关
            (tx, ty), response = cv2.phaseCorrelate(a.copy(), b.copy())
            tx, ty = round(tx), round(ty)
            if response < PROBE_PEAK or (tx * tx + ty * ty) < 9:
                continue
            # 那一块原来在哪：变了的这块 = 原来的位置 ∪ 新位置
            ox0, oy0 = x0 + max(0, -tx), y0 + max(0, -ty)
            ox1, oy1 = x1 - max(0, tx), y1 - max(0, ty)
            old, new = img[oy0:oy1, ox0:ox1], after[oy0 + ty:oy1 + ty, ox0 + tx:ox1 + tx]
            if old.shape != new.shape or not old.size:
                continue
            # 只核对那块东西本身：原位置变了、挪过去的位置也变了的像素（被它盖住又露出来的背景不算）
            gone = cv2.absdiff(old, after[oy0:oy1, ox0:ox1]).max(axis=2) >= STILL_DIFF
            came = cv2.absdiff(new, img[oy0 + ty:oy1 + ty, ox0 + tx:ox1 + tx]).max(axis=2) >= STILL_DIFF
            body = gone & came
            if body.sum() >= MIN_BODY and float(cv2.absdiff(old, new)[body].mean()) < PROBE_SAME:
                return (tx / k, ty / k), tight(img, after, (ox0, oy0, ox1, oy1))
        return None

    def _look_area(self, png: bytes, look: str, within: str):
        """要在哪一块里找：说了 within 就找它；没说就找放着这类东西的那一整块（整张大图、整个宫格），不只框那一个。"""
        return self.locate(png, within or f"放着「{look}」这类东西的那一整块区域（整张大图、整个宫格，整块框住；"
                                          "不要只框那一个东西）")

    def _seen_label(self, driver, ref: str) -> str:
        """编号对应的控件名字（画面上找不到就用编号本身）。"""
        try:
            return dict(driver.elements()).get(ref, ref)
        except (LiveError, AttributeError):
            return ref


@tool("zoom", window=True)
def _do_zoom(rt, c: Turn) -> None:
    c.done.append(rt._zoom(c.run, c.d, c.driver))


@tool("click_look", window=True)
def _do_click_look(rt, c: Turn) -> None:
    a = c.args
    looks = [str(x) for x in a.get("looks") or [] if str(x).strip()] or [str(a.get("look") or "")]
    areas = {}  # 依次点几样：多半在同一块里，那一块只找一次
    rest = {k: v for k, v in a.items() if k not in ("look", "looks")}
    for i, look in enumerate(looks):
        if i and not rt._inbox.empty():  # 点到一半你说话了：先听你的
            c.done.append(HOLD_NOTE)
            break
        c.done.append(rt._click_look(c.run, Sub("click_look", {**rest, "look": look}, c.d.think), c.driver, c.screen,
                                     areas if len(looks) > 1 else None))
        if "没找到这样的东西" in c.done[-1] or "失败" in c.done[-1]:
            break


@tool("drag_look", window=True)
def _do_drag_look(rt, c: Turn) -> None:
    c.done.append(rt._drag_look(c.run, c.d, c.driver, c.screen))
