"""执行单个工作流：校准窗口 → 逐步操作（输入/发送前校验页面）→ 每步操作后截图 → 写审计。

安全规则：
- 输入和发送之前必须核对页面指纹；没有声明 expected_page、没有 pages.yaml 一律中止；
  页面还没出现就等（最多 PAGE_WAIT 秒），等不到才中止——电脑卡一下不至于失败。
- 按图找 / 按文字找的点击：先在窗口里找目标图 / 那段字，找到才点；找不到就等（最多 timeout 秒），超时中止，
  不会退回去点录制时的旧坐标（宁可不点，也不点错）。
- 空跑时遇到「发送」步骤：截图、记为 skipped，然后结束本次运行（发送之后的步骤依赖发送后的页面状态）。
"""

from __future__ import annotations

import math
import random
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum

import numpy as np

from cyber_worker.automation import ai_step, control
from cyber_worker.automation.act import keyboard, mouse
from cyber_worker.automation.act import scroll as scroll_act
from cyber_worker.automation.anchors import learn_look
from cyber_worker.automation.audit.logger import AuditEntry, AuditSink, StepStatus
from cyber_worker.automation.io.base import CalibrationError, ScreenIO, WindowGeometry
from cyber_worker.automation.locator.icon import Located, locate_click
from cyber_worker.automation.locator.named import find_name, title_has, title_strip
from cyber_worker.automation.locator.text import closest_text, in_points, locate_text, volatile
from cyber_worker.automation.schema import (
    MAIN,
    Ai,
    Click,
    Drag,
    End,
    Hover,
    If,
    Key,
    Read,
    Repeat,
    Scroll,
    TypeText,
    Wait,
    WaitPage,
    Workflow,
    needs_page_check,
)
from cyber_worker.automation.screenshot.storage import ScreenshotStorage, read_image
from cyber_worker.automation.step_label import step_label
from cyber_worker.automation.vision.detect import frame_changed
from cyber_worker.automation.vision.fingerprint import PageBook, match_page
from cyber_worker.automation.vision.ocr import Ocr, OcrUnavailable
from cyber_worker.automation.vision.read import IMAGE, Block, read_region
from cyber_worker.engine import screen_step
from cyber_worker.engine.ports.llm import LLM, cancel_on

AI_SCROLL = 6  # AI 说滚动：一次滚这么多格，留一截重叠
AI_WAIT = 2.0
TICK = 0.1  # 长时间等待（延迟、悬停）切成这么长一段，每段之间检查急停
WINDOW_WAIT = 6.0  # 换到别的窗口时，最多等它出现这么久（秒）
SEND_IN_LOOP = "「重复」里面有「发送」，会把一样的话一遍遍发出去：把发送的那几步挪到「重复」外面"
NO_MODEL = "这一步要 AI 来做，还没有设置模型：到「设置」里填好模型，再运行一次"
LAST_LOOK = 2.0  # 滚到底了吗：没动就再等这么久（秒）看一眼，内容可能还在加载
PAGE_WAIT = 5.0  # 输入 / 发送前页面还没出现时，最多等这么久（秒）
OPEN_WAIT = 2.5  # 按名字点开以后，最多等这么久（秒）看标题变没变成它；没变就双击再等一次
OVERLAY_GONE = 6.0  # 设备上的系统浮层最多停这么久（秒）：toast 3.5 秒，粘贴提示 6 秒
STEADY_TRIES = 4
NOT_HER_CHAT = "手机上现在开着的不是和「{name}」的聊天，切回去以后接着看"
POLL = 0.3  # 等页面、等目标时多久重新截一次图
SETTLE_WAIT = 3.0  # 读之前、按键之前等窗口画面停稳最多这么久（秒）：刚打开的聊天还在加载、动画没走完


class Cancelled(Exception):
    """急停。由 Gate 抛出，runner 记审计后向上传递给执行器。"""


class UserInterrupted(Exception):
    """跑起来以后你动了鼠标或键盘（动作中、延迟里都算）：停下这次运行，不和你抢鼠标，也不会过一会儿自己接着跑。"""


class Gate:
    """执行器交给 runner 的闸门。默认实现什么都不拦。"""

    def check(self) -> None:
        """每步之前、动作和延迟里频繁调用：急停抛 Cancelled，你动了鼠标或键盘抛 UserInterrupted。"""


class RunStatus(StrEnum):
    OK = "ok"
    ABORTED = "aborted"
    FAILED = "failed"
    CANCELLED = "cancelled"
    DRY_RUN_STOPPED = "dry_run_stopped"  # 空跑走到了「发送」，正常结束


@dataclass(frozen=True)
class ReadResult:
    """一个「读取」步骤读到的东西：从上到下的段（见 vision/read）。监控拿它和上次的对齐，找出新的。"""

    step_id: str
    blocks: list[Block]
    shot: np.ndarray | None = field(default=None, repr=False, compare=False)  # 读的那张截图：要看里面的图时裁
    scale: float = 1.0


@dataclass
class RunResult:
    run_id: str
    status: RunStatus
    steps_done: int
    reason: str = ""
    reads: list[ReadResult] = field(default_factory=list)  # 每个「读取」步骤读到的，按步骤顺序
    ended: bool = False  # 停在工作流自己的「结束」步骤上，或者走完了却被网站拦着（不是哪一步做不成）
    login: bool = False  # 停下是因为要先登录


