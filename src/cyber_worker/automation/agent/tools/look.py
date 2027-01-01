"""看画面动手：放大看、按看到的点 / 拖、描线"""

from __future__ import annotations

import re
from contextlib import suppress

import numpy as np

from cyber_worker.automation import stroke
from cyber_worker.automation.agent.base import (
    Driver,
    LiveError,
    Rect,
)
from cyber_worker.automation.agent.common import (
    DRAG_HOLD,
    human_drag,
    new_texts,
    on_screen,
    same_part,
    sharp,
    shot,
)
from cyber_worker.automation.agent.guards import scene
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import (
    Run,
)
from cyber_worker.automation.agent.tools import candidates
from cyber_worker.automation.agent.tools.drag_cells import drag_cells
from cyber_worker.automation.agent.tools.drag_path import drag_path, press_along
from cyber_worker.automation.agent.tools.drag_turn import drag_turn
from cyber_worker.automation.agent.tools.look_image import (
    NOT_INKED,
    behind,
    beyond,
    blocked_side,
    bounced,
    covers,
    crop_box,
    find_near,
    fit_into,
    follow_line,
    followed,
    ink_note,
    own_box,
    page_only,
    redrawn,
    tight,
    toward,
)
from cyber_worker.automation.agent.tools.whole import hold_point, ready
from cyber_worker.automation.vision.tiles import find_tiles, grid_words, whole_grid
from cyber_worker.engine import planner

GRIP_HINT = "（能按住拖动的那个把手、按钮、图标本身；题目、提示文字里画的示意小图不算）"
PROBE = 24.0  # 按住以后先挪这么多点，看谁跟着动
PROBE_WAIT = 0.2  # 试探推到头还没见变化时，最多再等这么久（画面流有延迟）；推的途中一见变化就收住，不停手干等


REACH_PAD = 8.0  # 量挪了多少时，变了的那块按手挪的距离放宽以后再多放这么多点


STILL_DIFF = 10.0  # 试挪前后差不到这么多的像素算没动


PROBE_PEAK = 0.02  # 相位相关的峰至少这么高才拿它的位移去核对


MIN_BODY = 64      # 核对「整块挪了」至少要这么多个像素是那块东西本身


PROBE_SAME = 18.0  # 挪过去以后和原来的样子平均每像素差不到这么多，算同一块（整块跟着挪了）


SERVO_MAX = 5  # 边拖边看：拖过去以后最多再看着补几下


STAYED = 4.0  # 从按下到松手一共挪不到这么多点：等于没拖
SERVO_DONE = 1.5  # 还差不到这么多点就算对准了


STROKE_NAMES = {"path": "一笔", "line": "直线", "rect": "矩形", "ellipse": "圆", "polygon": "多边形", "follow": "沿线描"}


FOLLOW_SURE = 0.7  # 沿线描时找出的路至少这么多贴着线，才算认准了线




STROKE_SETTLE = 0.3  # 松手后等程序把这一笔画完再比


