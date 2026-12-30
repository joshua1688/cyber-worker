"""screenshot：把画面上的一块（一张图、一个表情包、一条消息）截下来存进图片库，再用 show 发给用户。

按元素截（element screenshot）：给了编号就用它自己的边框（先滚进画面），没给就让看图的模型在截图上框出来；
等这一块不再变（图加载完、动画停）再截，用窗口自己的像素（原始分辨率，不缩放），存成无损 PNG。
截的时候的整张窗口也存一份，标出截的是哪块，图片查看器里「看是在哪截的」就是它。
写了 long、或者那一项比一屏还高：滚着截成长图（scroll_shot）。用户自己的桌面、窗口用 capture_desktop（desktop_shot）。
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.shot_cue import ShotCue
from cyber_worker.automation.agent.tools.look import label_of, with_verb
from cyber_worker.automation.agent.tools.scroll_shot import taller_than_view
from cyber_worker.automation.agent.tools.shot_delivery import deliver
from cyber_worker.automation.agent.tools.shot_fit import cut, fit_box
from cyber_worker.automation.agent.tools.whole import ready, tight_box
from cyber_worker.automation.media import captures, web_image
from cyber_worker.engine import planner

SETTLE_MAX = 2.0     # 最多等这么久让那一块停下来
SETTLE_GAP = 0.25    # 隔多久再看一眼
SETTLE_DIFF = 2.0    # 两次之间平均每个像素差不到这么多就算停了
MIN_SIDE = 8         # 截出来至少这么大（像素），再小就是没框对
CAPTURED = "截好了「"  # 做过的事里截图的记录开头


# 「序号 20（某某）到序号 30」「第 5 条到第 12 条」
_RANGE = re.compile(r"(?P<of>序号|编号|第)\s*(?P<a>\d+)[^到至~～]{0,30}(?:到|至|~|～)\s*(?:序号|编号|第)?\s*(?P<b>\d+)")


def row_range(look: str) -> tuple[str, str] | None:
    """要的是第几行到第几行：回头尾两行怎么找。靠看图框一段容易差一两行，按行找才准。"""
    got = _RANGE.search(look)
    if got is None or int(got["a"]) >= int(got["b"]):
        return None
    head = "第" if got["of"] == "第" else ""  # 「第 5 条」原样写在画面上；序号那一格只有数字
    return head + got["a"], head + got["b"]


WEB_SMALLER = 0.8   # 下到的原图比画面上显示的还小这么多：多半是占位图 / 缩略图，不要
SNAP_PAD = 6        # 看图框出来的边可能差几像素：每条边在里外这么多像素内找真的边
SNAP_FLAT = 12.0    # 边外面那一条是底色：沿边的颜色起伏（标准差）不到这么多（紧挨着边有抗锯齿，不能太严）
SNAP_DIFF = 18.0    # 边里外两条平均差这么多才算一条边
SNAP_INSET = 0.15   # 沿边取中间这一段（两头可能碰到别的东西）


def _edge(img: np.ndarray, pos: int, lo: int, hi: int, axis: int, inward: int) -> int | None:
    """一条边（axis 0 = 横边看行，1 = 竖边看列）在 pos 附近的真位置：外面一条是一色的底、里面一条和它明显不同。
    几条都像（旁边紧挨着一张底色平的图）：离框的边最近的那条。inward：往里是 +1 还是 -1。找不到回 None。"""
    n = img.shape[axis]
    found: list[tuple[int, float, int]] = []
    for at in range(pos - SNAP_PAD, pos + SNAP_PAD + 1):
        out, inn = at - (1 if inward > 0 else 0), at + (0 if inward > 0 else -1)  # 边在 out 和 inn 两条之间
        if out < 0 or inn < 0 or out >= n or inn >= n:
            continue
        a = (img[out, lo:hi] if axis == 0 else img[lo:hi, out]).astype(np.float32)
        b = (img[inn, lo:hi] if axis == 0 else img[lo:hi, inn]).astype(np.float32)
        if not a.size or float(a.std(axis=0).max()) > SNAP_FLAT:
            continue  # 外面不是一色的底（多半是旁边的另一张图）
        diff = float(np.abs(a - b).max(axis=1).mean())
        if diff > SNAP_DIFF:
            found.append((abs(at - pos), -diff, at))
    return min(found)[2] if found else None


def snap(img: np.ndarray, box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """把看图框出来的边贴齐到东西自己的边（edge snapping）：四条边各自在附近找「外面是一色的底、里面不一样」的那条线。
    哪条边找不到就照原样（图和底色像、旁边紧挨着别的东西）。"""
    H, W = img.shape[:2]
    img = img[:, :, :3]
    x0, y0, x1, y1 = round(box[0] * W), round(box[1] * H), round(box[2] * W), round(box[3] * H)
    if x1 - x0 < 3 * SNAP_PAD or y1 - y0 < 3 * SNAP_PAD:
        return box
    dx, dy = int((x1 - x0) * SNAP_INSET), int((y1 - y0) * SNAP_INSET)
    left = _edge(img, x0, y0 + dy, y1 - dy, 1, +1)
    right = _edge(img, x1, y0 + dy, y1 - dy, 1, -1)
    top = _edge(img, y0, x0 + dx, x1 - dx, 0, +1)
    bottom = _edge(img, y1, x0 + dx, x1 - dx, 0, -1)
    x0, x1 = left if left is not None else x0, right if right is not None else x1
    y0, y1 = top if top is not None else y0, bottom if bottom is not None else y1
    return x0 / W, y0 / H, x1 / W, y1 / H


GROW_MAX = 0.12  # 为了不切断字，每条边最多往外挪窗口的这么多


def keep_words(shape: tuple[int, ...], box: tuple[float, float, float, float], words: list) -> tuple[float, float, float, float]:
    """看图框的边切在一行字中间：往外挪到这行字外面。words 是整窗认出来的字（带 x、y、w、h，像素）。
    一行字至少一半的高度在框里才算框里的；挪得太远说明那行字本来就不属于这一块，不挪。"""
    H, W = shape[:2]
    x0, y0, x1, y1 = box[0] * W, box[1] * H, box[2] * W, box[3] * H
    left, top, right, bottom = x0, y0, x1, y1
    for b in words:
        if min(y1, b.y + b.h) - max(y0, b.y) < b.h / 2 or min(x1, b.x + b.w) - max(x0, b.x) < min(b.w / 2, b.h):
            continue
        if b.x < x0 and x0 - b.x <= GROW_MAX * W:
            left = min(left, b.x - SNAP_PAD)
        if b.x + b.w > x1 and b.x + b.w - x1 <= GROW_MAX * W:
            right = max(right, b.x + b.w + SNAP_PAD)
        top = min(top, b.y - 1) if b.y < y0 else top
        bottom = max(bottom, b.y + b.h + 1) if b.y + b.h > y1 else bottom
    return max(0.0, left / W), max(0.0, top / H), min(1.0, right / W), min(1.0, bottom / H)


def png(img: np.ndarray) -> bytes:
    import cv2
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise LiveError("截图存不了")
    return buf.tobytes()


def read_words(rt, img: np.ndarray) -> list:
    """整窗认出来的字；没接认字、认不了就当没有字。"""
    engine = getattr(rt, "ocr_engine", None)
    try:
        return engine.read(img) if engine is not None else []
    except (RuntimeError, ValueError):
        return []


def own_rect(driver, ref: str, geo) -> tuple[float, float, float, float] | None:
    """编号那一项在窗口里的位置（0–1 的 左、上、右、下），裁掉窗口外的部分；不在窗口里就 None。"""
    try:
        rect = driver.rect(ref)
    except (LiveError, AttributeError, KeyError):
        return None
    if rect is None or not geo.width or not geo.height:
        return None
    x, y, w, h = rect
    left, top = max(0.0, (x - geo.x) / geo.width), max(0.0, (y - geo.y) / geo.height)
    right, bottom = min(1.0, (x + w - geo.x) / geo.width), min(1.0, (y + h - geo.y) / geo.height)
    return (left, top, right, bottom) if right > left and bottom > top else None


class ScreenshotTools:
    """LiveRunner 的一部分（mixin）：截图存进图片库。"""
    # 用到的 LiveRunner 别的部分（只声明类型）
    capture_dir: Path | None
    read_placed: Callable[[np.ndarray], list[tuple]] | None
    locate: Callable[[bytes, str], tuple[float, float, float, float] | None] | None
    _sleep: Callable[[float], None]
    _begin: Callable[..., Any]
    _seen_label: Callable[[Any, str], str]
    _touch: Callable[[], None]
    clipboard_image: Callable[[bytes], None] | None
    _scroll_shot: Callable[..., tuple[str, int, int, str]]
    _op: Callable[..., None]

    def _steady_shot(self, driver, box) -> np.ndarray:
        """等框里那块不再变，回最后一张整窗截图。"""
        img = driver.capture()
        deadline = time.monotonic() + SETTLE_MAX
        while time.monotonic() < deadline:
            self._sleep(SETTLE_GAP)
            now = driver.capture()
            if now.shape != img.shape:
                img = now
                continue
            a, b = cut(img, box), cut(now, box)
            img = now
            if a.size and float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()) < SETTLE_DIFF:
                break
        return img

    def _web_original(self, driver, target: str, box, geo, part: np.ndarray):
        """截的是网页上的一张图：按图片地址下原图（数据, 后缀, 宽高, 地址）。拿不到、比画面上的还小
        （占位图、缩略图）回 None，照旧用截图。"""
        find = getattr(driver, "image_url", None)
        if find is None:
            return None
        rect = (geo.x + box[0] * geo.width, geo.y + box[1] * geo.height,
                (box[2] - box[0]) * geo.width, (box[3] - box[1]) * geo.height)
        try:
            url = find(target, None) if target else find("", rect)
        except Exception:  # noqa: BLE001 - 读不到地址就截图
            return None
        if not url:
            return None
        page = getattr(driver, "page_url", lambda: "")()
        got = web_image.fetch(url, page)
        if got is None:
            return None
        data, ext, size = got
        shown = part.shape[1] / max(geo.scale, 1.0), part.shape[0] / max(geo.scale, 1.0)  # 画面上多大（点）
        if size[0] < shown[0] * WEB_SMALLER or size[1] < shown[1] * WEB_SMALLER:
            return None
        return data, ext, size, url

    def _screenshot(self, run, d, driver) -> str:
        a = d.args
        target, look = str(a.get("target") or ""), str(a.get("look") or "")
        long = bool(a.get("long")) or (bool(target) and driver is not None and taller_than_view(driver, target))
        label = self._seen_label(driver, target) if target else label_of(look or str(a.get("start") or "") or "长图")
        name = planner.step_name(a)
        step = self._begin(run, with_verb("截图", name) if name else f"截图「{label}」", d.think)
        cue = ShotCue(run, self._op, driver)
        try:
            if driver is None:
                raise LiveError("现在没有打开的程序，没有能截的画面")
            rows = row_range(look) if look and not target and not long else None
            if rows is not None and self.read_placed is not None:
                try:
                    rel, w, h, note = self._scroll_shot(driver, {**a, "start": rows[0], "end": rows[1]}, label, cue)
                    if "没看到" not in note:
                        return self._shot_said(rel, w, h, a, label, note)
                except LiveError:  # 画面上没写序号：照样子框
                    cue.cancel()
            if long:
                rel, w, h, note = self._scroll_shot(driver, a, label, cue)
                return self._shot_said(rel, w, h, a, label, note)
            reveal = getattr(driver, "reveal", None)
            if target and reveal is not None:
                reveal(target)  # 在画面外：先滚进来
            geo = driver.geometry()
            box = own_rect(driver, target, geo) if target else None
            if box is None:
                if not look:
                    raise LiveError(f"编号 {target} 不在窗口里：写 look 说要截的是什么样的东西")
                if self.locate is None:
                    raise LiveError("这里不能按样子找东西")
                box = self.locate(png(driver.capture()), look)
                self._touch()
                if box is None:
                    raise LiveError(f"画面上没找到「{label}」")
            img = self._steady_shot(driver, box)
            if not (target and own_rect(driver, target, geo)):  # 看图框的：贴齐边；控件自己的边框本来就准
                H, W = img.shape[:2]
                tight = tight_box(self, img, (box[0] * W, box[1] * H, box[2] * W, box[3] * H)) \
                    if ready(self, run) else None  # 按轮廓贴边（底色不平时边找不准）；和框差太多就照旧找边
                box = (tight[0] / W, tight[1] / H, tight[2] / W, tight[3] / H) if tight else snap(img, box)
                box = keep_words(img.shape, box, read_words(self, img))
            exact = box
            box = fit_box(img, box, img.shape[1] / geo.width)  # 先定宽高：贴着内容，四边留一点
            cue.frame(box)  # 边都对准了才框：框住的就是截下来的，不会半路变大变小
            part = cut(img, box)
            web = self._web_original(driver, target, exact, geo, cut(img, exact))
            if web is not None:  # 网页上的图：存原图，不存截图
                data, ext, (w, h), url = web
                rel = captures.save(Path(self.capture_dir or "user_data/captures"), data, ext, "web",
                                    where=url, origin=png(img), box=[box[0], box[1], box[2] - box[0], box[3] - box[1]])
                cue.shutter(box)
                return self._shot_said(rel, w, h, a, label, how="拿到了网页上的原图，")
            if min(part.shape[:2]) < MIN_SIDE:
                raise LiveError("框出来的太小，没截对")
            where = " · ".join(x for x in (getattr(driver, "app_name", lambda: "")(), label) if x)
            rel = captures.save(Path(self.capture_dir or "user_data/captures"), png(part), ".png", "capture",
                                where=where, origin=png(img), box=[box[0], box[1], box[2] - box[0], box[3] - box[1]])
            cue.shutter(box)
        except (LiveError, OSError, ValueError) as e:
            cue.cancel()
            step.failed, step.think = True, str(e)
            return f"{CAPTURED}{label}」失败：{e}"
        h, w = part.shape[:2]
        one_line = ONE_LINE if h < LINE_HIGH * max(geo.scale, 1.0) else ""
        return self._shot_said(rel, w, h, a, label, outside_page(driver, box, geo) or one_line)

    def _shot_said(self, rel: str, w: int, h: int, args: dict, label: str, note: str = "", how: str = "") -> str:
        """截好以后告诉模型的话；用户要复制、另存的顺手做掉。"""
        sent = deliver(Path(self.capture_dir or "user_data/captures"), rel, args, label, self.clipboard_image)
        return (f"{CAPTURED}{label}」：{how}截图编号 {rel}（{w}×{h}）{sent}。要给用户看就用 show 的图 "
                f"{{\"capture\": \"{rel}\"}}，不要再截一遍{note}")


LINE_HIGH = 30  # 截出来不到这么高（点）：只有一行字
ONE_LINE = ("。截到的只有一行字：用户要的是一条评论、帖子、消息，"
            "就用 look 说清是整条（带谁写的、打分、时间）重截；只要这行字就不用管")
OUTSIDE_PAGE = ("。注意：截到的是浏览器自己的标签栏、地址栏这一带，不在网页内容里。用户要的是网页上的东西，就在网页内容里找了重截"
                "（网页里没有这样东西就照实告诉用户），不要拿这张交差")


def outside_page(driver, box, geo) -> str:
    """截的地方在网页内容外面（标签栏、地址栏）：提醒模型，网页上同名的字常和标签页的名字一样。"""
    from cyber_worker.automation.agent.tools.look import page_frame
    page = page_frame(driver)
    if page is None or not geo.width or not geo.height:
        return ""
    x, y, w, h = page
    cx = geo.x + (box[0] + box[2]) / 2 * geo.width
    cy = geo.y + (box[1] + box[3]) / 2 * geo.height
    return "" if x <= cx <= x + w and y <= cy <= y + h else OUTSIDE_PAGE


@tool("screenshot", window=True)
def _do_screenshot(rt, c: Turn) -> None:
    said = rt._screenshot(c.run, c.d, c.driver)
    c.done.append(said)
    if "」失败：" not in said:
        c.acted = True  # 截到了这次的画面：交差时不再当成「还没操作过、画面是上次留下的」
