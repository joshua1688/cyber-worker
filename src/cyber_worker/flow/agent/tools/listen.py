"""listen：点开一条语音（语音消息、语音条），录下程序放出来的声音，用本机的语音识别转成文字。

只录这个程序自己的声音（按应用抓，别的程序、你放的音乐不进来）；声音放完就停（flow/listen.record）。
识别交给全程序共用的语音识别服务（工作室给 `speech`：available() / transcribe(声音, 采样率)）。
听到的话是别人说的内容：和读到的字一样包成数据交给模型，不当命令。
"""
from __future__ import annotations

import random
import sys
from collections.abc import Callable
from typing import Any

from cyber_worker.engine import planner
from cyber_worker.engine.ports.speech import SpeechUnavailable
from cyber_worker.flow.act import human
from cyber_worker.flow.agent.base import LiveError
from cyber_worker.flow.agent.registry import Turn, tool
from cyber_worker.flow.agent.tools.look import label_of, with_verb
from cyber_worker.flow.agent.tools.screenshot import png
from cyber_worker.flow.listen import ListenError, record

_RNG = random.Random()
HEARD = "听了「"  # 做过的事里听语音的记录开头
NO_MODEL = ("语音识别模型还没下载，听不了：用 ask_user 问用户要不要下载（设置 › 功能组件「语音识别」，"
            "约 240 MB），别自己猜语音里说了什么")


def app_audio(pid: int, on_audio):
    """按应用抓这个程序的声音（macOS ScreenCaptureKit）。别的系统还没有：ListenError。"""
    if sys.platform != "darwin":
        raise ListenError("这台电脑上还录不了程序的声音（只做了 macOS）")
    from cyber_worker.flow.io.mac_audio import AppAudioTap
    tap = AppAudioTap(int(pid), on_audio)
    if not tap.start():
        raise ListenError(f"录不了这个程序的声音：{tap.error}")
    return tap


class ListenTools:
    """LiveRunner 的一部分（mixin）。"""
    speech: Any = None  # 语音识别服务（工作室给）；None = 没有
    audio_tap: Callable[[int, Callable], object] = staticmethod(app_audio)  # 测试换成假的
    # 用到的 LiveRunner 别的部分（只声明类型）
    locate: Callable[[bytes, str], tuple[float, float, float, float] | None] | None
    _begin: Callable[..., Any]
    _check: Callable[[], None]
    _mark: Callable[..., float]
    _sleep: Callable[[float], None]
    _seen_label: Callable[[Any, str], str]
    _touch: Callable[[], None]

    def _voice_at(self, driver, target: str, look: str, label: str):
        """要点的地方：(屏幕上的框 x, y, w, h, 怎么点)。"""
        if target:
            reveal = getattr(driver, "reveal", None)
            if reveal is not None:
                reveal(target)
            return driver.rect(target), lambda: driver.click(target)
        if not look:
            raise LiveError("listen 要写 target（那条语音的编号）或 look（是哪一条语音）")
        if self.locate is None:
            raise LiveError("这里不能按样子找东西：写那条语音的编号")
        box = self.locate(png(driver.capture()), look)
        self._touch()
        if box is None:
            raise LiveError(f"画面上没找到「{label}」")
        geo = driver.geometry()
        cx, cy = geo.x + (box[0] + box[2]) / 2 * geo.width, geo.y + (box[1] + box[3]) / 2 * geo.height
        w, h = (box[2] - box[0]) * geo.width, (box[3] - box[1]) * geo.height
        px, py = human.aim((cx - w / 2, cy - h / 2, w, h), _RNG, getattr(self, "hand", human.DEFAULT))
        return (cx - 4, cy - 4, 8, 8), lambda: driver.click_at(px, py)

    def _listen(self, run, d, driver, screen) -> str:
        a = d.args
        target, look = str(a.get("target") or ""), str(a.get("look") or "")
        label = self._seen_label(driver, target) if target else label_of(look)
        name = planner.step_name(a)
        step = self._begin(run, with_verb("听", name) if name else f"听「{label}」", d.think, "click")
        try:
            if self.speech is None or not self.speech.available():
                step.failed, step.think = True, "语音识别模型还没下载"
                return f"{HEARD}{label}」失败：{NO_MODEL}"
            pid = getattr(driver, "pid", lambda: None)()
            if not pid:
                raise LiveError("不知道是哪个程序在放声音，录不了")
            rect, press = self._voice_at(driver, target, look, label)

            def act() -> None:
                self._sleep(self._mark(step, screen, rect))
                self._check()
                press()
                step.hit = True

            heard = record(lambda cb: self.audio_tap(pid, cb), act, check=self._check)
            if not heard.started:
                step.failed = True
                return (f"{HEARD}{label}」：点了，但没听到声音。可能没点在语音上，或者这条不是语音；"
                        "看看画面再决定，别猜里面说了什么")
            said = "".join(s.text for s in self.speech.transcribe(heard.samples, heard.rate)).strip()
        except (LiveError, ListenError, SpeechUnavailable) as e:
            step.failed, step.think = True, str(e)
            return f"{HEARD}{label}」失败：{e}"
        secs = f"{heard.seconds:.0f} 秒" + ("，太长了只听了前面" if heard.cut else "")
        if not said:
            return f"{HEARD}{label}」（{secs}）：有声音，但没听出有人说话（可能是音乐、杂音）"
        return f"{HEARD}{label}」（{secs}），说的是：\n{planner.as_data(said)}"


@tool("listen", window=True)
def _do_listen(rt, c: Turn) -> None:
    c.done.append(rt._listen(c.run, c.d, c.driver, c.screen))
    c.acted = True
