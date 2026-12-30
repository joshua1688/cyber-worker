"""挑哪张画面当封面、主体在哪：给模型几张候选，按勾人的程度排好，再框出每张里不能被标题挡住的地方。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from cyber_worker.engine.zoom import box_of

Look = Callable[[str, str, tuple[bytes, ...]], dict | None]  # (系统提示词, 内容, 图片) → 模型回的 JSON

SUBJECT_MAX = 0.35  # 主体框占画面超过这么多：等于整张都是，不当成要避开的
PICK = """这几张画面来自同一个视频，要挑一张当封面的底图，上面会再写两行大字。
order：按适合当封面的程度从好到差排，写图的编号。人物表情有戏、动作正到一半、有冲突的排前面；
糊的、闭着眼的、看不出是什么的、满是字的排后面。
subjects：每张图里最不能被字挡住的一处：人、动物、角色框头和脸，没有就框最该看清的那样东西。
坐标按图片宽高的千分比（0–1000），左上角是 0,0。
saw：这些画面里的人在做什么、出了什么事，照看到的写两三句，不猜看不出来的。
只回 JSON：{"order": [1, 2], "subjects": [{"n": 1, "box": [左, 上, 右, 下]}], "saw": ""}"""


@dataclass(frozen=True)
class Choice:
    order: tuple[int, ...]                                     # 从 0 数，每张都在
    subjects: dict[int, tuple[float, float, float, float]]     # 左、上、宽、高，占画面的比例
    saw: str = ""                                               # 画面里在发生什么


def choose(images: list[bytes], title: str, look: Look | None) -> Choice:
    """模型用不了、回的不像话：照原来的顺序，没有主体。"""
    every = tuple(range(len(images)))
    if look is None or not images:
        return Choice(every, {})
    got = look(PICK, f"视频标题：{title}\n一共 {len(images)} 张，按先后编号 1–{len(images)}。", tuple(images)) or {}
    order = [int(n) - 1 for n in got.get("order") or [] if str(n).isdigit() and 1 <= int(n) <= len(images)]
    subjects = {}
    for s in got.get("subjects") or []:
        if not isinstance(s, dict) or not str(s.get("n")).isdigit():  # 数字有时写成字符串
            continue
        n = int(s["n"])
        box = box_of([float(v) if str(v).isdigit() else v for v in s.get("box") or []])
        if box and 1 <= n <= len(images):
            left, top, right, bottom = box
            if 0 < (right - left) * (bottom - top) <= SUBJECT_MAX:
                subjects[n - 1] = (left, top, right - left, bottom - top)
    return Choice(tuple(dict.fromkeys([*order, *every])), subjects, str(got.get("saw") or "").strip())
