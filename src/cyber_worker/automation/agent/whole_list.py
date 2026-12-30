"""用户要从一列里比出「最怎么样」的：程序回到最上面整个读一遍，不让模型看一两屏就下结论。

只退回去提醒不够：它再划一屏又交差，漏掉的正好是最高分、最快的那条。只管手机、平板：电脑上的列表多半能排序，也报得出滚动位置。
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from cyber_worker.automation.agent.context import TaskState
from cyber_worker.automation.agent.guards.skim import claims_beyond, started_midway
from cyber_worker.engine import row_facts

NOTE = "（要比出最怎么样的，得看完整个列表：程序回到最上面、从头读一遍）"
NOT_SENT = "（你刚写的那份回答还没给用户看到：读完以后重新写完整的，不要写「见上面」）"
ONCE = "whole_list"
ON_DEVICE = re.compile(r"手机|平板")
_READ = ("滚动读", "读列表", "按范围读", "截长图读")
_HASTY = ("scroll", "read_all", "finish", "web_search")
_OWN_WAY = ("from", "to", "since", "more", "limit", "picture")


def read_instead(d: Any, seen: Iterable[tuple[str, str]], st: TaskState, request: str) -> Any:
    """没读完整列就划一屏、交差，或者照眼前这几条上网查：换成从头读到底，一件事只换一次。用不着换的原样返回。"""
    a, driver = d.args, st.driver
    if d.tool not in _HASTY or driver is None or getattr(driver, "touch", bool)() is not True:
        return d
    if not claims_beyond(request) or not row_facts.is_list((text for _, text in seen), st.viewed):
        return d
    if d.tool == "read_all":  # 它自己要读：停在中段的，先回到最上面
        midway = not any(a.get(k) for k in _OWN_WAY) and a.get("direction") != "up" \
            and started_midway(st.done, getattr(driver, "place_note", str)(), request)
        return replace(d, args={**a, "from_top": True}) if midway else d
    if d.tool == "scroll" and (a.get("edge") or a.get("to") is not None or a.get("direction") not in ("up", "down")):
        return d
    if d.tool == "web_search" and not (ON_DEVICE.search(request) and any(x.startswith("打开「") for x in st.done)):
        return d  # 说的不是手机上这个列表
    if d.tool in ("finish", "web_search") and any(x.startswith("点击 ") for x in st.done):  # 多半停在点进去的详情页，不是那个列表
        return d
    if any(x.startswith(_READ) for x in st.done) or not st.first(ONCE):
        return d
    draft = str(a.get("result") or "") if d.tool == "finish" else ""
    st.returned = max(st.returned, draft, key=len)
    st.done.append(NOTE + (NOT_SENT if draft else ""))
    return replace(d, tool="read_all", args={"direction": "down", "from_top": True})


_UNSEEN = re.compile(r"\s*(?:刚才|刚刚|之前|前面|上一[版稿])[^。！\n]{0,30}"
                     r"(?:漏|只看|没看全|写错|说错|看错|更正)[^。！\n]{0,30}[。！：:\n]\s*")


# 「上面那条就是完整答案」：指的是退回去的那一稿
_POINTS_UP = re.compile(r"(?:上面|前面|刚才|刚刚|之前|上一条)[^。！\n]{0,12}"
                        r"(?:完整|答案|回答|结果|说过|写过|给过|发过|给你了|列好)")


def whole_answer(answer: str, st: TaskState) -> str:
    """只说「上面那条就是答案」、正文没写：用户没见过上面那条，交留着的那一稿。"""
    if st.returned and len(answer) < len(st.returned) / 2 and _POINTS_UP.search(answer):
        return st.returned
    return answer


def drop_correction(answer: str, request: str, st: TaskState) -> str:
    """开头那句「刚才漏看了，更正一下」说的是退回去的那一稿，用户没见过：去掉。用户自己在说刚才的事时不动。"""
    if (ONCE not in st.once and not st.returned) or st.steers or re.search(r"刚才|刚刚|之前|前面|不对|错", request):
        return answer
    return _UNSEEN.sub("", answer, count=1) if _UNSEEN.match(answer) else answer
