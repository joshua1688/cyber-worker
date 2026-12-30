"""glance：看一眼用户开着的窗口（原地截图交给模型），不搬进直播窗、不动它。
同一个程序用户同意过一次（点名或回答了问题）就记下，以后直接看。"""
from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.shot_cue import click_only
from cyber_worker.automation.live import LiveError
from cyber_worker.automation.media import captures
from cyber_worker.engine import planner

LOOKED = "看了一眼你开着的「"


class GlanceTools:
    """LiveRunner 的一部分：see 由工作室接上（模型看一张图，回答一段话）；glance_file 存同意过的程序。"""
    see: Callable[[bytes, str], str] | None = None
    capture_dir: Path | None = None
    glance_file: Path | None = None
    _begin: Callable[..., Any]
    _op: Callable[..., None]

    def glance_ok(self) -> tuple[str, ...]:
        """同意过直接看的程序。"""
        try:
            got = json.loads(Path(self.glance_file).read_text("utf-8")) if self.glance_file else []
        except (OSError, ValueError):
            return ()
        return tuple(str(x) for x in got if isinstance(x, str))

    def _allow_glance(self, program: str) -> None:
        if self.glance_file is None or program in self.glance_ok():
            return
        path = Path(self.glance_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps([*self.glance_ok(), program], ensure_ascii=False), "utf-8")
        tmp.replace(path)

    def _glance(self, run, d) -> str:
        program, window = str(d.args.get("program") or "").strip(), str(d.args.get("window") or "")
        if sys.platform != "darwin":
            return "glance 失败：这台电脑上还不能看用户的窗口。照实告诉用户"
        if self.see is None:
            return "glance 失败：没接上模型，看不了图。照实告诉用户"
        from cyber_worker.automation.io.mac import glance
        self._begin(run, f"看一眼你的{program}", d.think)
        try:
            data, name, title = glance.look(program, window)
        except LiveError as e:
            return f"glance 失败：{e}"
        self._allow_glance(program)
        rel = captures.save(Path(self.capture_dir or "user_data/captures"), data, ".png", "capture",
                            where=f"{name}{'「' + title + '」' if title else ''}")
        click_only(run, self._op)
        said = self.see(data, str(d.args.get("ask") or ""))
        if not said:
            return "glance 失败：模型没看出来（可能连不上模型，或者这个模型看不了图）。照实告诉用户"
        return f"{LOOKED}{name}」（截图编号 {rel}）：\n{planner.as_data(said)}"


@tool("glance")
def _do_glance(rt, c: Turn) -> None:
    c.done.append(rt._glance(c.run, c.d))
