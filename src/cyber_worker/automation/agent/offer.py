"""要用户点头才往外交的东西：上面是内容（输出积木卡片），下面是要填的和按钮（engine/form）。

谁要交什么由给出 Offer 的那一方定（studio/commands/task.py：反馈到 GitHub）；问、读回答、交出去在 tools/web_form.py。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class WebForm:
    """内容已经填好的网页表单：打开就只差按提交。"""
    url: str
    submit: tuple[str, ...]  # 提交按钮上的字，一字不差
    done: str  # 交上去以后网址变成什么样（正则）
    site: str  # 给用户看的网站名
    file: str = ""  # 要附的图
    attach: tuple[str, ...] = ()  # 附文件按钮上的字
    attached: str = ""  # 传好以后输入框里会有的字
    uploading: str = ""  # 正在传的时候输入框里的字


@dataclass(frozen=True)
class Offer:
    key: str  # 哪一份：登录回来接着交时认得出是同一份
    question: str
    yes: str
    no: str
    build: Callable[[dict[str, Any]], WebForm]  # 各项填了什么 → 要交的表单
    fields: tuple[dict, ...] = ()
    declined: str = "好，这次不交。"
