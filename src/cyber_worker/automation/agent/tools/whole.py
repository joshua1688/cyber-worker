"""认整体（通用）：先定是哪一个，再抠它完整的轮廓。
① 大模型在图上框出所有像的（locate_all）；② 好几个时标号让大模型挑最可能是要的那个（rank_marks，
和 candidates 同一套）；③ 把选中的框（往外放宽一点）交给分割模型（engine/ports/segment），抠出它的轮廓。
选哪个靠懂题目的大模型；分割模型自己的把握只表示「像不像」，不拿来挑。
用在：格子题算格子（whole_of）、点和拖找按得住的点（hold_point）、截图裁边（tight_box）、数东西（count_look）。
用不了（没下模型、没找到）回 None，调用方照旧做法。
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.tools.candidates import marked, places
from cyber_worker.automation.vision.segment import bounds, inner_point
from cyber_worker.engine.ports.segment import SegmentUnavailable

GROW = 0.1  # 框往外放宽这么多（框宽高的比例）：大模型的框常切掉一点边；再宽会把背景也抠进来（实测 0.2 就变差）
MAIN = "：整张图的主体，画面上最大、最显眼的那个"  # 一张图上问「含有 X」：背景里远处的小同类不算
# 规划写的常是「包含狗的方格」这类：照字面会去框格子（实测 40 题只对 7 题），要说清楚框的是东西本身（36 题）
THING = "「{what}」里说的那样东西本身（框住它整个，不是框格子、按钮）"
SAME_BOX = 0.6   # 截图：轮廓的外框和看图框的重合（IoU）到这么多，才信轮廓（低了多半只抠到里面一部分）
WITHOUT = "照旧按看图的框来，只露一点的部分可能算不准"


def ready(rt, run) -> bool:
    """认整体能用：接上了分割模型，模型文件在本机；缺了先问你下不下（问一次，不下就照旧做法）。"""
    segmenter = getattr(rt, "segmenter", None)
    if segmenter is None:
        return False
    models, need = getattr(rt, "models", None), getattr(rt, "_need_models", None)
    if models is None or need is None or run is None:
        return bool(getattr(segmenter, "available", lambda: True)())
    return not models.missing(("sam3",)) or bool(need(run, ("sam3",), "认整体", WITHOUT))


def _rgb(img: np.ndarray) -> np.ndarray:
    import cv2
    return cv2.cvtColor(img[:, :, :3], cv2.COLOR_BGR2RGB)


def segment_box(rt, img: np.ndarray, box) -> np.ndarray | None:
    """img：BGR 截图；box：（左, 上, 右, 下）像素。框往外放宽一点抠，回和 img 一样大的 bool 轮廓。"""
    segmenter = getattr(rt, "segmenter", None)
    if segmenter is None:
        return None
    H, W = img.shape[:2]
    x0, y0, x1, y1 = box
    dx, dy = (x1 - x0) * GROW / 2, (y1 - y0) * GROW / 2
    grown = (max(0.0, x0 - dx), max(0.0, y0 - dy), min(float(W), x1 + dx), min(float(H), y1 + dy))
    try:
        got = segmenter.segment(_rgb(img), grown)
    except SegmentUnavailable:
        return None
    return got.mask if got is not None and got.mask.any() else None


def whole_of(rt, img: np.ndarray, what: str, want: str) -> np.ndarray | None:
    """img：BGR 截图（一块）；what：要找的东西；want：要的是哪一个（挑候选时给大模型看）。
    回和 img 一样大的 bool 轮廓。"""
    import cv2
    if getattr(rt, "segmenter", None) is None or getattr(rt, "locate_all", None) is None:
        return None
    ok, png = cv2.imencode(".png", img)
    thing = THING.format(what=what)
    boxes = rt.locate_all(png.tobytes(), thing) if ok else []
    if not boxes:
        return None
    H, W = img.shape[:2]
    px = [(b[0] * W, b[1] * H, b[2] * W, b[3] * H) for b in boxes]
    rank = getattr(rt, "rank_marks", None)
    if len(px) > 1 and rank is not None:
        scores = rank(marked(img, px), thing, want + places(img, px), len(px)) or {}
        px = [px[i] for i in sorted(range(len(px)), key=lambda i: -scores.get(i + 1, -1.0))]
    return segment_box(rt, img, px[0])


def hold_point(rt, img: np.ndarray, box) -> tuple[float, float] | None:
    """按得住它的点（像素）：轮廓里离边最远的那一点。框的中心常落在空处（圆环、弯的、斜的东西）。
    抠不出来、点跑出了框：None，调用方用框的中心。"""
    mask = segment_box(rt, img, box)
    at = inner_point(mask) if mask is not None else None
    if at is None or not (box[0] <= at[0] <= box[2] and box[1] <= at[1] <= box[3]):
        return None
    return at


def tight_box(rt, img: np.ndarray, box) -> tuple[float, float, float, float] | None:
    """截图贴边：按轮廓的外框（像素）。和看图的框差太多（只抠到里面一部分、抠进了旁边）就 None。"""
    mask = segment_box(rt, img, box)
    got = bounds(mask) if mask is not None else None
    if got is None:
        return None
    ix = max(0.0, min(got[2], box[2]) - max(got[0], box[0])) * max(0.0, min(got[3], box[3]) - max(got[1], box[1]))
    union = (got[2] - got[0]) * (got[3] - got[1]) + (box[2] - box[0]) * (box[3] - box[1]) - ix
    return got if union > 0 and ix / union >= SAME_BOX else None


def count(rt, img: np.ndarray, phrase: str) -> list[tuple[float, float, float, float]] | None:
    """图里每一个 phrase（英文名词短语）的外框（像素），按从上到下、从左到右；数不了是 None。"""
    segmenter = getattr(rt, "segmenter", None)
    if segmenter is None:
        return None
    try:
        found = segmenter.find_all(_rgb(img), phrase)
    except SegmentUnavailable:
        return None
    boxes = [b for b in (bounds(f.mask) for f in found) if b is not None]
    if not boxes:
        return []
    row = max(1.0, float(np.median([b[3] - b[1] for b in boxes])))  # 中心高低差不到一个身位的算同一行
    return sorted(boxes, key=lambda b: (int((b[1] + b[3]) / 2 // row), b[0]))


class WholeTools:
    """LiveRunner 的一部分（mixin）。数东西（count_look）：分割模型按词找出每一个，程序数，不靠看图的大模型数。"""
    # 用到的 LiveRunner 别的部分（只声明类型）
    locate: Callable[[bytes, str], tuple[float, float, float, float] | None] | None
    _begin: Callable[..., Any]
    _touch: Callable[[], None]

    def _count_look(self, run, d, driver) -> str:
        import cv2

        from cyber_worker.automation.agent.base import LiveError
        from cyber_worker.automation.agent.tools.look import label_of, with_verb
        from cyber_worker.engine import planner
        a = d.args
        raw = a.get("en")
        phrases = [str(p) for p in (raw if isinstance(raw, list) else [raw]) if p] or [""]
        look, phrase, within = str(a.get("look") or ""), phrases[0], str(a.get("within") or "")
        name = planner.step_name(a)
        step = self._begin(run, with_verb("数", name) if name else f"数「{label_of(look)}」", d.think)
        try:
            if driver is None:
                raise LiveError("现在没有打开的程序，没有能数的画面")
            img = driver.capture()
            part, where = img, ""
            if within and self.locate is not None:
                ok, png = cv2.imencode(".png", img)
                box = self.locate(png.tobytes(), within) if ok else None
                self._touch()
                if box is None:
                    raise LiveError(f"画面上没找到「{label_of(within)}」")
                H, W = img.shape[:2]
                part = img[round(box[1] * H):round(box[3] * H), round(box[0] * W):round(box[2] * W)]
                where = f"「{label_of(within)}」里"
            boxes = None
            if ready(self, run):
                for phrase in phrases:  # 按顺序试，用第一个数出东西的说法
                    boxes = count(self, part, phrase)
                    self._touch()
                    if boxes is None or boxes:
                        break
        except (LiveError, OSError) as e:
            step.failed, step.think = True, str(e)
            return f"数「{look}」失败：{e}"
        if boxes is None:
            step.failed, step.think = True, "这里数不了"
            return (f"数「{look}」：这里数不了（认整体的模型没有）。要数就用 zoom 放大，"
                    "让它一个一个标出来再数")
        step.name = f"{where}数出 {len(boxes)} 个「{label_of(look)}」"
        self._touch()
        tried = "、".join(phrases)
        if not boxes:
            return (f"数「{look}」（试了 {tried}）：{where}一个都没认出来。{NOTHING}")
        return (f"数「{look}」（用 {phrase} 数的）：{where}一共 {len(boxes)} 个，程序一个一个认出来数的，以这个数为准"
                + places(part, boxes).replace("各号码", "各个（从上到下、从左到右）") + odd_sized(boxes))


NOTHING = ("游戏、图标这类画出来的东西，常认不出真实的名字：换成按样子说的英文（颜色 + 形状，如 colored block、round icon）"
           "再数；还是数不出来就照实告诉用户没数出来。不要用 zoom 放大看着数，那样常数错")
ODD = 1.4  # 宽或高和大多数差这么多倍：多半不是同一种东西（砖块里混进了挡板）


def odd_sized(boxes: list) -> str:
    """数出来的里面大小明显不一样的：点出是几号，让模型自己判断算不算。少数几个才说，一半都不一样就不是「混进来的」。"""
    if len(boxes) < 4:
        return ""
    w = float(np.median([b[2] - b[0] for b in boxes]))
    h = float(np.median([b[3] - b[1] for b in boxes]))

    def off(a: float, mid: float) -> bool:
        return mid > 0 and (a > mid * ODD or a < mid / ODD)
    odd = [i for i, b in enumerate(boxes, 1) if off(b[2] - b[0], w) or off(b[3] - b[1], h)]
    if not odd or len(odd) * 4 > len(boxes):
        return ""
    names = "、".join(f"{i} 号" for i in odd)
    return (f"。其中 {names}的大小和别的明显不一样，可能不是同一种东西（位置见上面）："
            f"看一下要不要算进去，不算就是 {len(boxes) - len(odd)} 个")


@tool("count_look", window=True)
def _do_count_look(rt, c: Turn) -> None:
    said = rt._count_look(c.run, c.d, c.driver)
    c.done.append(said)
    if "一共" in said:
        c.acted = True  # 程序真数过这次的画面：交差时不再当成「还没操作过、画面是上次留下的」
