"""用户说了时段（「明天下午」「3 点到 6 点」），眼前又是一长列带钟点的：一屏屏划、不写钟点的读，都换成按钟点直接跳过去读。
只提醒模型不管用：它照样一屏屏划，划几屏就交差。一件事只替它换一次，之后照它说的来。"""
from __future__ import annotations

import re
from dataclasses import replace

from cyber_worker.automation.agent.clock_span import SPEC, by_clock, jumbled, minutes_of, said_clock
from cyber_worker.automation.agent.context import TaskState

DAY_PARTS = {"凌晨": (0, 6), "早上": (5, 10), "上午": (6, 12), "中午": (11, 14), "下午": (12, 18),
             "傍晚": (17, 20), "晚上": (18, 24)}
NOTE = "（用户要的是{part}，这一列按钟点排：程序直接跳到 {start} 读到 {end}，不用一屏屏划）"
MIXED = "clock_mixed"  # 记在 TaskState.once 里：这件事里的列表不按钟点排
_PART = re.compile("|".join(DAY_PARTS))
_RANGE = re.compile(rf"({SPEC.pattern})\s*(?:到|至|[-–—~～])\s*({SPEC.pattern})")


def asked_span(text: str) -> tuple[str, str, str] | None:
    """用户的话里要的那一段：（怎么说的, 开头, 结尾）。没说时段、说了不止一段是 None。"""
    if (m := _RANGE.search(text)) is not None:
        first, second = m.group(1), m.group(1 + 1 + SPEC.groups)
        part = _PART.match(first)
        if part and not _PART.match(second):  # 「下午3点到6点」：后一头也是下午
            second = part.group() + second
        a, b = minutes_of(first), minutes_of(second)
        if a is not None and b is not None and a < b:
            return m.group(0), said_clock(a), said_clock(b)
    parts = set(_PART.findall(text))
    if len(parts) != 1:
        return None
    part = parts.pop()
    start, end = DAY_PARTS[part]
    return part, f"{start:02d}:00", f"{end:02d}:00" if end < 24 else "23:59"


def seek_instead(d, seen, st: TaskState, text: str):
    """模型要划一屏、要不写钟点地读：换成按钟点读。用不着换的原样返回。"""
    a = d.args
    texts = list(dict(seen).values())
    if jumbled(texts):  # 见过一屏是乱的：下一屏碰巧从早到晚也不算按钟点排
        st.first(MIXED)
    plain_scroll = d.tool == "scroll" and not a.get("edge") and a.get("to") is None and a.get("direction") in ("up", "down")
    plain_read = d.tool == "read_all" and not any(a.get(k) for k in ("from", "to", "since", "more", "limit", "sort", "picture"))
    if d.tool == "read_all" and (a.get("from") or a.get("to")):
        st.first("clock_seek")  # 它自己写了范围：以后也不替它换
    if not (plain_scroll or plain_read) or MIXED in st.once or not by_clock(texts) or (span := asked_span(text)) is None:
        return d
    if not st.first("clock_seek"):
        return d
    part, start, end = span
    st.done.append(NOTE.format(part=part, start=start, end=end))
    return replace(d, tool="read_all", args={"direction": "down", "from": start, "to": end})
