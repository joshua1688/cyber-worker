"""「AI 操作」怎么执行：看一眼 → 问模型下一个动作 → 程序核对 → 动手，看到该出现的字就接着往下。

动作由 engine/screen_step 决定，这里只管看和做；鼠标键盘都经过调用方给的 act。
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

from cyber_worker.automation import control
from cyber_worker.automation.schema import Condition
from cyber_worker.automation.vision.detect import frame_changed
from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.engine import screen_step
from cyber_worker.engine.ports.llm import LLMCancelled, LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.engine.screen_step import Move

log = logging.getLogger(__name__)

STUCK = 3  # 连着这么多个动作画面都没变：再做也是白做
CONFUSED = 3  # 模型连着这么多次没给出能做的动作
NEAR = 6.0  # 点：落点离一行字这么近，算点在它上面

Ask = Callable[[bytes, list[str], list[Move]], Move | None]


@dataclass(frozen=True)
class Outcome:
    ok: bool
    said: str  # 做成了怎么知道的；没做成是为什么、该怎么办
    shot: np.ndarray | None = None


def picture(shot: np.ndarray, scale: float) -> bytes:
    """给模型看的窗口截图：缩到一点一个像素，够看清字，也不白占上下文。"""
    if scale > 1:
        shot = cv2.resize(shot, None, fx=1 / scale, fy=1 / scale, interpolation=cv2.INTER_AREA)
    return cv2.imencode(".png", shot[:, :, :3])[1].tobytes()


def labels_at(boxes: list[TextBox], x: float, y: float, scale: float) -> list[str]:
    """落点（窗口里的点坐标）上写着的字。"""
    px, py, near = x * scale, y * scale, NEAR * scale
    return [b.text for b in boxes if b.x - near <= px <= b.x + b.w + near and b.y - near <= py <= b.y + b.h + near]


def perform(goal: str, done_text: str, max_steps: int, *, app: str, size: tuple[float, float], scale: float,
            look: Callable[[], np.ndarray], read: Callable[[np.ndarray], list[TextBox]], ask: Ask,
            act: Callable[[Move], None], note: Callable[[str, np.ndarray], None]) -> Outcome:
    """look：等画面停稳截一张；act：真的动手；note：每做一个动作记一笔。size：窗口多大（点）。"""
    done = Condition(text=done_text)
    past: list[str] = []
    dead: list[Move] = []  # 这一页上做了没反应的
    made_now: Move | None = None
    last = ""
    before: np.ndarray | None = None
    stuck = confused = made = 0
    while True:
        shot = look()
        boxes = read(shot)
        if done_text and control.holds(done, boxes, scale):
            return Outcome(True, f"看到「{done_text}」了" if made else f"画面上已经有「{done_text}」，不用做", shot)
        if held := control.blocked(boxes, scale):
            return Outcome(False, f"画面上出现「{held}」，先停下：你处理好以后再运行", shot)
        if before is not None:
            stuck = 0 if frame_changed(before, shot) else stuck + 1
            if stuck and made_now is not None:
                past[-1] += "（画面没有变化）"
                dead.append(made_now)
            else:  # 只是滚动了一下：到过头的方向那边都看过了，不用再去；点了、打了字换了画面才重新算
                scrolled = made_now is not None and made_now.do == "scroll"
                dead[:] = [m for m in dead if scrolled and m.do == "scroll"]
            before = None
            if stuck >= STUCK:
                return Outcome(False, f"连着做了 {STUCK} 下画面都没变，停下了：把要做的写具体一点，或者改成自己录这几步", shot)
        if made >= max_steps:
            waiting = f"还没看到「{done_text}」" if done_text else "还没做完"
            return Outcome(False, f"做了 {made} 步{waiting}，停下了：把要做的写具体一点，或者把「最多」几步调大", shot)
        try:
            move = ask(picture(shot, scale), past, dead)
        except LLMUnavailable as e:
            log.warning("AI 操作问模型：%s", e)
            return Outcome(False, "模型连不上：到「设置」里看看模型开着没有，再运行一次", shot)
        except LLMCancelled:
            raise
        except (LLMError, LLMTooLong) as e:
            log.warning("AI 操作问模型：%s", e)
            return Outcome(False, "模型没答上来：再运行一次，还不行就到「设置」里换个模型", shot)
        bad = "回答读不懂" if move is None else screen_step.wrong(move, goal, last) or screen_step.repeats(move, dead)
        if move is not None and move.do == "done" and done_text:
            bad = f"画面上还没有「{done_text}」"
        if move is None or bad:
            confused += 1
            past.append(f"（{move.said() if move else ''}没做：{bad}）")
            if confused >= CONFUSED:
                return Outcome(False, "模型想不出下一步该怎么做，停下了：把要做的写具体一点，或者改成自己录这几步", shot)
            continue
        confused = 0
        if move.do == "done":
            return Outcome(True, "AI 看过画面，说做完了", shot)
        if move.do == "cannot":
            return Outcome(False, f"AI 做不下去：{move.why or '没说原因'}", shot)
        at = (move.at[0] * size[0], move.at[1] * size[1]) if move.at else (0.0, 0.0)
        never = screen_step.off_limits(move, labels_at(boxes, *at, scale), [b.text for b in boxes], app)
        if never:
            return Outcome(False, f"下一步是{move.said()}，{never}这类事不让 AI 做，停下了：这一步你自己录", shot)
        act(move)
        made += 1
        last, made_now = move.do, move
        past.append(move.said())
        note(move.said(), shot)
        if move.do != "wait":
            before = shot
