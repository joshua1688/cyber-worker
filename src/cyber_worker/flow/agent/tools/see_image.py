"""see_image：看一张图片库里的图（用户在聊天软件里发来的图、截下来的图），把图交给模型，照问的回答。"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from cyber_worker.engine import planner
from cyber_worker.flow.agent.registry import Turn, tool
from cyber_worker.flow.media import captures

SEEN = "看了图「"


class SeeImageTools:
    """LiveRunner 的一部分：see 由工作室接上（模型看一张图，回答一段话）。"""
    see: Callable[[bytes, str], str] | None = None
    capture_dir: Path | None = None
    _begin: Callable[..., Any]

    def _see_image(self, run, d) -> str:
        rel = str(d.args.get("capture") or "")
        try:
            path = captures.resolve(Path(self.capture_dir or "user_data/captures"), rel)
        except captures.CaptureError as e:
            return f"see_image 失败：{e}"
        if self.see is None:
            return "see_image 失败：没接上模型，看不了图。照实告诉用户现在看不了图片"
        self._begin(run, "看你发来的图", d.think)
        said = self.see(path.read_bytes(), str(d.args.get("ask") or ""))
        if not said:
            return "see_image 失败：模型没看出来（可能连不上模型，或者这个模型看不了图）。照实告诉用户"
        return f"{SEEN}{rel}」：\n{planner.as_data(said)}"


@tool("see_image")
def _do_see_image(rt, c: Turn) -> None:
    c.done.append(rt._see_image(c.run, c.d))