def _same_named(driver, ref: str) -> list[str]:
    """画面上和这一项同名的其它编号（名字一样，模型分不清是哪个）。"""
    try:
        items = list(driver.elements())
    except (LiveError, AttributeError):
        return []
    name = dict(items).get(ref)
    return [r for r, t in items if t == name and r != ref] if name else []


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
        pressed: list = []  # 笔还按着时的样子：有的页面一松手就判对错、清掉笔迹换新题，松手后再看就以为没画上
        press_along(self, step, driver, screen, path, stroke.seconds_for(path), held=lambda: pressed.append(shot(driver)))
        self._sleep(STROKE_SETTLE)
        note = ink_note(driver, before, pressed[0], path) if pressed and pressed[0] is not None else ""
        if not note or note.startswith(NOT_INKED):  # 按着时没墨：有的程序松手才画出来，再看松手后的
            note = ink_note(driver, before, shot(driver), path)
        return what + traced + note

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
            fine = sharp(driver)  # 手机、平板：给模型看设备上的原图
            ok, whole = cv2.imencode(".png", fine if fine is not None else img)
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
                    grid = _grid_note(img[area[1]:area[3], area[0]:area[2]]) if box else ""  # 整张答完也数格子
                    return f"{planner.ZOOMED}{label}」（整张看），{grid}看到：\n{planner.as_data(answer)}"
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
            part = same_part(fine, img, part, x0, y0)
            grow = max(1.0, min(ZOOM_TIMES, ZOOM_SIDE / max(part.shape[:2])))
            big = cv2.resize(part, None, fx=grow, fy=grow, interpolation=cv2.INTER_CUBIC) if grow > 1 else part
            ok, buf = cv2.imencode(".png", big)
            if not ok:
                raise LiveError("截图存不了")
        except (LiveError, OSError, ValueError, TypeError) as e:
            step.failed, step.think = True, str(e)
            return f"{planner.ZOOMED}{label}」失败：{e}"
        grid = _grid_note(part)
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

    def _drag_look(self, run: Run, d, driver, screen: Rect) -> str:
        """按看到的拖：拖住 look，让 moving（不写就是 look 自己）对准 to_look（滑块拼图：拖滑块，让拼图块对准缺口）。
        看图框出这几样；moving 和 to_look 一样大时（拼图块和缺口）拿它的轮廓在 to_look 附近比对出准确位置；
        像人一样按住拖过去，先不松手，截图看还差多少，补上再松手。"""
        a = d.args
        if a.get("from_cell") is not None or a.get("restore"):  # 按格子号拖：格子由程序数，不靠看图估位置
            return drag_cells(self, run, d, driver, screen)
        if a.get("angle") is not None:  # 转到某个角度（表盘指针、旋钮）：位置由程序按角度算
            return drag_turn(self, run, d, driver, screen)
        if a.get("path"):  # 沿通道拖：路由程序认出来、找出来，中途不松手
            return drag_path(self, run, d, driver, screen)
        look, target = str(a.get("look") or ""), str(a.get("to_look") or "")
        moving = str(a.get("moving") or "")
        side = None  # 它只能往哪边挪（按住试推时才知道）
        if driver is None or self.locate_many is None or not hasattr(driver, "mouse_event"):
            return f"按看到的拖「{look}」失败：这里还拖不了"
        step = self._begin(run, f"找「{label_of(look)}」和「{label_of(target)}」", d.think)
        try:
            geo, img = driver.geometry(), driver.capture()
            k = geo.scale or 1.0
            names = [f"{look}{GRIP_HINT}", target, *([moving] if moving else [])]
            boxes = self.locate_many(self._page_png(driver, img, geo), names)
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
        # 按住的点：按轮廓找离边最远的一点（框的中心可能落在空处）；没有认整体就用框的中心
        hold = (lambda b: hold_point(self, img, b) or center(b)) if ready(self, run) else center
        # 同样的东西有好几个（题目里一个、画面里一个）：按可能性排好，拖不动就换下一个
        page_png = self._page_png(driver, img, geo)
        grips, found = candidates.ranked(self, driver, img, geo, page_png, look,
                                         f"能用鼠标按住、拖到「{target}」那里去的「{look}」", first=grip, goal=goal)
        if grips and grips[0] != grip:
            grip = grips[0]
            if not moving:
                mover = grip
        spare = grips[1:candidates.TRIES]
        patch = crop_box(img, mover)
        aim = fit_into(img, patch, mover, goal) if patch is not None else None  # 轮廓比对出的准确位置
        gx, gy = aim or center(goal)
        mx, my = center(mover)
        dx, dy = (gx - mx) / k, (gy - my) / k  # 要挪多远（屏幕上的点）
        sx, sy = geo.x + hold(grip)[0] / k, geo.y + hold(grip)[1] / k
        one = self._begin(run, f"按住「{label_of(look)}」", d.think, "click")
        self._sleep(self._mark(one, screen, (sx - 4, sy - 4, 8, 8)))
        mx0, my0, mx1, my1 = (v / k for v in mover)
        mover_pts = (geo.x + mx0, geo.y + my0, mx1 - mx0, my1 - my0)  # 要动的那块（屏幕上的点）
        picked = f"（画面上像「{look}」的有 {found} 个，挑了最像能拖的那个）" if found > 1 else ""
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
            if real is False:  # 什么都没动：松开再说
                driver.mouse_event("up", sx, sy)
            if real is False and not spare:  # 也没别的候选：多半按在了字上。自己再找一次能按住的把手
                alt = self.locate(page_png,
                                  f"「{look}」那一条上，可以用鼠标按住拖动的那个小按钮、把手或图标本身（不是上面写的字，也不是题目里画的示意小图）")
                if alt is not None:
                    spare = [(alt[0] * W, alt[1] * H, alt[2] * W, alt[3] * H)]
            tried = 1
            while real is False and spare:  # 按住挪了没东西跟着动：换下一个候选（按可能性排好的）
                if tried > 1:
                    driver.mouse_event("up", sx, sy)
                grip, spare, tried = spare[0], spare[1:], tried + 1
                if not moving:
                    mover = grip
                    patch = crop_box(img, mover)
                    aim = fit_into(img, patch, mover, goal) if patch is not None else None
                    mover_pts = (geo.x + mover[0] / k, geo.y + mover[1] / k, (mover[2] - mover[0]) / k, (mover[3] - mover[1]) / k)
                sx, sy = geo.x + hold(grip)[0] / k, geo.y + hold(grip)[1] / k
                mx, my = center(mover)
                dx, dy = ((aim or center(goal))[0] - mx) / k, ((aim or center(goal))[1] - my) / k
                self._sleep(self._mark(one, screen, (sx - 4, sy - 4, 8, 8)))
                driver.mouse_event("down", sx, sy)
                first_x, first_y = sx, sy
                real = self._probe_mover(driver, img, geo, sx, sy, dx, dy, grip, mover)
            if tried > 1 and real is not False:
                picked = (f"（画面上像「{look}」的有 {found} 个，前 {tried - 1} 个按住拖不动，第 {tried} 个才是）"
                          if found >= tried else "（第一下按住的地方拖不动，换了个地方按住才拖动）")
            if real is False:
                if tried > 1:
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
                    ex, ey = human_drag(driver, self._sleep, ex, ey, rx, ry, ) or (ex + rx, ey + ry)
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
            elif (dx * dx + dy * dy) ** 0.5 < STAYED:
                seg.failed, seg.think = True, "几乎没挪"
                off += "；几乎没挪：程序以为它已经对准了。看一眼现在的画面，没对准就把要对准的地方说得更具体再拖"
            elif bounced(img, after, home, goal):
                seg.failed, seg.think = True, "拖完又弹回原处"
                off += "；松手后它又弹回了原处，没成（多半没对准；看清它和要对准的地方差多少再拖）"
        return (f"按看到的拖「{look}」：让「{moving or look}」对准「{target}」，拖了 {round(dx)}, {round(dy)} 点"
                + ("（按轮廓对准）" if aim else "") + picked + off
                + new_texts(seen, getattr(self, "_after", {}), getattr(self, "_flashes", {})))

    def _image_embedder(self):
        """以图搜图的模型：已经有就用；模型文件刚下好（设置里下的）就现在造一个；没下就 None。"""
        if self.image_embedder is None and self.make_image_embedder is not None \
                and self.models is not None and not self.models.missing(("dino",)):
            self.image_embedder = self.make_image_embedder()
        return self.image_embedder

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
        """按住以后朝目标拖出头一小段（PROBE 点，就是正式拖动的开头；推不动就顺势反过来推一下，不往别的方向试），
        边推边看画面流：一见变化就收住（手不停下来干等），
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
        seen = lambda: bool(boxes())  # noqa: E731
        got = human_drag(driver, self._sleep, sx, sy, *hand, until=seen)
        hand = (got[0] - sx, got[1] - sy) if got else hand
        nxt = getattr(driver, "next_change", None)
        if nxt is not None:
            nxt(PROBE_WAIT)
        changed = boxes()
        if changed is None:
            return None
        if not changed:
            # 朝目标推不动：可能是按住了、只是这个方向走不了（顶到头、只能沿别的方向走）。先别松手（松手可能就算一次），
            # 反过来推一下：也不动才是没按住能拖的东西
            back = human_drag(driver, self._sleep, sx + hand[0], sy + hand[1], -2 * hand[0], -2 * hand[1], until=seen)
            hand = (back[0] - sx, back[1] - sy) if back else (-hand[0], -hand[1])  # 从按下的地方算，手一共挪了这么多
            if nxt is not None:
                nxt(PROBE_WAIT)
            changed = boxes()
            if changed is None:
                return None
            if not changed:
                return False
            hand = self._recheck_toward(driver, img, sx, sy, hand, grip, nxt)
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
    def _page_png(driver, img, geo) -> bytes:
        """交给模型找东西的截图（PNG）：网页以外涂灰。"""
        import cv2
        return cv2.imencode(".png", page_only(img, geo, page_frame(driver)))[1].tobytes()

    def _recheck_toward(self, driver, img, sx: float, sy: float, hand, grip, nxt):
        """朝目标推了没见变化、反过来推才动：再朝目标推回去，看它能不能越过原处。越过了 = 哪边都能拖，头一下只是画面
        没来得及变（随便拖的图标被误当成只能往一边走的滑块）；回到原处就停住 = 真的只能往反方向走，手再挪回反方向。
        返回手从按下的地方一共挪了多少（以后量位移按它算）。"""
        if grip is None:
            return hand
        human_drag(driver, self._sleep, sx + hand[0], sy + hand[1], -2 * hand[0], -2 * hand[1])
        if nxt is not None:
            nxt(PROBE_WAIT)
        if not bounced(img, driver.capture(), grip):  # 原处变了：它朝目标那边走过去了
            return -hand[0], -hand[1]
        human_drag(driver, self._sleep, sx - hand[0], sy - hand[1], 2 * hand[0], 2 * hand[1])
        if nxt is not None:
            nxt(PROBE_WAIT)
        return hand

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


@tool("drag_look", window=True)
def _do_drag_look(rt, c: Turn) -> None:
    c.done.append(rt._drag_look(c.run, c.d, c.driver, c.screen))


def page_frame(driver):
    """正在显示的网页在屏幕上那块（点）；不是网页、驱动不会量就 None。"""
    get = getattr(driver, "page_frame", None)
    try:
        return get() if callable(get) else None
    except Exception:  # noqa: BLE001 —— 量不出来就整张给
        return None


def _grid_note(part) -> str:
    """一格一格的（选图题、相册）：几行几列由程序数，告诉模型。"""
    if part is None or not getattr(part, "size", 0):
        return ""
    cells = find_tiles(part)
    if not cells or len(cells) < 4 or not whole_grid(part, cells):  # 只套住一部分、一格里还有缝（一排排砖块）：不是宫格图
        return ""
    return f"这一块是 {grid_words(cells)} 的宫格图（格子号按行从左到右、从上到下数，1 开始）；"
