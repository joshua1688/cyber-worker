"""勾选框、单选框和旁边那段字是一回事：只列框，不把字再列一遍（点那段字常常勾不上）；框自己没名字的，拿旁边的字当名字。
打分表格里一格一个框、哪个都没名字：叫「这一行的字 · 这一列的字」。一排一样的符号（★★★★★）写明是第几个。"""
from __future__ import annotations

from collections.abc import Callable, Sequence

UNNAMED = "没写名字的勾选框"
CELL = " · "  # 表格里的框叫「行 · 列」
SAME_ROW = 12.0  # 框和字的中心上下差这么多（点）以内算一行
CAPTION_GAP, CAPTION_MAX = 80.0, 20  # 输入框的名字离框多近（点）、最长几个字：再长的是正文
NEXT_TO = 60.0   # 左右隔这么多以内算挨着


def _level(a, b) -> bool:
    return abs((a[1] + a[3] / 2) - (b[1] + b[3] / 2)) <= max(SAME_ROW, a[3] / 2)


def _beside(box, text) -> bool:
    if box is None or text is None:
        return False
    return _level(box, text) and max(text[0] - (box[0] + box[2]), box[0] - (text[0] + text[2])) <= NEXT_TO


def _overlap(a, b) -> bool:
    """上下叠着的两个框，横着看是不是同一列。"""
    return min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) >= min(a[2], b[2]) / 2


def grid(boxes: dict[int, tuple], texts: Sequence[tuple[str, tuple]]) -> dict[int, str]:
    """没名字的框排成了表格（一行至少两个，上面有列名、左边有行名）的：每个框叫什么。"""
    out: dict[int, str] = {}
    for i, box in boxes.items():
        row = [r for r in boxes.values() if _level(box, r)]
        above = [(r[1], t) for t, r in texts if r[1] + r[3] <= box[1] + 1 and _overlap(box, r)]
        left = min(r[0] for r in row)
        before = [(r[0], t) for t, r in texts if _level(box, r) and r[0] + r[2] <= left]
        # 字夹在框中间的（○ 男 ○ 女）不是表格
        between = any(_level(box, r) and left < r[0] < max(b[0] for b in row) for _t, r in texts)
        if len(row) >= 2 and above and before and not between:
            out[i] = f"{max(before)[1]}{CELL}{max(above)[1]}"
    return out if len(set(out.values())) == len(out) else {}


def numbered(found: Sequence[tuple], text_of: Callable[[object], str],
             frame_of: Callable[[object], tuple | None]) -> dict[int, str]:
    """一排挨着的、一模一样的单个符号（打星）：第几个。单个的字不算（正文里常有一样的字）。"""
    out: dict[int, str] = {}
    run: list[int] = []
    for i in range(len(found) + 1):
        text = text_of(found[i][0]).strip() if i < len(found) and found[i][1] in ("AXStaticText", "AXButton") else ""
        same = (bool(run) and text == text_of(found[run[0]][0]).strip()
                and _beside(frame_of(found[run[-1]][0]), frame_of(found[i][0])))
        if not same:
            if len(run) >= 3:
                out.update({j: f"（第 {n} 个，共 {len(run)} 个）" for n, j in enumerate(run, 1)})
            run = []
        if len(text) == 1 and not text.isalnum():
            run.append(i)
    return out


def captions(found: Sequence[tuple], inputs: set[str], text_of: Callable[[object], str],
             frame_of: Callable[[object], tuple | None]) -> dict[int, str]:
    """输入框叫什么：左边挨着的字，没有就是正上方的字（「订单号 [   ]」）。网页自己写了名字的以网页的为准。"""
    out: dict[int, str] = {}
    boxes = [(role, r, text_of(e).strip() if role == "AXStaticText" else "") for e, role, *_ in found if (r := frame_of(e))]
    for i, (element, role, *_) in enumerate(found):
        if role not in inputs or not (box := frame_of(element)):
            continue
        left = [(r[0] + r[2], kind, t) for kind, r, t in boxes if r != box and _level(r, box) and r[0] + r[2] <= box[0] + 2]
        near = max(left, default=(0.0, "", ""))
        if near[1] == "AXStaticText" and box[0] - near[0] <= CAPTION_GAP:
            out[i] = near[2]
            continue
        above = [(r[1] + r[3], kind, t) for kind, r, t in boxes if r != box and r[1] + r[3] <= box[1] + 2 and _overlap(box, r)]
        near = max(above, default=(0.0, "", ""))
        if near[1] == "AXStaticText" and box[1] - near[0] <= CAPTION_GAP / 2:
            out[i] = near[2]
    return {i: t.rstrip("：: *") for i, t in out.items() if 0 < len(t) <= CAPTION_MAX}


def pair(found: Sequence[tuple], toggles: set[str], text_of: Callable[[object], str],
         frame_of: Callable[[object], tuple | None]) -> tuple[set[int], dict[int, str]]:
    """found：（控件, 角色, …），按屏幕顺序。返回（不用再列的字, 没名字的框叫什么）。"""
    skip: set[int] = set()
    bare = {i: r for i, (e, role, *_) in enumerate(found) if role in toggles and not text_of(e).strip() and (r := frame_of(e))}
    names: dict[int, str] = {}
    if len(bare) >= 2:
        names = grid(bare, [(t, r) for e, role, *_ in found
                            if role == "AXStaticText" and (t := text_of(e).strip()) and (r := frame_of(e))])
    for i, (element, role, *_) in enumerate(found):
        if role not in toggles or i in names:
            continue
        name = text_of(element).strip()
        near = [j for j in (i + 1, i - 1) if 0 <= j < len(found) and j not in skip and found[j][1] == "AXStaticText"
                and _beside(frame_of(element), frame_of(found[j][0]))]
        if name:
            skip.update(j for j in near if text_of(found[j][0]).strip() == name)
            continue
        at = near[0] if near else None
        names[i] = text_of(found[at][0]).strip() if at is not None else ""
        if at is not None and names[i]:
            skip.add(at)
        names[i] = names[i] or UNNAMED
    return skip, names