class Runner:
    def __init__(
        self,
        io: ScreenIO,
        storage: ScreenshotStorage,
        audit: AuditSink,
        *,
        rng: random.Random | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = datetime.now,
        ocr: Ocr | None = None,
        typo_prob: float = 0.02,
        llm: Callable[[], LLM | None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.io = io
        self.llm = llm  # 「AI 操作」用的模型；设置里能换，所以每次现取
        self.clock = clock
        self.typo_prob = typo_prob  # 打字时模拟手误的概率；后台输入设 0（按的是控件，没有退格可按）
        self.ocr = ocr  # 按文字找用；没有就不能跑按文字找的步骤
        self.storage = storage
        self.audit = audit
        self.rng = rng or random.Random()
        self.sleep = sleep
        self.now = now
        self.window: WindowGeometry | None = None  # 正在操作哪个窗口；没在跑、只读不动的是 None

    def run(self, workflow: Workflow, **kw) -> RunResult:
        """跑一遍工作流，参数见 _run。"""
        try:
            return self._run(workflow, **kw)
        finally:
            self.window = None

    def _run(
        self,
        workflow: Workflow,
        *,
        pages: PageBook | None = None,
        variables: dict[str, str] | None = None,
        dry_run: bool = False,
        gate: Gate | None = None,
        observer: Callable[[AuditEntry], None] | None = None,
        platform: str | None = None,
        task: str = "",
    ) -> RunResult:
        """observer 在每条审计写入后被调用（studio 用来实时推送进度）。platform：工作流所在的应用，
        task：助手在做的哪件事，都记进审计。"""
        variables = variables or {}
        gate = gate or Gate()
        run_id = uuid.uuid4().hex[:12]

        filled = {**{v: f"{{{v}}}" for v in workflow.variables}, **variables}  # 没填的变量照原样写
        labels = {s.id: step_label(s, lambda t: workflow.render_text(t, filled)) for s in workflow.steps}

        def log(step_id: str, action: str, status: StepStatus, **kw) -> None:
            entry = AuditEntry(
                run_id=run_id, at=self.now(), workflow=workflow.name, step_id=step_id,
                action=action, status=status, dry_run=dry_run, platform=platform,
                label=labels.get(step_id, ""),
                task=task, **kw,
            )
            self.audit.write(entry)
            if observer:
                observer(entry)

        if sends := control.sends_in_loop(workflow.steps):
            log(sends, "start", StepStatus.FAILED, detail=SEND_IN_LOOP)
            return RunResult(run_id, RunStatus.FAILED, 0, SEND_IN_LOOP)

        missing = workflow.missing_variables(variables)
        if missing:
            reason = f"缺少变量：{', '.join(missing)}"
            log("-", "start", StepStatus.FAILED, detail=reason)
            return RunResult(run_id, RunStatus.FAILED, 0, reason)

        # 只读不动的工作流（监控读一直开着的窗口）：只找到窗口截图，不调到前台、不改大小，你正用着电脑也不打扰
        look = self.io.locate_window if workflow.read_only else self.io.calibrate
        try:
            geo = look(workflow.window, avoid=workflow.other_titles(MAIN))
        except CalibrationError as e:
            log("-", "calibrate", StepStatus.FAILED, detail=str(e))
            return RunResult(run_id, RunStatus.FAILED, 0, str(e))

        self.window = None if workflow.read_only else geo
        current = MAIN  # 当前操作的是哪个窗口
        done = 0
        reads: list[ReadResult] = []
        targets: dict[str, object] = {}  # 目标图缓存
        finished: set[str] = set()  # 做过的步骤；放在「重复」里做多少遍都只算一步
        walk = control.Walk(workflow.steps)
        while (step := walk.next()) is not None:
            try:
                gate.check()  # 开跑前执行器已经等你停过手；跑起来以后你一动就停下，不再暂停等你
                key = step.win or MAIN
                if not isinstance(step, Wait) and key != current:
                    # 换窗口：把这一步的窗口调到前台、校准尺寸。
                    # 主窗口以外的窗口常常是上一步才打开的（比如双击会话弹出的聊天窗口），给它一点时间出现
                    geo = (look(workflow.window_for(key), avoid=workflow.other_titles(key)) if workflow.read_only
                           else self._calibrate(workflow.window_for(key), gate, wait=0 if key == MAIN else WINDOW_WAIT,
                                                avoid=workflow.other_titles(key)))
                    self.window = None if workflow.read_only else geo
                    current = key

                if isinstance(step, If):  # 判断：看这一屏（或框的那块）上有没有那段字，走一边、跳过另一边
                    took, shot_path, detail = self._judge(step, geo, gate)
                    walk.branch(step, took)
                    log(step.id, step.action, StepStatus.OK, screenshot=shot_path, detail=detail)
                    finished.add(step.id)
                    done = len(finished)
                    continue
                if isinstance(step, Repeat):  # 重复：每一遍开头看该不该停
                    stop, reason, shot_path, detail = self._again(step, walk, geo, gate)
                    log(step.id, step.action, StepStatus.ABORTED if reason else StepStatus.OK, screenshot=shot_path,
                        detail=reason or detail)
                    if reason:
                        return RunResult(run_id, RunStatus.ABORTED, done, reason, reads=reads)
                    if stop:
                        walk.leave()
                        finished.add(step.id)
                        done = len(finished)
                    continue
                if isinstance(step, Ai):
                    window = workflow.window_for(step.win)
                    out = self._let_ai(step, workflow.render_text(step.goal, variables),
                                       workflow.render_text(step.done_text, variables), window.app, geo, gate, log)
                    shot_path = None if out.shot is None else str(
                        self.storage.save(out.shot, at=self.now(), step_id=step.id, action=step.action))
                    log(step.id, step.action, StepStatus.OK if out.ok else StepStatus.ABORTED, screenshot=shot_path,
                        detail=out.said)
                    if not out.ok:
                        return RunResult(run_id, RunStatus.ABORTED, done, out.said, reads=reads)
                    finished.add(step.id)
                    done = len(finished)
                    continue
                if isinstance(step, End):  # 结束：到这里就停，写明原因
                    reason = step.reason or ("工作流在这里结束" if not step.bad else "工作流在这里停下")
                    log(step.id, step.action, StepStatus.FAILED if step.bad else StepStatus.OK, detail=reason)
                    return RunResult(run_id, RunStatus.FAILED if step.bad else RunStatus.OK, done, reason, reads=reads,
                                     ended=True, login=step.bad and step.login)

                if isinstance(step, TypeText) and step.typed_with_ime:
                    reason = (f"{step.id} 是开着中文输入法录的，录到的只是按键「{step.text}」，"
                              "请先把它改成实际要输入的文字")
                    log(step.id, step.action, StepStatus.ABORTED, detail=reason)
                    return RunResult(run_id, RunStatus.ABORTED, done, reason)

                if isinstance(step, WaitPage):
                    ok, reason, shot_path, page_score, waited = self._wait_page(
                        step.id, step.page, geo, pages, gate, step.timeout)
                    status = StepStatus.OK if ok else StepStatus.ABORTED
                    detail = ((f"页面「{step.page}」出现了" + (f"（等了 {waited:.1f} 秒）" if waited else "")
                               + (f"，{reason}" if reason else "")) if ok else reason)
                    log(step.id, step.action, status, screenshot=shot_path, expected_page=step.page,
                        page_score=page_score, detail=detail)
                    if not ok:
                        return RunResult(run_id, RunStatus.ABORTED, done, reason)
                    finished.add(step.id)
                    done = len(finished)
                    continue

                page_note = ""
                if needs_page_check(step):
                    ok, reason, shot_path, page_score, _ = self._wait_page(
                        step.id, step.expected_page, geo, pages, gate, PAGE_WAIT)
                    if not ok:
                        log(step.id, step.action, StepStatus.ABORTED, screenshot=shot_path,
                            expected_page=step.expected_page, page_score=page_score, detail=reason)
                        return RunResult(run_id, RunStatus.ABORTED, done, reason)
                    page_note = reason
                else:
                    page_score = None

                if isinstance(step, Read):  # 只看不动：空跑照样读
                    if self.ocr is None:
                        raise OcrUnavailable("没有配置文字识别，不能读取")
                    if step.find:  # 盯谁：先按名字点开它（正开着的就是它就不点）
                        name = workflow.render_text(step.find, variables)
                        reason, shot_path = self._open_by_name(step, name, geo, gate)
                        if reason:
                            log(step.id, step.action, StepStatus.ABORTED, screenshot=shot_path, detail=reason)
                            return RunResult(run_id, RunStatus.ABORTED, done, reason)
                    if geo.device:
                        shot, blocks = self._steady_read(step, geo, gate)
                        if step.find and not self._titled(step, name, geo, shot):  # 读的几秒里切走了
                            reason = NOT_HER_CHAT.format(name=name)
                            log(step.id, step.action, StepStatus.ABORTED, detail=reason)
                            return RunResult(run_id, RunStatus.ABORTED, done, reason)
                    else:
                        shot = self._settled(geo, gate, (step.x, step.y, step.w, step.h))  # 聊天还在加载就读，会读到半截
                        blocks = self._blocks(step, geo, shot)
                    self._keep(reads, ReadResult(step.id, blocks, shot, geo.scale), bool(walk.loops))
                    said = sum(b.who is not None for b in blocks)
                    if said:  # 谁说了什么
                        detail = f"读到 {said} 条消息"
                    else:
                        images = sum(b.text.count(IMAGE) for b in blocks)
                        texts = sum(b.kind == "text" for b in blocks)
                        detail = f"读到 {texts} 段字" + (f"、{images} 张图" if images else "")
                    path = str(self.storage.save(shot, at=self.now(), step_id=step.id, action=step.action))
                    log(step.id, step.action, StepStatus.OK, screenshot=path, expected_page=step.expected_page,
                        page_score=page_score, detail="，".join(x for x in (detail, page_note) if x))
                    finished.add(step.id)
                    done = len(finished)
                    continue

                # 按图找：先找到目标再说（空跑也找，提前发现「找不到」）
                where: Located | None = None
                before = None  # 动作之前的画面：这一步把窗口关掉（点「关闭」、按 Esc）时，拿它当证据
                if isinstance(step, (Click, Hover)) and step.finds_target:
                    where, shot_path, before = self._find_target(step, geo, workflow, gate, targets)
                    if not where.found:
                        reason = (f"{step.id} 没找到要点的目标（等了 {step.target.timeout:g} 秒，"
                                  f"最像的地方得分 {where.score:.2f}）")
                        log(step.id, step.action, StepStatus.ABORTED, screenshot=shot_path,
                            expected_page=step.expected_page, page_score=page_score, detail=reason)
                        return RunResult(run_id, RunStatus.ABORTED, done, reason)
                elif isinstance(step, (Click, Hover)) and step.finds_text:
                    text = workflow.render_text(step.text_target.text, variables)
                    where, shot_path, before = self._find_text(step, text, geo, gate)
                    if not where.found:
                        seen = f"画面里最像的是「{where.closest}」" if where.closest else "画面里没认出相近的字"
                        reason = (f"{step.id} 没找到文字「{text}」（等了 {step.text_target.timeout:g} 秒，{seen}）")
                        log(step.id, step.action, StepStatus.ABORTED, screenshot=shot_path,
                            expected_page=step.expected_page, page_score=page_score, detail=reason)
                        return RunResult(run_id, RunStatus.ABORTED, done, reason)

                if dry_run and getattr(step, "sends", False):
                    shot = self.storage.save(self.io.capture(geo), at=self.now(),
                                             step_id=step.id, action="dry_run")
                    log(step.id, step.action, StepStatus.SKIPPED, screenshot=str(shot),
                        expected_page=step.expected_page, page_score=page_score,
                        detail="空跑：跳过发送")
                    return RunResult(run_id, RunStatus.DRY_RUN_STOPPED, done, reads=reads)

                if isinstance(step, Key) and step.expected_page is None:
                    self._settled(geo, gate)  # 没设页面的按键：等窗口停稳再按（替代以前的「等待页面」）
                if before is None and isinstance(step, (Click, Drag, Key)):
                    before = self._before_shot(geo)
                self._perform(step, geo, workflow, variables, gate, where)
                if isinstance(step, Wait):
                    log(step.id, step.action, StepStatus.OK)
                else:
                    self.sleep(step.delay_after)
                    shot = self._after_shot(geo, step)
                    found = ""
                    if where is not None:
                        found = _found_words(where, text) if step.finds_text else _found_text(where)
                    detail = "，".join(x for x in (page_note, found) if x)
                    if where is not None and step.finds_target and self._learn(workflow, step, where, before, geo.scale):
                        detail += f"，{LEARNED_NOTE}"
                    if shot is None and before is not None:
                        shot = str(self.storage.save(before, at=self.now(), step_id=step.id, action=step.action))
                        detail = "，".join(x for x in (detail, CLOSED_NOTE) if x)
                    log(step.id, step.action, StepStatus.OK, screenshot=shot,
                        expected_page=step.expected_page, page_score=page_score, detail=detail)
                finished.add(step.id)
                done = len(finished)
            except Cancelled:
                log(step.id, step.action, StepStatus.CANCELLED, detail="急停")
                raise
            except UserInterrupted:
                reason = "检测到你在用电脑，已中止当前步骤"
                log(step.id, step.action, StepStatus.ABORTED, detail=reason)
                return RunResult(run_id, RunStatus.ABORTED, done, reason)
            except OcrUnavailable as e:  # 模型没下载下来：消息本身就说了怎么办，不带异常类名
                log(step.id, step.action, StepStatus.FAILED, detail=str(e))
                return RunResult(run_id, RunStatus.FAILED, done, str(e))
            except Exception as e:  # noqa: BLE001 —— 任何异常都要留审计，不能让执行器吞掉
                log(step.id, step.action, StepStatus.FAILED, detail=f"{type(e).__name__}: {e}")
                return RunResult(run_id, RunStatus.FAILED, done, str(e))

        if finished and not dry_run and (held := self._held_up(workflow, geo)):
            last = next(s for s in reversed(workflow.steps) if s.id in finished)
            reason = f"步骤走完了，但画面上是「{held}」：{control.HELD_UP}，这次没做成"
            log(last.id, last.action, StepStatus.ABORTED, detail=reason)
            return RunResult(run_id, RunStatus.ABORTED, done, reason, reads=reads, ended=True)
        return RunResult(run_id, RunStatus.OK, done, reads=reads)

    def _held_up(self, workflow: Workflow, geo: WindowGeometry) -> str:
        """步骤都走完了再看一眼：停在「安全验证」「操作太频繁」上不能算做完。发过东西的不看：报没做成会让人再发一遍。"""
        if self.ocr is None or workflow.read_only or any(getattr(s, "sends", False) for s in workflow.steps):
            return ""
        try:
            self.ocr.load()
            return control.blocked(self.ocr.read(self.io.capture(geo)), geo.scale)
        except (OcrUnavailable, CalibrationError):  # 认不了字、窗口已经关了：没法看，照走完算
            return ""

    def _again(self, step: Repeat, walk: control.Walk, geo: WindowGeometry, gate: Gate) -> tuple[bool, str, str | None, str]:
        """「重复」的开头：再做一遍还是停。返回（停不停, 出问题的原因, 截图, 审计里的一句话）。"""
        loop = walk.loop(step, self.clock())
        if loop.end == loop.start:
            raise ValueError("「重复」里面还没有步骤：先把要重复做的步骤加进去")
        if step.until == "see" and not step.cond.text.strip():
            raise ValueError("「重复」还没写看到什么字就停")
        if step.until == "see" and self.ocr is None:
            raise OcrUnavailable("没有配置文字识别，不知道什么时候该停")
        if self.ocr is not None:
            self.ocr.load()
        shot = self._settled(geo, gate)
        boxes = self.ocr.read(shot) if self.ocr is not None else []
        n = loop.rounds
        why = ""
        if held := control.blocked(boxes, geo.scale):
            why = f"画面上出现「{held}」，先停下：你处理好以后再运行"
        stop, said = False, ""
        if step.until == "count":
            stop, said = n >= step.times, "做够次数了"
        elif step.until == "time":
            stop, said = self.clock() - loop.began >= step.minutes * 60, f"满 {step.minutes:g} 分钟了"
        elif step.until == "see":
            stop = control.holds(step.cond, boxes, geo.scale)
            said = f"{'看到' if step.cond.has else '画面上没有'}「{step.cond.text}」了"
        elif loop.shot is not None:
            read = self.ocr.read if self.ocr is not None else None
            stop, said = control.still(loop.shot, shot, read), "滚不动了"
            if stop:  # 新内容可能还在加载：等一下再看
                self._pause(LAST_LOOK, gate.check)
                shot = self._settled(geo, gate)
                stop = control.still(loop.shot, shot, read)
        if not stop and step.until in ("end", "see") and n >= step.max_times:
            if step.until == "see":
                want = f"{'出现' if step.cond.has else '消失'}「{step.cond.text}」"
                why = why or f"重复了 {n} 遍还没等到{want}，停下了：看看要找的字对不对，或者把「最多」调大"
            stop, said = True, f"做满最多 {step.max_times} 遍了"
        loop.shot = shot
        path = str(self.storage.save(shot, at=self.now(), step_id=step.id, action=step.action)) if stop or why else None
        return stop, why, path, f"{said}，一共做了 {n} 遍" if stop else f"第 {n + 1} 遍"

    def _let_ai(self, step: Ai, goal: str, done_text: str, app: str, geo: WindowGeometry, gate: Gate,
                log: Callable[..., None]) -> ai_step.Outcome:
        """「AI 操作」：模型看着窗口一步步做，点和打字走的还是这里的鼠标键盘。"""
        if not goal.strip():
            raise ValueError("这一步还没写要让 AI 做什么")
        llm = self.llm()
        if llm is None or not getattr(llm, "model", ""):
            return ai_step.Outcome(False, NO_MODEL)
        ocr = self.ocr
        if ocr is None:
            raise OcrUnavailable("没有配置文字识别，不能让 AI 操作")
        ocr.load()

        def act(move: screen_step.Move) -> None:
            gate.check()
            at = geo.to_screen(move.at[0] * geo.width, move.at[1] * geo.height) if move.at else None
            if move.do == "click" and at is not None:
                mouse.click(self.io, at, "left", self.rng, self.sleep, check=gate.check)
            elif move.do == "type":
                keyboard.type_text(self.io, move.text, self.rng, self.sleep, typo_prob=self.typo_prob, check=gate.check)
            elif move.do == "key":
                self.io.press_combo(move.key)
            elif move.do == "scroll":
                mouse.move(self.io, at or geo.to_screen(geo.width / 2, geo.height / 2), self.rng, self.sleep, check=gate.check)
                scroll_act.scroll(self.io, screen_step.SCROLL[move.to] * AI_SCROLL, self.rng, self.sleep,
                                  check=gate.check)
            else:
                self._pause(AI_WAIT, gate.check)

        def note(said: str, shot: np.ndarray) -> None:
            path = str(self.storage.save(shot, at=self.now(), step_id=step.id, action=step.action))
            log(step.id, step.action, StepStatus.OK, screenshot=path, detail=said)

        return ai_step.perform(
            goal, done_text, step.max_steps, app=app, size=(geo.width, geo.height), scale=geo.scale,
            look=lambda: self._settled(geo, gate), read=ocr.read, act=act, note=note,
            ask=lambda png, past, dead: self._think(
                lambda: screen_step.next_move(llm, png, goal, done_text, past, dead), gate))

    def _think(self, ask: Callable[[], screen_step.Move | None], gate: Gate) -> screen_step.Move | None:
        """等模型回答的时候也听着急停：按了、你动了鼠标，马上断开不等它。"""
        stop, ready = threading.Event(), threading.Event()
        got: list = []

        def work() -> None:
            try:
                with cancel_on(stop):
                    got.append((ask(), None))
            except Exception as e:  # noqa: BLE001 —— 带回这条线程再抛
                got.append((None, e))
            finally:
                ready.set()

        threading.Thread(target=work, name="ai-step", daemon=True).start()
        try:
            while not ready.wait(TICK):
                gate.check()
        except BaseException:
            stop.set()
            raise
        move, error = got[0]
        if error is not None:
            raise error
        return move

    @staticmethod
    def _keep(reads: list[ReadResult], got: ReadResult, looping: bool) -> None:
        """记下读到的。边滚边读时，和上一屏重叠的那截只记一次；往上翻读到的排在前面。"""
        mine = [k for k, r in enumerate(reads) if r.step_id == got.step_id] if looping else []
        if not mine:
            return reads.append(got)
        fresh, above = control.unseen([b for k in mine for b in reads[k].blocks], got.blocks)
        if fresh:
            reads.insert(mine[0] if above else mine[-1] + 1, replace(got, blocks=fresh))

    def _judge(self, step: If, geo: WindowGeometry, gate: Gate) -> tuple[bool, str, str]:
        """判断的条件成不成立：等窗口停稳再认字（网页还在加载就看，会看漏）。返回（成立没有, 截图, 审计里的一句话）。"""
        if not step.cond.text.strip():
            raise ValueError(f"{step.id} 这个判断还没写要看什么字")
        if self.ocr is None:
            raise OcrUnavailable("没有配置文字识别，判断不了画面上有没有字")
        self.ocr.load()
        shot = self._settled(geo, gate)
        took = control.holds(step.cond, self.ocr.read(shot), geo.scale)
        where = "那一块" if step.cond.region else "画面上"
        said = f"「{step.cond.text}」"
        seen = (f"{where}有{said}" if step.cond.has else f"{where}没有{said}") if took else \
               (f"{where}没有{said}" if step.cond.has else f"{where}有{said}")
        path = str(self.storage.save(shot, at=self.now(), step_id=step.id, action=step.action))
        return took, path, f"判断：{seen}，{'做「是」那边' if took else '做「否则」那边'}"

    def _learn(self, workflow: Workflow, step, where: Located, frame, scale: float) -> bool:
        """按图找到了、但得分偏低：自动记住目标现在的样子（见 anchors.learn_look）。
        只在确实找到（过了门槛）、窗口里只有一处像它、这一步做成了的时候学，免得把认错的东西记下来。"""
        t = step.target
        if not (where.found and where.count == 1 and where.score < LEARN_BELOW) or frame is None or workflow.path is None:
            return False
        x, y = (t.x + where.dx) * scale, (t.y + where.dy) * scale
        crop = frame[int(y):int(y + t.h * scale), int(x):int(x + t.w * scale)]
        if crop.size == 0:
            return False
        try:
            return learn_look(workflow.path, step.id, t.image, crop.copy(), scale) is not None
        except Exception:  # noqa: BLE001 —— 记不下来不影响执行
            return False

    def _before_shot(self, geo: WindowGeometry):
        """动作之前截一张（只留在内存里）；窗口已经没了就算了。"""
        try:
            return self.io.capture(geo)
        except CalibrationError:
            return None

    def _after_shot(self, geo: WindowGeometry, step) -> str | None:
        """操作后截图留证。这一步本身就可能把窗口关掉（点 ✕、最小化），截不到不算失败。"""
        try:
            return str(self.storage.save(self.io.capture(geo), at=self.now(), step_id=step.id, action=step.action))
        except CalibrationError:
            return None

    def _calibrate(self, window, gate: Gate, *, wait: float, avoid=()) -> WindowGeometry:
        """校准窗口；找不到时每 0.5 秒重试，最多等 wait 秒。
        悬停弹出的窗口（资料卡）只找位置：切前台、改尺寸都会让它消失。"""
        left = wait
        while True:
            try:
                if window.popup:
                    return self.io.locate_window(window, avoid=avoid)
                return self.io.calibrate(window, avoid=avoid)
            except CalibrationError:
                if left <= 0:
                    raise
            gate.check()
            self.sleep(0.5)
            left -= 0.5

    def _poll(self, attempt: Callable[[], bool], gate: Gate, timeout: float) -> float:
        """反复 attempt()，直到它返回 True 或超时；返回等了多久（秒）。期间急停 / 你动了照样生效。"""
        start, slept = time.monotonic(), 0.0
        while True:
            if attempt():
                return max(slept, time.monotonic() - start)
            waited = max(slept, time.monotonic() - start)
            if waited >= timeout:
                return waited
            gate.check()
            pause = min(POLL, timeout - waited)
            self.sleep(pause)
            slept += pause

    def _wait_page(self, step_id: str, page: str | None, geo: WindowGeometry, pages: PageBook | None,
                   gate: Gate, timeout: float):
        """等页面出现。返回 (是否出现, 原因, 截图路径, 得分, 等了几秒)；只保存最后一次的截图。"""
        if page is None:
            return False, "输入/发送步骤没有声明 expected_page", None, None, 0.0
        if pages is None:
            path = str(self.storage.save(self.io.capture(geo), at=self.now(), step_id=step_id, action="check"))
            return False, "工作流没有 pages.yaml，无法校验页面", path, None, 0.0
        last: dict = {}

        def attempt() -> bool:
            last["shot"] = self.io.capture(geo)
            last["m"] = match_page(pages, page, last["shot"], geo.scale)
            return last["m"].matched

        waited = self._poll(attempt, gate, timeout)
        path = str(self.storage.save(last["shot"], at=self.now(), step_id=step_id, action="check"))
        m = last["m"]
        if not m.matched:
            return (False, f"页面不符：期望 {page}，得分 {m.score:.2f}"
                    + (f"（等了 {waited:.1f} 秒还没出现）" if timeout else ""), path, m.score, waited)
        # 对上了，但锚点挪了位置（界面布局变了）：照常执行，记一笔，审计里会提醒看一眼
        note = f"{SHIFT_NOTE}（{m.shift[0]:+g}, {m.shift[1]:+g}）" if m.shift else ""
        return True, note, path, m.score, round(waited, 1) if waited >= 0.05 else 0.0

    def _find_target(self, step: Click | Hover, geo: WindowGeometry, workflow: Workflow, gate: Gate, cache: dict):
        """在窗口里找这一步的目标图；返回 (定位结果, 截图路径, 最后一次截的画面)。找不到时截图留给审计。"""
        t = step.target
        images = [t.image, *(a for a in [t.alt] if a and (workflow.base_dir / a).exists())]  # 平时的样子丢了不影响
        for image in images:
            if image not in cache:
                cache[image] = read_image(workflow.base_dir / image)
        refs = [cache[image] for image in images]
        last: dict = {}
        hovered = False

        def attempt() -> bool:
            nonlocal hovered
            last["shot"] = self.io.capture(geo)
            loc = last["loc"] = locate_click(step, refs, last["shot"], geo.scale)
            if not loc.found and loc.near and not hovered:
                # 目标图是录制时鼠标悬停在上面的样子（按钮带高亮底色），现在没悬停所以不像：
                # 先把鼠标移到最像的那一处，等它亮起来再找。还不像就照样等、照样超时中止，不会点
                hovered = True
                mouse.move(self.io, geo.to_screen(loc.x, loc.y), self.rng, self.sleep, check=gate.check)
            return loc.found

        self._poll(attempt, gate, t.timeout)
        path = None
        if not last["loc"].found:
            path = str(self.storage.save(last["shot"], at=self.now(), step_id=step.id, action="find"))
        return last["loc"], path, last["shot"]

    def _find_text(self, step: Click | Hover, text: str, geo: WindowGeometry, gate: Gate):
        """在窗口里认字、找 text；返回 (定位结果, 截图路径, 最后一次截的画面)。找不到时截图留给审计。"""
        if self.ocr is None:
            raise OcrUnavailable("没有配置文字识别，不能按文字找")
        self.ocr.load()  # 第一次要加载（可能还要下载）模型：放在等之前，不占 timeout
        last: dict = {}

        def attempt() -> bool:
            last["shot"] = self.io.capture(geo)
            last["loc"] = locate_text(step, text, last["shot"], geo.scale, self.ocr.read)
            return last["loc"].found

        self._poll(attempt, gate, step.text_target.timeout)
        path = None
        if not last["loc"].found:
            path = str(self.storage.save(last["shot"], at=self.now(), step_id=step.id, action="find"))
        return last["loc"], path, last["shot"]

    def _titled(self, step: Read, name: str, geo: WindowGeometry, shot: np.ndarray) -> bool:
        """监控区域上面那条标题里有没有这个名字。"""
        strip = title_strip((step.x, step.y, step.w, step.h))
        if strip is None:
            return False
        x, y, w, h = (int(v * geo.scale) for v in strip)
        return title_has(self.ocr.read(shot[y:y + h, x:x + w]), name)

    def _blocks(self, step: Read, geo: WindowGeometry, shot: np.ndarray) -> list[Block]:
        return read_region(shot, geo.scale, (step.x, step.y, step.w, step.h), self.ocr.read, skip=volatile,
                           read_line=getattr(self.ocr, "read_line", None))

    def _steady_read(self, step: Read, geo: WindowGeometry, gate: Gate) -> tuple[np.ndarray, list[Block]]:
        """设备上的画面：隔 OVERLAY_GONE 秒再读一次，两次读到的一样才算（debounce）。toast、粘贴提示这类系统浮层
        几秒就没了，不会被当成消息；对方正连着发的，也等她发完。一直在变就用最后一次的。"""
        shot = self.io.capture(geo)
        blocks = self._blocks(step, geo, shot)
        for _ in range(STEADY_TRIES):
            before = [(b.who, b.text) for b in blocks]
            self._pause(OVERLAY_GONE, gate.check)
            shot = self.io.capture(geo)
            blocks = self._blocks(step, geo, shot)
            if [(b.who, b.text) for b in blocks] == before:
                break
        return shot, blocks

    def _open_by_name(self, step: Read, name: str, geo: WindowGeometry, gate: Gate) -> tuple[str, str | None]:
        """读之前点开「name」：标题已经是它就不点；不然在窗口里认字找到名字点一下，等标题变成它，
        还不是就双击一次（有的列表要双击才打开）。返回 (没打开的原因, 那一刻的截图)；打开了原因是空的。"""
        strip = title_strip((step.x, step.y, step.w, step.h))

        def opened() -> tuple[bool, np.ndarray]:
            shot = self.io.capture(geo)
            return self._titled(step, name, geo, shot), shot

        ok, shot = opened()
        if ok:
            return "", None
        if geo.device:  # 用户的手机：只看，不替他切到别的聊天
            return NOT_HER_CHAT.format(name=name), str(self.storage.save(shot, at=self.now(), step_id=step.id, action="find"))
        boxes = in_points(self.ocr.read(shot), geo.scale)
        box = find_name(boxes, name)
        if box is None:
            seen = closest_text(boxes, name)
            reason = (f"{step.id} 列表里没找到「{name}」（" + (f"画面里最像的是「{seen}」" if seen else "画面里没认出相近的字")
                      + "）：把它所在的列表露出来，或者看看名字有没有写错")
            return reason, str(self.storage.save(shot, at=self.now(), step_id=step.id, action="find"))
        cx, cy = box.x + box.w / 2, box.y + box.h / 2
        for count in (1, 2):
            mouse.click(self.io, geo.to_screen(cx, cy), "left", self.rng, self.sleep, check=gate.check, count=count)
            waited = 0.0
            while waited < OPEN_WAIT:
                self._pause(TICK * 3, gate.check)
                waited += TICK * 3
                ok, shot = opened()
                if ok or strip is None:
                    return "", None
        reason = f"{step.id} 点了「{name}」，但打开的不是它（标题里没有这个名字）"
        return reason, str(self.storage.save(shot, at=self.now(), step_id=step.id, action="find"))

    def _perform(self, step, geo: WindowGeometry, workflow: Workflow, variables, gate: Gate,
                 where: Located | None = None) -> None:
        if isinstance(step, Click):
            x, y = (where.x, where.y) if where else (step.x, step.y)
            mouse.click(self.io, geo.to_screen(x, y), step.button, self.rng, self.sleep, size=_size_of(step),
                        check=gate.check, count=step.count, hold=step.hold, modifiers=step.modifiers)
        elif isinstance(step, Hover):
            x, y = (where.x, where.y) if where else (step.x, step.y)
            mouse.move(self.io, geo.to_screen(x, y), self.rng, self.sleep, check=gate.check)
            effect = getattr(self.io, "effect", None)  # 执行特效（EffectsIO）：悬停没有鼠标键盘事件，单独告诉它
            if effect is not None:
                effect("hover", seconds=step.seconds)
            self._pause(step.seconds, gate.check)  # 停住，等资料卡、菜单出来；这时你一动鼠标它就没了，只能中止
        elif isinstance(step, Drag):
            mouse.drag(self.io, geo.to_screen(step.x, step.y), geo.to_screen(step.x2, step.y2),
                       step.button, self.rng, self.sleep, duration=step.duration,
                       check=gate.check, modifiers=step.modifiers)
        elif isinstance(step, TypeText):
            text = workflow.render_text(step.text, variables)
            if step.clear_first:
                gate.check()
                self.io.clear_field()
                self.sleep(keyboard.interval(self.rng))
            keyboard.type_text(self.io, text, self.rng, self.sleep, typo_prob=self.typo_prob, check=gate.check)
        elif isinstance(step, Key):
            for i in range(step.times):
                gate.check()
                self.io.press_combo(step.combo)
                if i < step.times - 1:
                    self.sleep(self.rng.uniform(0.03, 0.07))  # 和系统按住不放时的自动重复差不多快
        elif isinstance(step, Scroll):
            if step.x is not None and step.y is not None:
                mouse.move(self.io, geo.to_screen(step.x, step.y), self.rng, self.sleep, check=gate.check)
            scroll_act.scroll(self.io, step.dy, self.rng, self.sleep, dx=step.dx, check=gate.check)
        elif isinstance(step, Wait):
            self._pause(step.seconds, gate.check)  # 延迟里你动了鼠标或键盘也停下，和动作中一样
        else:  # pragma: no cover
            raise TypeError(f"未知步骤：{step!r}")


    def _settled(self, geo: WindowGeometry, gate: Gate,
                 region: tuple[float, float, float, float] | None = None) -> np.ndarray:
        """等窗口画面停稳（region 那一块前后两次截图没变化），最多 SETTLE_WAIT 秒；返回最后一张（整个窗口）。
        停不下来（一直在播动图）也照样返回，不算失败。"""
        def part(img: np.ndarray) -> np.ndarray:
            if region is None:
                return img
            x, y, w, h = (int(v * geo.scale) for v in region)
            return img[max(0, y):y + h, max(0, x):x + w]

        shot = self.io.capture(geo)
        waited = 0.0
        while waited < SETTLE_WAIT:
            self._pause(POLL, gate.check)
            waited += POLL
            again = self.io.capture(geo)
            if part(again).shape == part(shot).shape and not frame_changed(part(shot), part(again)):
                return again
            shot = again
        return shot

    def _pause(self, seconds: float, check: Callable[[], None]) -> None:
        """等 seconds 秒，切成 TICK 一段，每段之前 check()：延迟设得再长，按急停也是马上停。"""
        n = max(1, math.ceil(seconds / TICK - 1e-9))
        for _ in range(n if seconds > 0 else 0):
            check()
            self.sleep(seconds / n)


CLOSED_NOTE = "点完窗口就关了，截图是点之前的画面"
SHIFT_NOTE = "页面锚点挪了位置"  # 页面对上了，但锚点不在录制时的地方（界面布局变了）；审计里会进「待看」
LEARN_BELOW = 0.9  # 按图找的得分低于这个（但过了门槛）：按钮样子变了一点，自动记住新样子
LEARNED_NOTE = "按钮样子变了，已自动记住新样子"


def _found_words(where: Located, text: str) -> str:
    many = f"，窗口里有 {where.count} 处，点了离录制位置最近的" if where.count > 1 else ""
    moved = "位置没变" if not where.dx and not where.dy else f"位置偏了 {where.dx:+g}, {where.dy:+g}"
    return f"按文字找到「{text}」，{moved}（置信度 {where.score:.2f}{many}）"


def _found_text(where: Located) -> str:
    if not where.dx and not where.dy:
        return f"按图找到目标，位置没变（得分 {where.score:.2f}）"
    return f"按图找到目标，位置偏了 {where.dx:+g}, {where.dy:+g}（得分 {where.score:.2f}）"


def _size_of(step) -> tuple[float, float] | None:
    """要点的那个东西多大（点）：图像目标、文字目标录下的框；固定坐标的不知道。落点在里面按人的分布散开。"""
    for t in (getattr(step, "target", None), getattr(step, "text_target", None)):
        w, h = getattr(t, "w", None), getattr(t, "h", None)
        if w and h:
            return float(w), float(h)
    return None
