"""按看到的点之前核对一次：看图模型找东西时，画面上没有也会挑一个像的。把选中的那处裁出来问「这是什么、是不是要找的」，
明显是别的就换下一个候选；都不是就当画面上没有，不点。
聊天软件里没名字的图标点错了会惊动别人（语音、视频通话、共享屏幕），所以更严：核对得上才按，拿不准也不按。"""
from __future__ import annotations

import numpy as np

from cyber_worker.automation.agent.common import sharp
from cyber_worker.engine.planner import SPOT_NAME

TRIES = 3         # 最多核对几个候选
AROUND = 1.6      # 裁的时候往外带多少（按框的长边算）：图标旁边的数字、字也是线索
MIN_SIDE = 320    # 裁出来的短边至少放大到这么多像素
COLOR = (60, 60, 240)


def crop(big: np.ndarray, box: tuple) -> bytes:
    """框（0–1）连着周围一圈，框画出来。"""
    import cv2
    H, W = big.shape[:2]
    x0, y0, x1, y1 = box[0] * W, box[1] * H, box[2] * W, box[3] * H
    pad = AROUND * max(x1 - x0, y1 - y0)
    left, top = max(0, int(x0 - pad)), max(0, int(y0 - pad))
    part = big[top:int(y1 + pad) + 1, left:int(x1 + pad) + 1, :3]
    grow = max(1.0, MIN_SIDE / max(1, min(part.shape[:2])))
    part = cv2.resize(part, None, fx=grow, fy=grow, interpolation=cv2.INTER_CUBIC)
    gap = 4  # 框画在外面一点，不压住东西本身
    p0 = (round((x0 - left) * grow) - gap, round((y0 - top) * grow) - gap)
    p1 = (round((x1 - left) * grow) + gap, round((y1 - top) * grow) + gap)
    cv2.rectangle(part, p0, p1, COLOR, 3)
    return cv2.imencode(".png", part)[1].tobytes()


def confirmed(check, big: np.ndarray, boxes: list, what: str, strict: bool = False) -> tuple[list, list[str]]:
    """候选里核对过的：(从对得上的那个开始, 不是的那几个各是什么)。check(图, 要找的) -> (是不是, 看到的是什么)；
    看不出来、问不到的照原样留着，不因为核对不了就不干活；strict：核对得上的才留。"""
    wrong: list[str] = []
    for i, box in enumerate(boxes[:TRIES]):
        try:
            same, seen = check(crop(big, box), what)
        except (OSError, ValueError, TypeError):
            same, seen = None, ""
        if same or (same is None and not strict):
            return boxes[i:], wrong
        wrong.append(seen)
    return [], wrong


HELD = ("没有点「{label}」：{why}。在聊天软件里点错图标会惊动别人（语音、视频通话、共享屏幕），名字没认清的不点。"
        "要点的图标用 click_look 写清它长什么样、是干什么的（「输入框上面那排里的时钟图标（聊天记录）」）；"
        "不知道是哪个就先 hover 停一下看它的提示，或者右键、打开「更多」菜单找有字的入口")


def unnamed(text: str) -> bool:
    """截图上找到的、没有字的图标：只有位置，不知道是什么。"""
    return text == SPOT_NAME or text.startswith(f"{SPOT_NAME}（")


def held_icon(check, driver, ref: str, label: str, meant: str) -> str:
    """点没名字的图标之前核对它是不是想点的：对得上回空串；不是、拿不准、核对不了都不点，返回写给模型的话。"""
    seen: str = ""
    rect = driver.rect(ref)
    if check is not None and rect is not None:
        geo = driver.geometry()
        box = ((rect[0] - geo.x) / geo.width, (rect[1] - geo.y) / geo.height,
               (rect[0] + rect[2] - geo.x) / geo.width, (rect[1] + rect[3] - geo.y) / geo.height)
        try:
            same, seen = check(crop(fine if (fine := sharp(driver)) is not None else driver.capture(), box), meant)
        except (OSError, ValueError, TypeError):
            same = None
        if same:
            return ""
    return HELD.format(label=label, why=f"看着是「{seen}」，不像要点的「{meant[:30]}」" if seen else "看不出它是什么")
