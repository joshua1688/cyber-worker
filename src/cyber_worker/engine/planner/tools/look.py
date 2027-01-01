"""照着看到的东西动手的工具（zoom / click_look / drag_look / sweep_look）的硬规矩。"""

from __future__ import annotations

from cyber_worker.engine.planner.checks import PAY_BUTTON, RISKY, SEND_WORD, ZOOM_MAX, ZOOMED, rule
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools import EN_MAX

CLICKS_MAX = 3  # click_look 每处最多连点几下（三击选一段）


@rule("drag_look")
def _drag_look(tool: str, args: dict, s: Situation) -> dict:
    if args.get("restore") is True and args.get("from_cell") is None:  # 打乱的格子拼回原样：每块该在哪由程序算
        if not str(args.get("look") or "").strip():
            raise Rejected("drag_look 拼回原样也要写 look：拼图所在的那一块（如「拼图」）")
        return {k: v for k, v in args.items() if k not in ("to_cell", "to_look")}
    cells = [args.get(k) for k in ("from_cell", "to_cell")]
    if any(c is not None for c in cells):  # 按格子号拖：两个都要是不同的正整数
        nums = [c if isinstance(c, int) and not isinstance(c, bool) else
                (int(c) if isinstance(c, str) and c.strip().isdigit() else None) for c in cells]
        if None in nums or min(nums) < 1 or nums[0] == nums[1]:
            raise Rejected("drag_look 按格子拖要写两个不同的格子号 from_cell、to_cell（按行从左到右、从上到下数，1 开始）")
        if not str(args.get("look") or "").strip():
            raise Rejected("drag_look 按格子拖也要写 look：格子所在的那一块（如「拼图」）")
        return {**args, "from_cell": nums[0], "to_cell": nums[1]}
    if args.get("angle") is not None or args.get("around") is not None:  # 转到某个角度：针、中心、角度都要有
        try:
            deg = float(args.get("angle"))
        except (TypeError, ValueError):
            deg = float("nan")
        if not (0 <= deg <= 360) or not str(args.get("around") or "").strip() or not str(args.get("look") or "").strip():
            raise Rejected("drag_look 转到某个角度要写 look（转哪根，如「时针」）、around（绕着转的中心，如「表盘中心」）"
                           "和 angle（0–360，从正上方顺时针数）")
        return {**args, "angle": deg % 360}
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
    if len(looks) > 1 and args.get("all") and not str(args.get("task") or "").strip():
        # 选图题拆成几样各自「全部」：每样都把背景里露一点的格子也选上（找小汽车选上了背景桥上有车的鱼）
        raise Rejected("选图题（几格里选出所有…）不要拆成几样各自 all：把屏幕上的题目原文一字不改抄进 task，"
                       "不写 look / looks，一次交给看图的模型按格子做完")
    if pay := next((m[0] for x in (look, *looks) if (m := PAY_BUTTON.search(x))), ""):
        raise Rejected(f"「{pay}」是付钱的动作，不能替用户点。用 ask_user 交给用户")
    if any(RISKY.search(x) or SEND_WORD.search(x) for x in (look, *looks)):
        raise Rejected("发送、付钱、删除这类按钮有编号就按编号点，不按看到的点")
    if "cells" in args:
        cells = args["cells"] if isinstance(args["cells"], list) else [args["cells"]]
        nums = [int(c) for c in cells if (isinstance(c, int) and not isinstance(c, bool))
                or (isinstance(c, str) and c.strip().isdigit())]
        if not nums or len(nums) != len(cells) or min(nums) < 1:
            raise Rejected("click_look 的 cells 写格子号列表，如 [6, 7, 10, 11]：按行从左到右、从上到下数，1 开始")
        args["cells"] = nums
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


@rule("count_look")
def _count_look(tool: str, args: dict, s: Situation) -> dict:
    raw = args.get("en")
    phrases = [str(p).strip() for p in (raw if isinstance(raw, list) else [raw]) if str(p or "").strip()]
    phrases = list(dict.fromkeys(phrases))[:EN_MAX]
    if not str(args.get("look") or "").strip() or not phrases or \
            not all(p.isascii() and any(c.isalpha() for c in p) for p in phrases):
        raise Rejected("count_look 要写 look（要数的是什么）和 en（同一样东西的 1–3 个英文说法，"
                       "如 [\"brick\", \"colored block\"]）")
    return {**args, "en": phrases}
