"""后台任务：子进程、进度、完成通知、等待、停止"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from contextlib import suppress

from cyber_worker.automation.agent import same_name
from cyber_worker.automation.agent.base import (
    LiveError,
    LiveModelDown,
)
from cyber_worker.automation.agent.common import (
    left,
    off_screen,
)
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import (
    Job,
    Run,
)
from cyber_worker.automation.agent.timebound import day_notes
from cyber_worker.automation.media import library, parse_service
from cyber_worker.automation.workers import Worker, short_of
from cyber_worker.engine import planner
from cyber_worker.engine.planner.prompt import recent_history
from cyber_worker.engine.voice.deliverable import asked_again
from cyber_worker.engine.voice.figures import stands_alone

THOUGHTS, THOUGHT_CHARS = 3, 240  # 带给下一步的前几步判断：几条、每条多长


MODEL_RETRY, MODEL_WAIT = 15.0, 600.0  # 模型服务答不了时：隔几秒再问一次、最多等几秒（重启加载模型常要一两分钟）
WAIT_MS, WAIT_MAX_MS = 600_000, 3_600_000  # wait_agent 默认等多久、最多等多久：有新情况马上回来


GAME_EVENT = "@cw "  # 游戏智能体输出里给工作室的那几行（cyber_worker.game.play.EVENT）


JOB_VERBS = {  # 后台任务 → 聊天软件里状态消息的第一行（和上传、分割同一个排法）
    "video_download": "🔎 正在找视频",  # 真开始下了（有字节）才换成「⬇️ 正在下载」
    "video_brief": "🔍 正在分析视频", "video_edit": "🎬 正在剪辑",
    "video_find": "🔍 正在找片段", "subtitle_stack": "🖼️ 正在做字幕图", "web_list": "📋 正在抓列表"}


def job_progress(p: dict) -> dict:
    """后台任务报的进度 → 页面上那一步的圆环和小字：{pct, text}。下载给字节数，分析给百分比和在做哪一段。"""
    if "got" in p:
        got, total = int(p.get("got") or 0), int(p.get("total") or 0)
        size = f"{library.size_text(got)} / {library.size_text(total)}" if total else library.size_text(got)
        pct = min(100, got * 100 // total) if total else None
        return {"pct": pct, "text": " · ".join(x for x in (size, left(p.get("eta"))) if x)}
    pct = p.get("pct")
    stage = str(p.get("stage") or "")
    return {"pct": max(0, min(100, int(pct))) if isinstance(pct, int | float) else None,
            "text": " · ".join(x for x in (f"正在{stage}" if stage else "", left(p.get("eta"))) if x)}


class JobControl:
    """LiveRunner 的一部分（mixin）：后台任务：子进程、进度、完成通知、等待、停止"""

    def _jobs_of(self, worker: Worker) -> list[Job]:
        with self._lock:
            return [j for j in worker.jobs.values() if j.status == "running"]

    def _freeze(self, worker: Worker, on: bool) -> None:
        """你接手操作（on）/ 交还：这个帮手在画面上按键、点鼠标的后台活（玩游戏）整组暂停 / 接着跑，
        不跟你抢键盘鼠标。下载、分析这类不碰画面的照常跑。"""
        with self._lock:
            jobs = [j for j in worker.jobs.values() if j.status == "running" and j.on_screen and j.paused != on]
        for j in jobs:
            if not j.pid:  # 本进程里的线程（打牌）：只立个标记，它每次歇一下时看到就停着等
                j.paused = on
                continue
            with suppress(ProcessLookupError, PermissionError, AttributeError):
                os.killpg(j.pid, signal.SIGSTOP if on else signal.SIGCONT)
                j.paused = on

    def work_lines(self) -> tuple[str, ...]:
        """正在做、还没做完的事，一行一件：聊天时分得清哪件事还在做（同一件事以前做过，结果是那次的，不是这次的）。"""
        with self._lock:  # 还没认定是干活的那件（正在想这句怎么回，聊天就是在回它）不算：不然模型以为它已经在跑
            runs = [w.run for w in self._busy() if w.run is not None and (w.run.task or w.run.steps)]
        return tuple(f"「{r.objective or r.text}」（做到第 {len(r.steps)} 步，还没做完）" for r in runs)

    def job_lines(self) -> tuple[str, ...]:
        """所有帮手手上还在跑的后台任务（下载、分析、抓列表），一行一个。"""
        with self._lock:
            jobs = [j for w in self._workers.values() for j in w.jobs.values() if j.status == "running"]
        return tuple(j.progress() for j in jobs)

    def _media_job(self, run: Run, d, tool: str, title: str, short: str, cmd: list[str], told, waits: str, child=None,
                   kind: str | None = "video", prefix: str = "video") -> str:
        """视频帮手的后台任务（下载、分析）：子进程跑，进度写到那一步上，做完把结果整理成一段发完成通知。"""
        if busy := self._running_jobs():
            return f"{tool} 失败：{busy[0].id} 还在跑，用 wait_agent 等它，或者先 job_kill"
        with self._lock:  # 这个帮手是在做视频：帮手栏上换成视频的图标；它没有画面，接手的虚拟屏上的旧画面不给它
            me = self._w
            if kind:
                me.kind, me.icon = kind, self._icons.get(kind, me.icon)
            me.shows, me.frame = False, None
            run.live = False
            capture, run.capture = run.capture, None
            if me.auto_short:
                me.short = short_of(short)
            self.version += 1
        if capture is not None:  # 后台任务没有画面可看：接手留着的屏时已经开始的录像不留
            capture.discard()
            capture.close()
        step = self._begin(run, title, d.think)
        step.doing = "等待中"  # 在等后台做完，自己没在动手
        step.verb, step.subject = JOB_VERBS.get(tool, ""), short
        self._status(run)  # 聊天软件里那条状态消息也改成「等待中」
        # 一开始就算「在跑的后台任务」：页面转圈，不等第一个进度数字（不然先画成打勾的一步、再变成圆环，闪一下）
        step.progress = {"pct": None, "text": "", "step": True}
        self._job_seq += 1
        job = Job(f"{prefix}{self._job_seq}", title, step)

        def work() -> None:
            status = "failed"
            try:
                job.result = (child or self._media_child)(job, tool, cmd, told)
                status = "stopped" if job.stop.is_set() else "failed" if job.result.startswith(f"{tool} 失败") else "done"
            except Exception as e:  # noqa: BLE001 —— 后台线程：出错也要发完成通知
                traceback.print_exc()
                job.result = f"{tool} 失败：{e}"
            finally:
                word = {"done": "做好了", "failed": "没做成", "stopped": "停掉了"}.get(status, status)
                with self._lock:
                    job.status = status
                    self._notices.append(f"{job.id}（{job.title}）{word}：{job.result}")
                    self.version += 1

        job.thread = threading.Thread(target=self._bound(self._w, work), daemon=True, name=job.id)
        with self._lock:
            self._jobs[job.id] = job
        job.thread.start()
        return f"已在后台开始：任务 {job.id}，{job.title}。程序会等它做完再叫你（{waits}）"

    def _media_child(self, job: Job, tool: str, cmd: list[str], told, extra: dict | None = None) -> str:
        """后台线程里：开子进程，进度（step）写到那一步上，结束时 done → told(done)，error → 失败原因。
        extra：再加给子进程的环境变量（自动剪辑：设置里的模型）。"""
        env = parse_service.env_for(self.parse_file) if self.parse_file else None  # 解析地址列表 + 读网页标题的小程序
        if extra:
            env = {**(env or os.environ), **extra}
        proc = subprocess.Popen([sys.executable, *cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                bufsize=1, start_new_session=True, env=env)
        done, error, blocked, last = None, "", False, ""
        try:
            for line in proc.stdout:
                if job.stop.is_set():
                    break
                if not line.startswith(GAME_EVENT):
                    last = line.strip() or last
                    continue
                try:
                    ev = json.loads(line[len(GAME_EVENT):])
                except ValueError:
                    continue
                if ev.get("step"):
                    job.step.think = str(ev["step"])[:200]
                    if (job.step.progress or {}).get("step"):  # 还没有真进度：小字先写它在做什么（正在找视频）
                        job.step.progress = {"pct": None, "text": job.step.think, "step": True}
                    self._touch()
                elif ev.get("progress"):
                    job.step.progress = job_progress(ev["progress"])
                    self._touch()
                elif "heard" in ev:  # 视频分析：台词先转好了，交给 told 提前做的事（按台词核对说话人）
                    if callable(early := getattr(told, "heard", None)):
                        early(ev["heard"])
                elif ev.get("error"):
                    error, blocked = str(ev["error"]), bool(ev.get("blocked"))
                elif ev.get("done"):
                    done = ev["done"]
        finally:
            if proc.poll() is None:
                # 正在退出的子进程：macOS 对它的进程组发信号会回 EPERM（Operation not permitted），已经在退就不用管
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGTERM) if hasattr(os, "killpg") else proc.terminate()
            proc.wait(10)
        if job.stop.is_set():
            return "停掉了"
        if done is None:
            tail = "。照实告诉用户下不了和原因，不要找别的网站或办法绕过" if blocked else ""
            return f"{tool} 失败：{error or last or '没有输出'}{tail}"
        return told(done)

    def _running_jobs(self) -> list[Job]:
        with self._lock:
            return [j for j in self._jobs.values() if j.status == "running"]

    def _plan_or_wait(self, run: Run, building, variables, done, seen, operations, steers, driver, viewed,
                      fresh, thoughts, new_words, jobs, zooms: int = 0):
        """问模型下一步。后台任务（游戏）还在跑时这一步没想出来，不能把整件事判失败、连游戏一起停掉：当成接着等。"""
        self._hold(run)
        down: float | None = None  # 模型服务从什么时候起答不了
        while True:
            try:
                d = self._ask_plan(run, building, variables, done, seen, operations, steers, driver, viewed,
                                   fresh, thoughts, new_words, jobs, zooms)
            except LiveModelDown:
                if self._running_jobs():
                    return planner.Decision("后台任务还在跑，接着等", "wait_agent", {})
                down = self._model_down(run, down)
                continue
            except LiveError:
                if not self._running_jobs():
                    raise
                return planner.Decision("后台任务还在跑，接着等", "wait_agent", {})
            if down is not None:
                self._model_back(run)
            return d

    def _model_down(self, run: Run, since: float | None) -> float:
        """模型服务暂时答不了：链上放一步「等模型服务恢复」，隔 MODEL_RETRY 秒再问；等满 MODEL_WAIT 还不行才算这件事失败。"""
        now = time.monotonic()
        if since is None:
            step = self._begin(run, "等模型服务恢复", "模型服务正忙或者在重启，等它好了我接着做")
            step.doing = "等待中"
            since = now
        elif now - since > MODEL_WAIT:
            raise LiveError(f"模型服务 {round(MODEL_WAIT / 60)} 分钟都没恢复", "看看放模型的那台电脑怎么了，好了再叫我。")
        self._phase(run, "act")
        end = time.monotonic() + MODEL_RETRY
        while time.monotonic() < end:
            self._check()  # 点了停：马上停
            self._sleep(0.2)
        return since

    def _model_back(self, run: Run) -> None:
        """模型服务好了：那一步记下用时，接着想下一步。"""
        with self._lock:
            self._finish_step(run)
            if run.steps:
                run.steps[-1].doing = ""
            self.version += 1
        self._phase(run, "think")

    def _ask_plan(self, run: Run, building, variables, done, seen, operations, steers, driver, viewed,
                  fresh, thoughts, new_words, jobs, zooms: int = 0):
        hide = self._seal
        secrets = {"secrets": self._secret_lines()} if self._w.secrets else {}
        goal = {"goal": run.objective, "parts": tuple(f"{i}. {x['text']}" + ("（已做完）" if x["done"] else "")
                                                      for i, x in enumerate(run.parts, 1)),
                "parts_quiet": len(run.steps) - run.part_step} if run.objective else {}
        if run.strategies:  # 用过的策略：最后一个是现在的，换掉的带上当时的结果
            goal["tried"] = hide(tuple(x["name"] + (f"（{x['why']}）" if x["why"] else "") for x in run.strategies))
        # 同一件事又要一遍：上次的回答不给它看，免得照抄，要重新做、重新查
        earlier = tuple(h for h in self._history if not asked_again(run.text, h[0]))
        history = recent_history(hide(earlier), run.results.keep, stands_alone(run.text))
        return self._plan(run.text, building, hide(variables), hide(run.results.fold(done)), hide(seen), operations,
                          history, steers=hide(tuple(steers)), persona=self._persona, **goal,
                          note=hide("；".join(x for x in (driver.screen_note(), self._map.summary(),
                                                 run.screen_table.note() if getattr(driver, "table_rows", list)()
                                                 else run.screen_cards.note(),
                                                 day_notes([t for _, t in seen])) if x)) if seen else "",
                          viewed=hide(off_screen(viewed, seen)),
                          groups=hide(getattr(driver, "groups", dict)()) if seen else {},
                          **({"same_name": hide(twins)} if seen and (twins := same_name.on_screen(dict(seen), driver)) else {}),
                          fresh=fresh, thoughts=tuple(thoughts[-THOUGHTS:]), new_words=hide(tuple(new_words)),
                          **hide(jobs), **secrets, zooms=zooms,  # 0 也要传：不传会被当成按整件事数
                          **({"listed": hide(listed)} if seen and (listed := getattr(driver, "listed", dict)()) else {}),
                          **({"draft": run.sent_back} if run.sent_back else {}),
                          **({"source": run.source} if run.source else {}),
                          **({"unattended": True} if run.unattended else {}))

    def _quiet_job(self) -> bool:
        """有后台任务在跑，又没有新情况（完成通知、你说的话）：这时问模型，它只会说接着等。"""
        with self._lock:
            noticed = bool(self._notices)
        return bool(self._running_jobs()) and not noticed and self._inbox.empty()

    def _job_situation(self, done: list[str]) -> dict:
        """问模型时带上的后台任务：还在跑的（进度）、刚结束的（完成通知，也记进做过的事）。没有就不带。"""
        with self._lock:
            notices, self._notices = self._notices, []
        done.extend(notices)
        jobs = tuple(j.progress() for j in self._running_jobs())
        return {k: v for k, v in (("jobs", jobs), ("notices", tuple(notices))) if v}

    def _wait_agent(self, run: Run, timeout_ms) -> str:
        """等后台任务：用户插了话、有完成通知、点了停就回来，不反复问模型（只在这个进程里看）。"""
        try:
            ms = int(timeout_ms or WAIT_MS)
        except (TypeError, ValueError):
            ms = WAIT_MS
        began = time.monotonic()
        end = began + min(max(ms, 1000), WAIT_MAX_MS) / 1000
        self._phase(run, "act")  # 页面上：后台任务那一步在做
        while time.monotonic() < end:
            self._check()
            with self._lock:
                noticed = bool(self._notices)
            if noticed:
                return "后台任务有了结果（看完成通知）"
            if not self._inbox.empty():
                return "用户说话了"
            if not self._running_jobs():
                return "没有在跑的后台任务了"
            self._sleep(0.2)
        jobs = "；".join(j.progress() for j in self._running_jobs())
        return f"等了 {round(time.monotonic() - began)} 秒，还在跑：{jobs}"

    def _job_kill(self, job_id: str) -> str:
        job = self._jobs.get(job_id.strip())
        if job is None or job.status != "running":
            return f"job_kill 失败：没有在跑的任务 {job_id}"
        job.stop.set()
        if job.thread is not None:
            job.thread.join(5)
        return f"已停掉 {job.id}（{job.title}）"

    def _stop_jobs(self) -> None:
        for job in self._running_jobs():
            job.stop.set()
            if job.thread is not None:
                job.thread.join(5)


@tool("wait_agent")
def _do_wait_agent(rt, c: Turn) -> None:
    c.done.append(rt._wait_agent(c.run, c.args.get("timeout_ms")))


@tool("job_kill")
def _do_job_kill(rt, c: Turn) -> None:
    c.done.append(rt._job_kill(str(c.args.get("job", ""))))
