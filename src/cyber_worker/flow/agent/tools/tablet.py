"""to_tablet：把电脑上的视频 / 图片放进 USB 接着的手机 / 平板的相册，要配的字放进剪贴板。

这里只放文件、放字；之后在设备的投屏窗口里打开微信发朋友圈由助手自己操作。
真正怎么放由工作室接上的设备做（flow/io/android/adb.DeviceMedia.put_media）。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from cyber_worker.flow.agent.registry import Turn, tool
from cyber_worker.flow.io.android.adb import ASK_WHICH, SeveralDevices

PUT = "放进平板「"  # 做过的事里这一步的开头
NO_TABLET = "这台电脑上没接手机或平板：用 ask_user 请用户用数据线接上，或者问要不要改在电脑上发"


class TabletTools:
    """LiveRunner 的一部分（mixin）。"""
    tablet: Any = None  # USB 接着的设备（工作室给）：put_media(path) → 平板上的路径，出错抛异常（消息给人看）
    clipboard: Any = None  # (读, 写) 电脑剪贴板
    _begin: Any
    _touch: Any

    def _to_tablet(self, run, d) -> str:
        path = os.path.abspath(os.path.expanduser(str(d.args.get("path") or "")))
        text = str(d.args.get("text") or "")
        name = Path(path).name
        step = self._begin(run, f"放进平板「{name}」", d.think)
        try:
            if self.tablet is None:
                raise RuntimeError(NO_TABLET)
            if not os.path.isfile(path):
                raise RuntimeError(f"本机没有这个文件：{path}。核对一下给你的路径")
            self.tablet.put_media(Path(path), str(d.args.get("device") or ""))
            copied = ""
            if text and self.clipboard is not None:
                self.clipboard[1](text)
                copied = "要配的字已经放进电脑剪贴板（平板窗口开着时平板上长按输入框就能「粘贴」）。"
            step.hit = True
        except Exception as e:  # noqa: BLE001 —— 平板没装、没开起来、adb 出错：原样告诉模型
            step.failed, step.think = True, str(e)
            how = f"。{ASK_WHICH}，再带上 device 放一次" if isinstance(e, SeveralDevices) else ""
            return f"{PUT}{name}」失败：{e}{how}"
        finally:
            self._touch()
        return (f"{PUT}{name}」：已经在平板相册的「CyberWorker」相簿里。{copied}"
                "接着把平板窗口借过来，自己打开微信 → 发朋友圈 → 从相册选这个 → "
                + ("长按输入框粘贴配的字 → " if copied else "") + "点发表")


@tool("to_tablet")
def _do_to_tablet(rt, c: Turn) -> None:
    """不用窗口：只往平板里放文件。"""
    c.done.append(rt._to_tablet(c.run, c.d))
    c.acted = True
