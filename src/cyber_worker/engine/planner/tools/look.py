"""照着看到的东西动手的工具（zoom / click_look / drag_look / sweep_look）的硬规矩。"""

from __future__ import annotations

from cyber_worker.engine.planner.checks import RISKY, SEND_WORD, ZOOM_MAX, ZOOMED, rule
from cyber_worker.engine.planner.situation import Rejected, Situation

CLICKS_MAX = 3  # click_look 每处最多连点几下（三击选一段）


@rule("drag_look")
def _drag_look(tool: str, args: dict, s: Situation) -> dict:
    cells = [args.get(k) for k in ("from_cell", "to_cell")]
    if any(c is not None for c in cells):  # 按格子号拖：两个都要是不同的正整数
        nums = [c if isinstance(c, int) and not isinstance(c, bool) else
                (int(c) if isinstance(c, str) and c.strip().isdigit() else None) for c in cells]
        if None in nums or min(nums) < 1 or nums[0] == nums[1]:
            raise Rejected("drag_look 按格子拖要写两个不同的格子号 from_cell、to_cell（按行从左到右、从上到下数，1 开始）")
        if not str(args.get("look") or "").strip():
            raise Rejected("drag_look 按格子拖也要写 look：格子所在的那一块（如「拼图」）")
        return {**args, "from_cell": nums[0], "to_cell": nums[1]}
    if not str(args.get("look") or "").strip() or not str(args.get("to_look") or "").strip():
        raise Rejected("drag_look 要写 look（拖哪个，如「滑块」）和 to_look（对准哪里，如「拼图缺口」）；"
                       "一格一格的画面（换位拼图、消消乐）写 from_cell、to_cell 格子号")
    return args


@rule("sweep_look")
def _sweep_look(tool: str, args: dict, s: Situation) -> dict:
    if not all(str(args.get(k) or "").strip() for k in ("look", "to_look", "watch", "want")):
        raise Rejected("sweep_look 要写 look（按住滑哪个，如「滑块」）、to_look（滑轨另一头）、"
                       "watch（跟着变的那块画面）和 want（滑到什么样算对，照题目写）")
    if any("缺口" in str(args.get(k) or "") for k in ("to_look", "watch", "want")):
        raise Rejected("有缺口要对准的（滑块拼图）用 drag_look：look 写滑块，to_look 写缺口，moving 写拼图块；"
                       "sweep_look 只用在没有缺口、要调样子的题（把图转正、里外两圈对上）")
    return args


@rule("click_look")
def _click_look(tool: str, args: dict, s: Situation) -> dict:
    listed = args.get("looks") if isinstance(args.get("looks"), list) else []
    looks = [str(x).strip() for x in listed if str(x).strip()]
    look = str(args.get("look") or "").strip()
    if not look and not looks and not str(args.get("task") or "").strip():
        raise Rejected("click_look 要写 look：要点的是画面上什么样的东西（有汽车的图片、左边第二张照片）；"
                       "依次点几样写 looks；画面上是一道要点图的题就把题目原文抄进 task")
    if any(RISKY.search(x) or SEND_WORD.search(x) for x in (look, *looks)):
        raise Rejected("发送、付钱、删除这类按钮有编号就按编号点，不按看到的点")
    if "count" in args:
        try:
            count = int(args["count"])
        except (TypeError, ValueError):
            count = 0
        if not 1 <= count <= CLICKS_MAX:
            raise Rejected(f"click_look 的 count 写 1 到 {CLICKS_MAX}：要双击写 2")
        args["count"] = count
    return args


@rule("zoom")
def _zoom(tool: str, args: dict, s: Situation) -> dict:
    target = str(args.get("target") or "")
    if not str(args.get("ask") or "").strip():
        raise Rejected("zoom 要写 ask：要看的是哪个东西、想看清什么（中间那张图上印的字、右上角的小图标是什么）")
    if target and target not in {r for r, _ in s.screen} | {t for _, t in s.screen}:
        raise Rejected(f"画面上没有「{target}」，target 写当前画面里的编号；没有编号就不写 target，程序会看着截图找")
    zooms = s.zooms if s.zooms is not None else sum(x.startswith(ZOOMED) for x in s.done)
    if zooms >= ZOOM_MAX:
        raise Rejected(f"已经连着放大看了 {ZOOM_MAX} 次还没进展：用已经看到的接着做；还没看清的不要随便选、不要猜，"
                       "用 ask_user 问用户（说清哪里没看清）")
    return args
