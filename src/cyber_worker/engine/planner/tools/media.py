"""视频的工具（video_download …）：参数写法的硬规矩。"""

from __future__ import annotations

from cyber_worker.engine.planner.checks import form
from cyber_worker.engine.planner.situation import Situation
from cyber_worker.engine.planner.tools.web import _check_link_copied


@form("video_download")
def _video_download_form(tool: str, args: dict, s: Situation) -> dict:
    return _check_link_copied(tool, args, s)  # 见过的网址写法不同、编码抄错一个字：换成见过的原样
