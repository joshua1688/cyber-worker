"""录像：每个帮手录自己的虚拟屏，场景页、结尾多录几秒"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.parse
from contextlib import suppress
from pathlib import Path

from cyber_worker.automation import run_trace
from cyber_worker.automation.agent.base import (
    Display,
)
from cyber_worker.automation.agent.state import (
    ACTIVE,
    Run,
)
from cyber_worker.automation.workers import Worker, short_of
from cyber_worker.engine.links import find_links
from cyber_worker.engine.quote_chain import without_quote

FRAME_GAP = 1 / 25  # 两帧之间至少隔多久


CAP_CPS = 40     # 页面字幕每秒打几个字（assistant.js 的 CAP_CPS）：录像结尾等它打完


SOUND_TICK = 1.0  # 秒：收声的程序名单多久对一次屏幕
TAIL_HOLD = 3.0  # 字幕打完再多录几秒


TAIL_LAG = 1.0   # 页面收到「做完了」、开始打最后的字幕之前的延迟


SAVED_WAIT = 3.0  # 录像停了以后最多等这么久拿到存好的文件名（存过程记录用）


TAIL_MAX = 120.0  # 保险：结尾最多多录几秒（字幕再长也不一直录下去）


def record_title(text: str, title: str = "") -> str:
    """录像的标题：模型定的任务目标、总管起过的短标题直接用；不然是你说的话。链接都换成网站名（google.com）。
    存完整的：卡片上显示不下由页面省略，播放页显示全名。"""
    text = title.strip() if title and title.strip() != text.strip() else without_quote(text)
    out, at = [], 0
    for start, end, url in find_links(text):
        host = urllib.parse.urlsplit(url if "://" in url else f"https://{url}").hostname or url
        out += [text[at:start], f" {host.removeprefix('www.')} "]
        at = end
    return " ".join("".join([*out, text[at:]]).split())


class CaptureMixin:
    """LiveRunner 的一部分（mixin）：录像：每个帮手录自己的虚拟屏，场景页、结尾多录几秒"""

    def _record_task(self, run: Run, display) -> None:
        """这件事用上了虚拟屏：开始录这个帮手自己的屏（几个帮手同时干，各录各的）。玩游戏时改成一局一个文件。"""
        if run.capture is not None or not self._w.shows:  # 后台做事的帮手（下载、视频分析）不录
            return
        capture = self._capture(display)
        if capture is not None:
            run.capture, run.recorded = capture, time.monotonic()
            said = run.shown or run.text
            capture.start(self._w.short or short_of(said), None, record_title(said, self._w.title))
            self._program_sound()

    def capture_of(self, run_id: str):
        """这件事正在录的录像；没在录是 None。"""
        now = next((w.run.capture for w in list(self._workers.values()) if w.run is not None and w.run.id == run_id), None)
        return now if now is not None else self.closing.get(run_id)

    def _program_sound(self) -> None:
        """这个帮手屏幕上的程序（正在用的、借来的、投屏的设备）放的声音送进它的录像和推流：连浏览器放网页声音的
        辅助进程一起收。开始录像、开程序、借窗口时都叫一下：已经在收就不再开，名单每 SOUND_TICK 秒跟着屏幕换。
        抓不了（没有录系统声音的权限、不是 macOS）就只有画面。"""
        with self._w.sound_lock:
            self._start_program_sound()

    def _start_program_sound(self) -> None:
        me, driver = self._w, self._w.driver
        shown = getattr(driver, "shown_pids", None)
        if me.sound is not None or shown is None:
            return
        run = me.run
        if (run is None or run.capture is None) and not self.audio.active:  # 没在录也没在推流：没人听
            return

        def heard(at, pcm) -> None:
            now = me.run.capture if me.run is not None else None
            if now is not None:
                now.audio(at, pcm)
            self.audio.push(at, pcm)

        def names() -> set[int]:
            try:
                return set(shown()) - me.own_sound   # 游戏那条路自己在收的不重复收
            except Exception:  # noqa: BLE001 —— 程序刚关掉之类：这一轮当没有
                return set()

        tap = self._process_sound(names(), heard)
        if tap is None:
            return
        me.sound = tap

        def follow() -> None:
            while me.sound is tap:
                time.sleep(SOUND_TICK)
                tap.follow(names())

        threading.Thread(target=follow, daemon=True, name="program-sound").start()

    def hear_programs(self) -> None:
        """有人开始听直播了（手机）：正在干活的帮手还没收声音的，现在开始收。"""
        for w in list(self._workers.values()):
            if w.run is not None and w.run.status in ACTIVE and w.shows and w.driver is not None:
                threading.Thread(target=self._bound(w, self._program_sound), daemon=True, name="hear-programs").start()

    def _process_sound(self, pids, on_audio):
        """按程序抓（命令行程序也行、网页的辅助进程也收）；辅助应用没装好、抓不了就没有声音。"""
        if sys.platform != "darwin" or self.audio_tap_app is None:
            return None
        from cyber_worker.automation.io.mac.process_audio import ProcessAudioTap
        tap = ProcessAudioTap(self.audio_tap_app, pids, on_audio)
        if tap.start():
            return tap
        print(f"没抓到程序的声音：{tap.error}", file=sys.stderr)
        return None

    def _quiet_programs(self) -> None:
        sound, self._w.sound = self._w.sound, None
        if sound is not None:
            with suppress(Exception):
                sound.stop()

    def _tail(self, capture, reason: str | None, answer: str, held: dict | None, title: str = "",
              trace: tuple[dict, list] | None = None, run_id: str = "") -> None:
        """录像的结尾：页面把最后的字幕一个字一个字打出来（CAP_CPS 字 / 秒），打完再多留一会儿才停。
        开着语音播报：最后一句念完，再多留一样久。
        title：做完时的录像名（模型定的任务目标），换掉开始录时先用的你的原话。trace：过程记录，存到录像旁边。
        录像存好后在运行记录里补一行它是哪个文件（run_id）。"""
        time.sleep(min(TAIL_MAX, TAIL_LAG + len(answer) / CAP_CPS + TAIL_HOLD))
        if run_id in self.closing:
            said = self.said_by(run_id) if self.said_by is not None else None
            if said is not None:
                time.sleep(max(0.0, said + TAIL_HOLD - time.monotonic()))
            self.closing.pop(run_id, None)
        with suppress(Exception):
            capture.close(reason=reason, title=title)
        if trace is not None:
            for _ in range(int(SAVED_WAIT / 0.1)):  # 写完的消息由另一个线程读：等它到
                if capture.saved:
                    break
                time.sleep(0.1)
            with suppress(Exception):  # 记不上不影响录像
                if capture.saved:
                    run_trace.write(capture.saved[-1], *trace)
            with suppress(Exception):
                if capture.saved and self._record and run_id:
                    video = capture.saved[-1]
                    self._record({"recording_of": run_id, "video": f"{video.parent.name}/{video.name}"})
        self._drop_scene(self._w)
        if held is not None:
            self._close(held)

    def _pump(self, display: Display, stop: threading.Event, held: dict) -> None:
        """画面送给这块屏现在的主人：留着的屏换了下一件事（新帮手）接着用，画面也跟过去。"""
        while not stop.is_set():
            shot, owner = display.frame(), held.get("owner")
            if owner is not None and owner.shows and shot is not None and shot != owner.frame:
                owner.frame = shot
                owner.frame_version += 1
            stop.wait(FRAME_GAP)

    def _capture(self, display):
        """录像（设置开着、显示器有画面流时）：录这个帮手自己的那块虚拟显示器，几个帮手同时干就各录各的。
        直播场景（跟着你看的那个帮手走）只给推流用，不进录像。"""
        rec = self.recording
        if not rec or not rec.get("enabled") or display is None or not hasattr(display, "frame_at"):
            return None
        from cyber_worker.automation.broadcast.cursor import CursorTrack
        from cyber_worker.automation.broadcast.episode import EpisodeCapture
        me = self._w  # 录像线程里取不到「当前帮手」：先记下是谁的录像
        self._want_scene(me, display)
        track = CursorTrack(lambda: me.run.steps if me.run is not None else [], self._motion, self.record_sound_on,
                            ops=lambda: list(me.run.ops) if me.run is not None else [],
                            pics=Path(self.capture_dir or "user_data/captures"))

        pick = {"src": display}  # 这一帧录哪个：每帧开头定一次，取画面、画不画光标都照它（交接那一下不会叠着画）

        def cursor(now: float):  # 每帧最先调：它的直播场景起来了就录场景（和你全屏看直播一样），还没起来录原画面
            src = me.scene
            pick["src"] = src if src is not None and src.frame_at() > 0 else display
            state, sounds = track.tick(now)  # 声音一直是它自己的；光标、波纹只在录原画面时由程序画（场景页自己会画）
            return (state if pick["src"] is display else None), sounds

        return EpisodeCapture(Path(rec["root"]), lambda: pick["src"].frame(), lambda: pick["src"].frame_at(),
                              int(float(rec.get("max_gb", 10)) * (1 << 30)),
                              on_saved=self._saved, cursor=cursor)

    def _want_scene(self, w: Worker, display) -> None:
        """这个帮手要录像：给它开一个自己的直播场景（后台开，开好之前录原画面）。一件事只开一次，游戏每一局共用，
        这件事结束时关掉。"""
        if self.scene_for is None or w.scene is not None or w.scene_starting:
            return
        w.scene_starting = True

        def start() -> None:
            src = None
            try:
                src = self.scene_for(w.id, getattr(display, "_size", None))
                if src is not None and not src.start():
                    src = None
            except Exception as e:  # noqa: BLE001 —— 场景起不来：照旧录原画面
                print(f"帮手 {w.id} 的直播场景没开起来：{type(e).__name__}: {e}", file=sys.stderr)
                src = None
            if src is not None and (w.run is None or w.run.status not in ACTIVE):  # 开好时这件事已经结束了
                src.stop()
                src = None
            w.scene, w.scene_starting = src, False

        threading.Thread(target=start, daemon=True, name=f"scene-{w.id}").start()

    @staticmethod
    def _drop_scene(w: Worker) -> None:
        src, w.scene = w.scene, None
        if src is not None:
            threading.Thread(target=src.stop, daemon=True, name=f"scene-stop-{w.id}").start()

    def _saved(self, path: Path) -> None:
        """一个录像写完：发通知事件（元数据里有游戏和局号，或者那件事）。"""
        try:
            meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        thumb = path.with_suffix(".jpg")
        self._emit("recording", title=(f"{meta.get('game', '游戏')} 第 {meta['round']} 局" if meta.get("round") is not None
                           else meta.get("title") or meta.get("game", "录像")),
                   text=f"得分 {meta['score']}" if meta.get("score") is not None else "",
                   image=str(thumb) if thumb.exists() else "", seconds=meta.get("seconds"))
