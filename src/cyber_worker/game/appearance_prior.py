"""按业界惯例从外观先猜：量出大小、颜色、形状、排列，给「奖励 / 危险 / 墙」一个初步概率。亲身经历和模型都能推翻它。"""
import colorsys
import math

import cv2
import numpy as np


def measure(img, cell, cells, color, bg):
    """一种东西的外观特征：用画面里的一个实例量。"""
    x, y = cells[0]
    crop = img[y * cell:(y + 1) * cell, x * cell:(x + 1) * cell]
    mask = np.all(crop == color, axis=2).astype(np.uint8)
    fill = float(mask.sum()) / (cell * cell)
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    solid = round_ = 1.0
    if cnts:
        c = max(cnts, key=cv2.contourArea)
        a = cv2.contourArea(c)
        hull = cv2.contourArea(cv2.convexHull(c)) or 1
        per = cv2.arcLength(c, True) or 1
        solid = a / hull
        round_ = 4 * math.pi * a / (per * per)
    h, s, v = colorsys.rgb_to_hsv(*[c / 255 for c in color])
    contrast = sum(abs(a - b) for a, b in zip(color, bg)) / 765
    n = len(cells)
    st = set(cells)
    touch = sum(1 for (a, b) in cells if any((a + dx, b + dy) in st for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))))
    return {"fill": fill, "solid": solid, "round": round_, "hue": h * 360, "sat": s, "val": v,
            "contrast": contrast, "n": n, "joined": touch / n}


def words(f):
    """用设计上的话描述外观（给模型看）。"""
    out = ["个头小" if f["fill"] < 0.35 else "占满一格" if f["fill"] > 0.8 else "中等大小"]
    if f["sat"] < 0.25:
        out.append("灰暗" if f["val"] < 0.65 else "灰白")
    else:
        hue = f["hue"]
        name = "红" if hue < 15 or hue >= 340 else "橙" if hue < 40 else "金黄" if hue < 70 else "绿" if hue < 160 else \
            "青" if hue < 200 else "蓝" if hue < 250 else "紫" if hue < 300 else "粉紫"
        out.append(("明亮" if f["val"] > 0.8 else "偏暗") + name + "色")
    if f["round"] > 0.84:
        out.append("圆形")
    elif f["solid"] < 0.75:
        out.append("有尖角 / 十字形")
    elif f["fill"] > 0.8 or f["round"] > 0.75:
        out.append("方块")
    else:
        out.append("菱形 / 三角")
    if f["n"] >= 3:
        out.append("连成一片" if f["joined"] > 0.6 else "零散分布")
    return "、".join(out)


def guess(f, moving=False, toward=False, flash=False, later=False):
    """按惯例打分，返回 {"good","bad","none"} 概率 + 一句猜测。"""
    r = h = w = 0.0
    if f["fill"] < 0.45:
        r += 1.0
    if f["fill"] > 0.8:
        w += 1.5
    if f["round"] > 0.84:
        r += 1.0
    if f["solid"] < 0.8 or (f["round"] < 0.6 and f["fill"] < 0.85):
        h += 1.0
    hue, sat, val = f["hue"], f["sat"], f["val"]
    if 35 <= hue <= 70 and sat > 0.5 and val > 0.7:
        r += 1.5                                   # 金黄
    if (hue < 30 or hue > 270) and sat > 0.5:
        h += 1.5                                   # 红橙紫
    if sat < 0.25:
        w += 1.5
    if val < 0.15:
        h += 0.7                                   # 很暗的坑
    if f["n"] >= 4 and f["joined"] > 0.6:
        w += 2.0
    if f["n"] <= 6 and f["joined"] < 0.4:
        r += 0.8
    if moving:
        h += 2.0
        w -= 3.0
    if toward:
        h += 1.0
    if flash or later:
        h += 2.0
    e = np.exp(np.array([r, h, w]) - max(r, h, w))
    pr, ph, pw = e / e.sum()
    prior = {"good": 0.15 + 0.7 * pr, "bad": 0.15 + 0.7 * (ph + pw), "none": 0.0}
    prior["none"] = max(0.05, 1 - prior["good"] - prior["bad"])
    t = sum(prior.values())
    prior = {k: v / t for k, v in prior.items()}
    say = ["像奖励", "像危险", "像墙 / 障碍"][int(np.argmax([pr, ph, pw]))]
    return prior, say
