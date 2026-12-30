"""choose_file：在程序弹出的系统选文件窗口里，按完整路径（或图片库里的截图编号）选上一个本机文件（file chooser）。

真正怎么选由各系统的驱动做（macOS：辅助功能一层层打开，automation/io/mac/file_panel）；这里只管：
路径里有隐藏文件夹（选文件窗口里看不到）的先复制到看得见的地方再选，结果交回给模型。
"""
from __future__ import annotations

import contextlib
import os
import shutil
import time
from pathlib import Path
from typing import Any

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.media import captures
from cyber_worker.engine.shown import to_model

PICKED = "选文件「"  # 做过的事里这一步的开头
STAGE = "file_picks"  # 隐藏文件夹里的文件复制到 user_data 下这里再选


def hidden(path: str) -> bool:
    return any(part.startswith(".") for part in Path(path).parts[1:])


class FileTools:
    """LiveRunner 的一部分（mixin）。"""
    capture_dir: Path | None = None  # user_data/captures（工作室给）：复制用的文件夹放在它旁边
    _begin: Any
    _touch: Any

    def _staged(self, path: str) -> str:
        """隐藏文件夹里的文件：复制一份到看得见的地方，返回新路径。"""
        root = (Path(self.capture_dir).parent if self.capture_dir else Path.home() / "Downloads") / STAGE
        folder = root / time.strftime("%Y%m%d-%H%M%S")
        folder.mkdir(parents=True, exist_ok=True)
        return str(shutil.copy2(path, folder / Path(path).name))

    def _file_named(self, given: str) -> str:
        """给的是完整路径，或者图片库里的截图编号（用户发来的图、聊天截图）。"""
        path = os.path.abspath(os.path.expanduser(given))
        if given and not os.path.isfile(path):
            with contextlib.suppress(captures.CaptureError):
                return str(captures.resolve(Path(self.capture_dir or "user_data/captures"), given.strip()).resolve())
        return path

    def _choose_file(self, run, d, driver) -> str:
        path = self._file_named(str(d.args.get("path") or ""))
        name = Path(path).name
        step = self._begin(run, f"选文件「{name}」", d.think, "click")
        try:
            choose = getattr(driver, "choose_file", None)
            if choose is None:
                raise LiveError("这台电脑上还不能自己操作选文件的窗口"
                                + to_model("用 ask_user 请用户在选文件的窗口里选好这个文件"))
            if not os.path.isfile(path):
                raise LiveError(f"本机没有这个文件：{path}。核对一下给你的路径")
            if hidden(path):
                path = self._staged(path)
            said = choose(path)
            step.hit = True
            run.attached.append(path)
        except (LiveError, OSError) as e:
            step.failed, step.think = True, str(e)
            return f"{PICKED}{name}」失败：{e}"
        finally:
            self._touch()
        return f"{PICKED}{name}」：{said}。看一下画面，文件加进去了再接着做"


@tool("choose_file", window=True)
def _do_choose_file(rt, c: Turn) -> None:
    c.done.append(rt._choose_file(c.run, c.d, c.driver))
    c.acted = True
