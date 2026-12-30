"""游戏：交给游戏智能体玩、录每一局、游戏声音"""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import traceback
from contextlib import suppress

from cyber_worker.automation.agent.base import (
    Driver,
    LiveCancelled,
)
from cyber_worker.automation.agent.jobs import (
    GAME_EVENT,
)
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import (
    Job,
    Run,
)
from cyber_worker.automation.agent.tools.read import (
    card_progress,
)
from cyber_worker.automation.workers import short_of

GAME_ROUNDS, GAME_ROUNDS_MAX = 3, 10  # play_game 默认玩几局、最多几局


GAME_CMD = ["-m", "cyber_worker.game.play"]  # 游戏智能体的子进程入口（python 后面接的）


FOCUS_LEAD = 0.8  # 秒：游戏进程报了要点哪儿以后等这么久才点（game/env.FOCUS_LEAD，两边一样）


HIGHLIGHT_MOMENTS = ("best", "big", "streak")  # 录像进度条上标的：破纪录、一次大爆发、连着得分（普通得分、输了都不标）


class GameTools:
    """LiveRunner 的一部分（mixin）：游戏：交给游戏智能体玩、录每一局、游戏声音"""

    def _start_game(self, run: Run, d, driver: Driver, display=None) -> str:
        """实时游戏（贪吃蛇这类，一格零点几秒）每一步都问模型来不及：交给游戏智能体在子进程里自己看画面、自己按键。
        这是后台任务：开了就返回编号，主循环接着接用户的话；打完往收件箱发完成通知。"""
        env = self._game() if self._game else None
        pid = driver.pid() if hasattr(driver, "pid") else None
        if env is None or not pid:
            return "play_game 失败：这里还不能让游戏帮手在后台自己玩（要在 macOS 上、设置里配好模型），只能自己一步步按键"
        if busy := self._running_jobs():
            return f"play_game 失败：{busy[0].id} 还在玩，用 wait_agent 等它，或者先 job_kill"
        rounds = max(1, min(int(d.args.get("rounds") or GAME_ROUNDS), GAME_ROUNDS_MAX))
        name = driver.app_name()
        if run.capture is not None:  # 游戏一局一个录像：打开游戏前那一小段不留
            run.capture.discard()
            run.capture.close()
            run.capture = None
        with self._lock:  # 这个帮手是在玩游戏：帮手栏上换成游戏的图标和名字
            me = self._w
            me.kind, me.icon = "game", self._icons.get("game", me.icon)
            if me.auto_short:
                me.short = short_of(name)
        step = self._begin(run, f"开始玩「{name}」（{rounds} 局）", d.think, "key")
        self._job_seq += 1
        job = Job(f"game{self._job_seq}", f"玩「{name}」，共 {rounds} 局", step)

        def work() -> None:
            status = "failed"
            try:
                job.result = self._play_game(run, driver, display, job, env, pid, name, rounds)
                status = "stopped" if job.stop.is_set() else "failed" if job.result.startswith("play_game 失败") else "done"
            except LiveCancelled:
                status, job.result = "stopped", "你点了停下"
            except Exception as e:  # noqa: BLE001 —— 后台线程：出错也要发完成通知，不能让模型一直等
                traceback.print_exc()
                job.result = f"玩的时候出错了：{e}"
            finally:
                word = {"done": "打完了", "failed": "没玩成", "stopped": "停掉了"}.get(status, status)
                with self._lock:  # 状态和完成通知一起变：等着的那边不会看到「结束了」却还没有通知
                    job.status = status
                    self._notices.append(f"{job.id}（{job.title}）{word}：{job.result}")
                    self.version += 1

        job.thread = threading.Thread(target=self._bound(self._w, work), daemon=True, name=job.id)
        with self._lock:
            self._jobs[job.id] = job
        job.thread.start()
        return (f"已在后台开始：任务 {job.id}，{job.title}。程序会等它，用户插话、打完都会叫醒你；"
                "用户要停或要做别的事，先 job_kill")

    def _game_focus(self, run: Run, step, at: list) -> None:
        """游戏进程在后台点自己的窗口（光标不动）：直播窗里的光标先游过去，到了那一刻记一下点击（出声、波纹）。"""
        if run.screen is None:
            return
        with suppress(TypeError, ValueError):
            x, y = float(at[0]), float(at[1])
            took = self._mark(step, run.screen, (x - 4, y - 4, 8, 8))
            self._op(run, "click", {"button": "left"}, at=time.monotonic() + min(took, FOCUS_LEAD))

    def _play_game(self, run: Run, driver: Driver, display, job: Job, env: dict, pid: int, name: str, rounds: int) -> str:
        """后台线程里：开游戏控制器子进程，读它的输出更新那一步（字幕、局数、分数），停下就结束整个进程组。"""
        step = job.step
        env = {**env, "CW_GAME_PID": str(pid), "CW_KEY_EVENTS": "1"}  # 每按一个键报一声：直播、录像按它出按键声
        rect = driver.frame()
        sharing = display is not None and rect is not None and hasattr(display, "share")
        if sharing:  # 虚拟屏只有本进程录得到：直播的画面原样分一份给它，它不自己录
            env["CW_FRAMES"] = display.share(rect)
        proc = subprocess.Popen([sys.executable, *GAME_CMD, name, str(rounds)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                env={**os.environ, **env}, start_new_session=True)
        job.pid, job.on_screen = proc.pid, True
        moved_at = time.monotonic()
        lines: queue.Queue[str | None] = queue.Queue()

        def pump() -> None:
            for line in proc.stdout:
                lines.put(line.rstrip("\n"))
            lines.put(None)

        threading.Thread(target=pump, daemon=True, name="game-out").start()
        scores = job.scores  # 每局得分：模型问进度时照这个答
        told, last = "", ""
        capture = self._capture(display)

        def heard(at, pcm) -> None:  # 游戏的声音：这个帮手自己的录像 + 推流
            if capture is not None:
                capture.audio(at, pcm)
            self.audio.push(at, pcm)

        sound, tapped = None, False

        def report() -> None:  # 卡片的进度行：第几局 · 本局几分 · 最高几分
            now = step.facts.get("score") if job.playing > len(scores) else None
            side = " · ".join(x for x in (f"本局 {now} 分" if now else "",
                                          f"最高 {max(scores)} {job.unit}" if scores else "") if x)
            at = min(rounds, max(1, job.playing or len(scores)))
            self._progress(run, card_progress(f"第 {at} / {rounds} 局", done=len(scores), total=rounds, side=side))

        report()
        try:
            while True:
                self._check()
                if job.stop.is_set():  # job_kill
                    break
                if not tapped and (capture is not None or self.audio.active):  # 有录像或推流在听才抓游戏声音
                    tapped, sound = True, self._process_sound({int(pid)}, heard) or self._game_audio(pid, heard)
                    if sound is not None:
                        self._w.own_sound.add(int(pid))   # 游戏自己在收：总的那条不重复收
                if sharing and time.monotonic() - moved_at > 1:  # 窗口挪了：分出去的那一块跟着挪
                    moved_at = time.monotonic()
                    if (now := driver.frame()) is not None:
                        display.move_share(now)
                try:
                    line = lines.get(timeout=0.2)
                except queue.Empty:
                    continue
                if line is None:
                    break
                if not line.startswith(GAME_EVENT):  # 调试日志：只留着出错时说明，不上页面
                    if line.strip():
                        last = line.strip()
                    continue
                try:
                    ev = json.loads(line[len(GAME_EVENT):])
                except ValueError:
                    continue
                if ev.get("say"):  # 控制器翻成大白话的那句：字幕和步骤里的「想」
                    step.think = str(ev["say"])[:200]
                    step.moment, step.short = str(ev.get("moment") or ""), str(ev.get("short") or "")[:200]
                    step.facts = {k: str(ev[k])[:40] for k in ("what", "verb", "d", "score", "n") if k in ev}
                    if capture is not None and step.moment in HIGHLIGHT_MOMENTS:  # 进度条只标高光时刻
                        capture.mark(step.moment, step.short, int(step.facts.get("n") or 0))
                    if step.moment in HIGHLIGHT_MOMENTS and isinstance(ev.get("at"), list):
                        self._moment_mark(run, ev["at"], step.short or step.think)
                    report()
                    self._touch()
                elif isinstance(ev.get("focus"), list) and len(ev["focus"]) == 2:  # 控制器要点一下网页拿键盘焦点
                    self._game_focus(run, step, ev["focus"])
                elif "key" in ev:  # 控制器按了一个键：和助手自己按键一样记一个操作（一下一声）
                    self._op(run, "key", {"label": str(ev["key"])[:20]})
                elif "doing" in ev:  # 在等模型：页面这一步显示「思考中」，答完换回来
                    step.doing = str(ev["doing"] or "")
                    self._touch()
                elif "start" in ev:  # 新的一局开始：分数等这局打完再写
                    job.playing = int(ev["start"])
                    if capture is not None:
                        capture.start(name, int(ev["start"]))
                    step.name = f"玩「{name}」：第 {int(ev['start'])} 局"
                    report()
                    self._touch()
                elif "round" in ev:
                    scores.append(int(ev.get("score") or 0))
                    job.unit = str(ev.get("unit") or job.unit)
                    if capture is not None:
                        capture.end(score=scores[-1])
                    step.name = f"玩「{name}」：第 {len(scores)} 局得了 {scores[-1]} {job.unit}"
                    report()
                    self._touch()
                elif ev.get("tell"):
                    told = str(ev["tell"])
        finally:
            # 它开的学世界模型的子进程和它同一个进程组：控制器正常玩完自己退出了，那个子进程还在一直问模型，
            # 占着本地模型让助手下一句排队。所以不管它退没退，整组都结束
            with suppress(ProcessLookupError, PermissionError):
                if job.paused:  # 暂停着收不到结束信号：先让它继续
                    os.killpg(proc.pid, signal.SIGCONT)
                os.killpg(proc.pid, signal.SIGTERM)
            job.paused = False
            if proc.poll() is None:
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    with suppress(ProcessLookupError, PermissionError):
                        os.killpg(proc.pid, signal.SIGKILL)
            if sound is not None:
                sound.stop()
                self._w.own_sound.discard(int(pid))
            if capture is not None:  # 没打完的这一局也存下来
                capture.close(reason="停掉了" if job.stop.is_set() else None)
            if sharing:  # 它停了再收回画面
                display.unshare()
            step.doing = ""
        self._touch()
        got = (f"玩了 {len(scores)} 局，每局得分：{'、'.join(map(str, scores))}" if job.unit == "分" else
               f"玩了 {len(scores)} 局，每局坚持了：{'、'.join(f'{x} {job.unit}' for x in scores)}") if scores else "一局都没玩完"
        if job.stop.is_set():
            return f"中途停掉了，{got}" + (f"。游戏帮手说：{told}" if told else "")
        if not scores and not told:
            step.failed = True
            return (f"play_game 失败：没玩起来（{last or '没有输出'}）。用 fail 照实说卡在哪；"
                    "实时的游戏别自己一下一下按键代替（每按一下要好几秒，跟不上）")
        return (got + (f"。游戏帮手说：{told}" if told else "")
                + "。局数、得分以这里为准（游戏窗口上自己显示的局数不算），照实告诉用户玩得怎么样")

    @staticmethod
    def _game_audio(pid, on_audio):
        """抓游戏自己的声音交给声音总线（录像、推流；macOS：按应用抓，只有这个游戏的声音）。抓不了就没有游戏声音。"""
        if not pid or sys.platform != "darwin":
            return None
        try:
            from cyber_worker.automation.io.mac_audio import AppAudioTap
            tap = AppAudioTap(int(pid), on_audio)
            if tap.start():
                return tap
            print(f"没抓到游戏声音：{tap.error}", file=sys.stderr)
        except Exception as e:  # noqa: BLE001 —— 声音是锦上添花，出错照样录画面、推流
            print(f"没抓到游戏声音：{type(e).__name__}: {e}", file=sys.stderr)
        return None


@tool("play_game", window=True)
def _do_play_game(rt, c: Turn) -> None:
    c.done.append(rt._start_game(c.run, c.d, c.driver, c.held.get("display")))
    c.acted = True
