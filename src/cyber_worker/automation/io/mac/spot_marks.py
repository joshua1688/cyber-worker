"""靠截图认的窗口（读不到控件的程序、游戏、手机应用）：把检测和认字找到的东西说得更清楚。

只看画面的样子，不分是哪个应用：灰掉的按钮、选择界面里每一项是什么、勾没勾、贴在页面上的图片。手机、平板多两条：去掉状态栏、标题栏两头。
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Sequence

import numpy as np

from cyber_worker.automation.io.mac.ax import Spot
from cyber_worker.automation.live import SELECTED_MARK, Rect
from cyber_worker.automation.vision import highlight, marks, pickers

DIMMED = "（灰的，现在按不了：前面还有没选、没填的，干等不会亮）"
PICTURE_WORDS = 40  # 图片里的字最多写这么多
RING_WORDS = 24  # 勾选框上带的字最多这么多
DIM_CHARS = 8  # 按钮上的字没这么长
BACK_LEFT, BACK_TOP = 60, 0.12  # 返回箭头在画面左上角这一块里（点；高度的比例）
THUMB_SHARE = 0.12  # 图片最多占窗口这么大：更大的多半是游戏画面、整块面板，里面的字可能点得了


def inside_of(box: marks.Box, x: float, y: float) -> bool:
    return box[0] <= x <= box[0] + box[2] and box[1] <= y <= box[1] + box[3]


def _told(item: pickers.Item, grid: bool, length: str, about: Sequence[tuple[float, float, str]],
          timed: bool) -> str:
    """选择界面里的一项怎么说：第几个、是什么、勾没勾、上面写着什么。找不到勾选框的，点整格来选。
    timed：别的格子上写着时长。没看到时长不等于是图片（小字压在花的画面上会漏），只照实说。"""
    where = f"第 {item.row} 行第 {item.col} 个" if grid else f"第 {item.row} 行"
    kind = f"，视频 {length}" if length else "，没看到时长" if timed else ""
    words = " ".join(t for *_, t in sorted(about))[:RING_WORDS]  # 大字在前：一眼认得出是哪张
    said = f"，这一{'格' if grid else '行'}写着「{words}」" if words else ""
    if item.ticked is None:
        return f"图片（{where}{kind}，看不出勾没勾，要选就点这一格{said}）"
    return f"勾选圈（{where}{kind}，{'勾上了' if item.ticked else '没勾'}{said}）"


def mark_up(found: list[tuple[Spot, str]], shot: np.ndarray, bounds: Rect, boxed: Collection[int] = (),
            mobile: bool = False, read: Callable[[np.ndarray], Sequence] | None = None) -> list[tuple[Spot, str]]:
    """found：找到的东西（按屏幕顺序）；boxed：检测模型框出来的那些（id(spot)），是真能点的，不并进图片里；
    read：认字（整页认时漏掉的视频时长再认一遍）。"""
    x0, y0, w, h = bounds
    k = shot.shape[1] / w

    def local(r: Rect) -> marks.Box:
        return r[0] - x0, r[1] - y0, r[2], r[3]

    top = marks.status_line([(label, local(s.rect)) for s, label in found], h) if mobile else 0.0
    kept = [(s, label) for s, label in found if s.rect[1] - y0 + s.rect[3] / 2 > top]
    picker = pickers.find(shot, k)
    items = picker.items
    pics = [p for p in marks.pictures(shot, k) if p[2] * p[3] <= THUMB_SHARE * w * h
            and not (picker.grid and any(inside_of(p, i.box[0] + i.box[2] / 2, i.box[1] + i.box[3] / 2) for i in items))]
    words: list[list[str]] = [[] for _ in pics]
    texts = [(label.removesuffix("（选中）"), local(s.rect)) for s, label in kept if not label.startswith("图标")]
    lengths = [marks.length_on(texts, i.box) if picker.grid else "" for i in items]
    if read is not None and picker.grid and (missing := [n for n, length in enumerate(lengths) if not length]):
        for n, length in marks.lengths_again(shot, [items[m].box for m in missing], k, read).items():
            lengths[missing[n]] = length
    timed = any(lengths)
    told: list[list[tuple[float, float, str]]] = [[] for _ in items]
    out = []
    for s, label in kept:
        box = local(s.rect)
        cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
        if any(i.mark and abs(cx - i.mark[0]) <= i.mark[2] and abs(cy - i.mark[1]) <= i.mark[2] for i in items):
            continue  # 就是那个勾选框（或者认成字的对勾）：下面按行列说
        mine = next((n for n, i in enumerate(items) if inside_of(i.box, cx, cy)), None)
        if mine is not None and not label.startswith("图标"):  # 这一格、这一行的字写在它的勾选框上，点哪个才不会弄错
            if not (picker.grid and marks.LENGTH.fullmatch(label.strip())):  # 时长另外说
                told[mine].append((-round(box[3] / 4), cy, label.removesuffix("（选中）")))
            if picker.grid:  # 格子里的字是图上的，点了是打开大图；一行行的列表照样留着
                continue
        at = next((i for i, p in enumerate(pics) if inside_of(p, cx, cy)), None)
        if at is not None and id(s) not in boxed:  # 图片里的字点不了：并成那张图一项
            words[at].append(label.removesuffix("（选中）"))
            continue
        if not label.startswith("图标") and len(label) <= DIM_CHARS and marks.dimmed(shot, box, k):
            label += DIMMED
        out.append((s, label))
    for (px, py, pw, ph), inside in zip(pics, words, strict=True):
        if inside:
            label = f"图片（里面写着：{' '.join(inside)[:PICTURE_WORDS]}）"
            out.append((Spot((x0 + px, y0 + py, pw, ph), label), label))
    for item, about, length in zip(items, told, lengths, strict=True):
        label = _told(item, picker.grid, length, about, timed)
        x, y, r = item.mark or (0.0, 0.0, 0.0)
        rect = (x0 + x - r, y0 + y - r, 2 * r, 2 * r) if item.mark else (x0 + item.box[0], y0 + item.box[1], *item.box[2:])
        out.append((Spot(rect, label), label))
    # 手机、平板上的标题栏：左边是返回，右边的图标叠在照片上时检测模型看不见，照左边那一行去找
    at_left = next((i for i, (s, label) in enumerate(out)
                    if label.startswith("图标") and s.rect[0] - x0 < BACK_LEFT and s.rect[1] - y0 < h * BACK_TOP), None)
    if mobile and at_left is not None:
        spot, back = out[at_left][0], local(out[at_left][0].rect)
        out[at_left] = (spot, "图标（标题栏左边，多半是返回或关闭）")
        for x, y, gw, gh in marks.corner_glyphs(shot, k, back[1] + back[3] / 2):
            rect = (x0 + x, y0 + y, gw, gh)
            if not any(s.rect[0] <= rect[0] + gw / 2 <= s.rect[0] + s.rect[2]
                       and s.rect[1] <= rect[1] + gh / 2 <= s.rect[1] + s.rect[3] for s, _ in out):
                out.append((Spot(rect, "图标"), "图标（标题栏右边）"))
    out.sort(key=lambda it: (round(it[0].rect[1] / 20), it[0].rect[0]))
    return out


def mark_highlighted(items: list[tuple[Spot, str]], shot: np.ndarray, origin: tuple[float, float],
                     k: float) -> list[tuple[Spot, str]]:
    """一排格子（日期栏、标签页）里选中的那个，名字后面标「（选中）」。已经写了状态的、没有字的不标。"""
    plain = [i for i, (_, label) in enumerate(items) if not label.endswith("）") and not label.startswith("图标")]
    out = list(items)
    for n in highlight.highlighted([items[i][0].rect for i in plain], shot, origin, k):
        spot, label = items[plain[n]]
        out[plain[n]] = (spot, label + SELECTED_MARK)
    return out
