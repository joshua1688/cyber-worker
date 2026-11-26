"""照着看到的东西动手的工具（zoom / click_look / drag_look）的硬规矩。"""

from __future__ import annotations

from cyber_worker.engine.planner.checks import _RISKY, _SEND_WORD, ZOOM_MAX, ZOOMED, rule
from cyber_worker.engine.planner.situation import Rejected, Situation


@rule("drag_look")
def _drag_look(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("look") or "").strip() or not str(args.get("to_look") or "").strip():
        raise Rejected("drag_look 要写 look（拖哪个，如「滑块」）和 to_look（对准哪里，如「拼图缺口」）")
    return args


@rule("click_look")
def _click_look(tool: str, args: dict, s: Situation) -> dict:
    listed = args.get("looks") if isinstance(args.get("looks"), list) else []
    looks = [str(x).strip() for x in listed if str(x).strip()]
    look = str(args.get("look") or "").strip()
    if not look and not looks and not str(args.get("task") or "").strip():
        raise Rejected("click_look 要写 look：要点的是画面上什么样的东西（有汽车的图片、左边第二张照片）；"
                       "依次点几样写 looks；画面上是一道要点图的题就把题目原文抄进 task")
    if any(_RISKY.search(x) or _SEND_WORD.search(x) for x in (look, *looks)):
        raise Rejected("发送、付钱、删除这类按钮有编号就按编号点，不按看到的点")
    return args


@rule("zoom")
def _zoom(tool: str, args: dict, s: Situation) -> dict:
    target = str(args.get("target") or "")
    if not str(args.get("ask") or "").strip():
        raise Rejected("zoom 要写 ask：要看的是哪个东西、想看清什么（中间那张图上印的字、右上角的小图标是什么）")
    if target and target not in {r for r, _ in s.screen} | {t for _, t in s.screen}:
        raise Rejected(f"画面上没有「{target}」，target 写当前画面里的编号；没有编号就不写 target，程序会看着截图找")
    if sum(x.startswith(ZOOMED) for x in s.done) >= ZOOM_MAX:
        raise Rejected(f"这件事已经放大看了 {ZOOM_MAX} 次：用已经看到的接着做，还看不清就问用户")
    return args
