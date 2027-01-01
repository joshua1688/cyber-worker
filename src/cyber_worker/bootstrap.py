"""唯一装配入口：CLI 和 studio 都从这里拿到组装好的对象，别处不要自己 new 依赖。"""

from __future__ import annotations

import logging
import os
import sys
import threading
from collections.abc import Callable
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from cyber_worker.adapters.loader import load_packs
from cyber_worker.adapters.monitors import ScreenWatch
from cyber_worker.adapters.screen_adapter import ScreenAdapter
from cyber_worker.automation.executor import Executor
from cyber_worker.automation.io.android.screen import DeviceRoutedIO
from cyber_worker.automation.io.base import ActivityMonitor, ScreenIO
from cyber_worker.automation.io.effects import EffectsIO, NullOverlay, Overlay
from cyber_worker.automation.io.hotkeys import HotkeyManager, NullBackend
from cyber_worker.automation.io.sounds import NullSound, Sound
from cyber_worker.automation.media import headless
from cyber_worker.automation.netcap import page_more
from cyber_worker.automation.netcap.block import BlockInterceptor
from cyber_worker.automation.netcap.service import CaptureService
from cyber_worker.automation.page_paste import PageForm
from cyber_worker.automation.recorder import RecordingBuilder
from cyber_worker.automation.runner import Cancelled, Runner, RunResult, RunStatus
from cyber_worker.automation.schema import Workflow
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.automation.vision.fingerprint import PageBook
from cyber_worker.automation.vision.ocr import Ocr
from cyber_worker.automation.vision.window_watch import PolledFrames, WindowWatch
from cyber_worker.config import Config
from cyber_worker.engine.monitor import MonitorLoop
from cyber_worker.engine.ports.checkpoint import CheckpointStore
from cyber_worker.engine.ports.llm import LLM
from cyber_worker.engine.ports.memory import RecordStore
from cyber_worker.engine.ports.notify import MessageLog
from cyber_worker.engine.ports.review import ReviewQueue
from cyber_worker.engine.ports.schedule import ScheduleStore
from cyber_worker.engine.ports.transcript import TranscriptStore
from cyber_worker.engine.quiet_hours import QuietHours
from cyber_worker.infra.agents.hub import AgentHub
from cyber_worker.infra.llm import request_log, token_usage
from cyber_worker.infra.llm.build import from_config as llm_from_config
from cyber_worker.infra.llm.subscription import PROGRAMS_ENV
from cyber_worker.infra.mcp.hub import McpHub
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.chat_log import SqliteChatLog
from cyber_worker.infra.sqlite.checkpoint_store import SqliteCheckpointStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
from cyber_worker.infra.sqlite.monitor_store import SqliteMonitorStore
from cyber_worker.infra.sqlite.netcap_store import SqliteExchangeStore
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue
from cyber_worker.infra.sqlite.schedule_store import SqliteScheduleStore
from cyber_worker.infra.sqlite.transcript_store import SqliteTranscriptStore

# 录制监听：阻塞到 stop 被置位，期间把真实输入喂给 builder
Listen = Callable[[RecordingBuilder, threading.Event], None]
# 等用户下一次真实点击，返回系统输入坐标；超时 None（「点一下目标窗口」用）
WaitClick = Callable[[float], "tuple[float, float] | None"]


@dataclass
class App:
    config: Config
    io: ScreenIO
    activity: ActivityMonitor
    storage: ScreenshotStorage
    audit: SqliteAuditStore
    runner: Runner
    executor: Executor
    listen: Listen
    wait_click: WaitClick
    # 全局快捷键（录制开关、急停）；默认不真的注册，build() 换成平台实现
    hotkeys: HotkeyManager = field(default_factory=lambda: HotkeyManager(NullBackend()))
    # 设置里改了快捷键写回哪个文件；None = 只改内存
    config_path: Path | None = None
    # 执行特效（runner 用的 io 外面那层）；设置里的开关改它的 enabled。None = 没有特效（测试）
    effects: EffectsIO | None = None
    # 监控：后台盯着各应用的新内容（studio 启动时开始转）。None = 没有监控（测试）
    monitor: MonitorLoop | None = None
    # 模型（按 config.toml 的 [llm]，用到时才连）。None = 没有（测试）
    llm: LLM | None = None
    # 直播：建虚拟屏 + 被操作的程序。None = 这个平台还不支持（Windows、测试）
    live: Callable[[], tuple] | None = None
    live_agent: Callable[[], tuple] | None = None  # 模型操作程序用的虚拟屏 + 程序
    sweep_leftovers: Callable[[], list[str]] | None = None  # 工作室启动时：上次助手开了没关掉的程序补关
    # 待审队列、记忆、经验（state.db）。None = 测试里没给，用的地方自己退回内存或文件
    review: ReviewQueue | None = None
    schedule: ScheduleStore | None = None  # 定时任务（engine/schedule.Scheduler 在 studio 里跑）
    chat_log: MessageLog | None = None  # 消息账：聊天软件里收发的消息（引用回复顺着找源头）
    checkpoints: CheckpointStore | None = None  # 正在做的事做到哪了：重启后接着做
    transcript: TranscriptStore | None = None  # 聊天记录：助手窗里的每一条，清空才删
    persona_store: RecordStore | None = None  # 人格（一条 JSON：个性、名字、兴趣、雷区……；人格页和助手都改它）
    daily_store: RecordStore | None = None  # 每日小任务：今天的三个、最近出过哪些
    growth_store: RecordStore | None = None  # 做成一件事记修为的账本（当天给了多少、做了几次）和等页面领的几笔
    next_prompt_store: RecordStore | None = None  # 哪些常做的事已经提过定时（只提一次）
    memory_store: RecordStore | None = None
    lesson_store: RecordStore | None = None
    class_store: RecordStore | None = None  # 没见过的程序问模型属于哪一类，存下来
    proposal_store: RecordStore | None = None  # 好几个同类程序都学到的经验：提议升级到大类，等用户点头
    thing_store: RecordStore | None = None  # 打游戏时认出来的「画面上的东西」（engine/things.py）
    rule_store: RecordStore | None = None  # 每个游戏的规则本（engine/rulebook.py）
    meme_store: RecordStore | None = None  # 学来的梗（engine/voice/memes.MemeBook）
    update_store: RecordStore | None = None  # 哪个新版本已经在聊天里说过（同一个只说一次）
    wingman_store: RecordStore | None = None  # 代聊的人（engine/wingman.WingmanBook）
    netcap: CaptureService | None = None  # 抓包（automation/netcap）；工作室启动时起代理
    mcp: McpHub | None = None  # 接上的 MCP 服务器（infra/mcp/hub.McpHub）；工作室启动时去连
    agents: AgentHub | None = None  # 能派活的智能体（infra/agents/hub.AgentHub）
    choice_store: RecordStore | None = None  # 选择题每种情况最近选了什么（engine/choice.Habits）：连着几次一样就记成偏好
    page_form: PageForm | None = None  # 反馈问题时替用户贴截图。None = 这个平台还不支持（Windows、测试）

    quiet: QuietHours = None  # type: ignore[assignment]  # 夜间免打扰：现在能不能出声

    def __post_init__(self) -> None:
        if self.quiet is None:
            self.quiet = QuietHours(lambda: self.config.studio)

    def chime(self, kind: str) -> None:
        """响一声提示音；免打扰时不响。"""
        if not self.quiet.active():
            self.io.chime(kind)

    @property
    def user_data(self) -> Path:
        return self.config.paths.user_data

    @property
    def platforms_dir(self) -> Path:
        return self.user_data / "platforms"

    def platforms(self) -> dict[str, ScreenAdapter]:
        """所有应用（平台包），每个都是一个 PlatformPort：决策层通过它说「评论『哈哈』」，不碰工作流。"""
        return {name: ScreenAdapter(pack, self._run_for(name)) for name, pack in load_packs(self.platforms_dir).items()}

    def platform(self, name: str) -> ScreenAdapter:
        packs = self.platforms()
        if name not in packs:
            raise KeyError(f"没有应用「{name}」：先在 studio 里录一个它的工作流")
        return packs[name]

    def _run_for(self, platform: str):
        """跑一个工作流：和 studio 的「执行」一样进执行器排队（等你停手、急停照样管用），等它跑完。
        只读不动的工作流（只有「监控」步骤）直接跑：它不碰鼠标键盘，你用着电脑也能读。
        idle：开始前等你停手几秒（None = 设置里的「空闲多久后继续」）；on_wait(还要等几秒)，开始时报 0。"""
        def run(workflow: Workflow, variables: dict[str, str], dry_run: bool, idle: float | None = None,
                on_wait: Callable[[float], None] | None = None) -> RunResult:
            pages = PageBook.load(workflow.pages_path) if workflow.pages_path else None

            def job(gate=None) -> RunResult:
                if on_wait:
                    on_wait(0)
                return self.runner.run(workflow, pages=pages, variables=variables, dry_run=dry_run, gate=gate,
                                       platform=platform)

            if workflow.read_only:  # 只截图读字、不碰鼠标键盘：不用排队等你停手
                return job()
            fut = self.executor.submit(job, resume_after_idle_sec=idle, on_wait=on_wait)
            try:
                return fut.result()
            except (Cancelled, CancelledError):
                return RunResult("", RunStatus.CANCELLED, 0, "急停")
        return run

    def prune_audit(self, today: date) -> int:
        """删掉保留期（[audit] keep_days）以前的审计记录和截图，返回删了几条记录。"""
        keep = self.config.audit.keep_days
        self.storage.cleanup(today=today, keep_days=keep)
        return self.audit.delete_before(today - timedelta(days=keep))


log = logging.getLogger(__name__)


def _window_frames(io: ScreenIO):
    """监控按区域订阅用的窗口画面：macOS 用系统推流（画面不动不发帧），开不起来或别的平台就定时截窗口自己的画面。"""
    def open_frames(geo, on_frame):
        if sys.platform == "darwin" and geo.handle:
            try:
                from cyber_worker.automation.io.mac_window_frames import WindowFrames
                frames = WindowFrames(geo.handle, (geo.width, geo.height), geo.scale, on_frame)
                if frames.start():
                    return frames
            except Exception:
                log.warning("window stream failed, polling instead", exc_info=True)
        return PolledFrames(lambda: io.capture(geo), on_frame)
    return open_frames


def _platform_io() -> ScreenIO:
    if sys.platform == "darwin":
        from cyber_worker.automation.io.macos import MacScreenIO

        return MacScreenIO()
    if sys.platform == "win32":
        from cyber_worker.automation.io.windows import WinScreenIO

        return WinScreenIO()
    raise RuntimeError(f"屏幕操作只支持 macOS 和 Windows（当前：{sys.platform}）")


def _platform_page_form() -> PageForm | None:
    if sys.platform != "darwin":
        return None
    from cyber_worker.automation.io.mac.page_form import MacPageForm

    return MacPageForm()


def _platform_overlay() -> Overlay:
    if sys.platform == "win32":
        from cyber_worker.automation.io.win_overlay import WinOverlay

        return WinOverlay()
    if sys.platform == "darwin":
        from cyber_worker.automation.io.mac_overlay import MacOverlay

        return MacOverlay()
    return NullOverlay()


def _platform_sound() -> Sound:
    if sys.platform == "win32":
        from cyber_worker.automation.io.win_sound import WinSound

        return WinSound()
    if sys.platform == "darwin":
        from cyber_worker.automation.io.mac_sound import MacSound

        return MacSound()
    return NullSound()


def _sweeper(user_data: Path):
    """助手开过的程序记账（user_data/live_opened.json），工作室启动时补关上次没关掉的。"""
    if sys.platform == "darwin":
        from cyber_worker.automation.io import mac_live

        mac_live.keep_ledger(user_data / "live_opened.json")
        return mac_live.sweep_leftovers
    return None


_DETECTORS: dict = {}


def _detector(path: Path):
    """检测模型只加载一次（每个帮手、每块虚拟屏共用）。"""
    from cyber_worker.automation.vision.controls import ControlDetector
    return _DETECTORS.setdefault(str(path), ControlDetector(path))


def _platform_agent(io, ocr=None, models: Path | None = None):
    if sys.platform == "darwin":
        def make():
            from cyber_worker.automation.io.mac_live import MacApp, MacVirtualDisplay, capture_on

            display = MacVirtualDisplay()
            app = MacApp(capture_on(display, io.capture))
            # 画面变化（像素那一路）来自这块虚拟屏的画面流；认字用来说「哪块变成了什么」
            app.attach_changes(display.changes, display.crop, display.frame, ocr.read if ocr is not None else None)
            if models is not None:  # 读不到控件的程序：在截图上找能点的东西（模型文件不在就不找）
                app.use_detector(_detector(models / "controls" / "det.onnx"))
            return display, app

        return make
    return None


def _platform_live(io):
    if sys.platform == "darwin":
        def make():
            from cyber_worker.automation.io.mac_live import MacCalculator, MacVirtualDisplay  # 只在用到时才加载私有接口

            return MacVirtualDisplay(), MacCalculator(io.capture)

        return make
    return None


def _move_old_memory(path: Path, store: RecordStore) -> None:
    """以前的记忆存在 memory.json：搬进 state.db 一次，旧文件改名留着。"""
    if not path.exists():
        return
    from cyber_worker.engine.memory import JsonFileStore

    old = JsonFileStore(path).load()
    if old and not store.load():
        store.save(old)
    path.rename(path.with_suffix(".json.moved"))


def build(config_path: str | Path = "config.toml") -> App:
    from cyber_worker.automation.io.hotkeys import platform_backend
    from cyber_worker.automation.io.pynput_input import InputActivityMonitor, wait_for_click
    from cyber_worker.automation.recorder import listen

    config = Config.load(config_path)
    data = config.paths.user_data
    io = DeviceRoutedIO(_platform_io())  # 接着的手机 / 平板上的窗口从设备截图
    from cyber_worker.automation.io.sounds import TeeSound
    quiet = QuietHours(lambda: config.studio)
    effects = EffectsIO(io, _platform_overlay(), sound=TeeSound(_platform_sound(), silent=quiet.active),
                        enabled=config.executor.show_effects, sound_enabled=config.executor.play_sounds)
    storage = ScreenshotStorage(data / "screenshots")
    ocr = Ocr()  # 执行时按文字找、自动运行看名字那一行，共用一个（模型只加载一次）
    conn = connect(data / "state.db")
    audit = SqliteAuditStore(conn)
    executor = Executor(
        InputActivityMonitor(),
        pause_on_user_input=config.executor.pause_on_user_input,
        resume_after_idle_sec=config.executor.resume_after_idle_sec,
    )
    app = App(
        config=config,
        io=io,
        activity=executor.activity,
        storage=storage,
        audit=audit,
        runner=Runner(effects, storage, audit, ocr=ocr),  # 只有执行经过特效层；录制、截图直接用 io
        executor=executor,
        listen=lambda builder, stop: listen(builder, stop, io.input_to_points,
                                            locate=io.window_geometry_at, foreground=io.foreground,
                                            ime=io.ime_active, held=io.held_modifiers),
        wait_click=wait_for_click,
        hotkeys=HotkeyManager(platform_backend()),
        config_path=Path(config_path),
        effects=effects,
        quiet=quiet,
        llm=llm_from_config(config.llm, Path(config_path).parent / ".env"),
        live=_platform_live(io),
        live_agent=_platform_agent(io, ocr, data / "models"),
        sweep_leftovers=_sweeper(config.paths.user_data),
    )
    app.runner.llm = lambda: app.llm  # 设置里换了模型，下一次就用新的
    request_log.write_to(config.paths.user_data / "logs" / "llm_requests.jsonl" if config.studio.debug_mode else None)
    token_usage.write_to(config.paths.user_data / "state.db")
    # 读的工作流和「执行」一样进执行器排队（等你不用电脑才动鼠标）；信号只截图，用不经过特效层的 io
    watch = ScreenWatch(app.platforms_dir, io,
                        lambda platform, workflow, inputs, dry, idle, on_wait: app._run_for(platform)(
                            workflow, inputs, dry, idle, on_wait),
                        data / "monitor_signals", idle_remaining=app.executor.idle_remaining, ocr=ocr,
                        window_watch=WindowWatch(_window_frames(io)))
    app.monitor = MonitorLoop(watch, SqliteMonitorStore(conn))
    app.page_form = _platform_page_form()
    app.review = SqliteReviewQueue(conn)
    app.schedule = SqliteScheduleStore(conn)
    app.chat_log = SqliteChatLog(conn)
    app.transcript = SqliteTranscriptStore(conn)
    app.checkpoints = SqliteCheckpointStore(conn)
    app.memory_store = SqliteRecordStore(conn, "memory")
    app.persona_store = SqliteRecordStore(conn, "persona")
    app.daily_store = SqliteRecordStore(conn, "daily")
    app.growth_store = SqliteRecordStore(conn, "growth")
    app.next_prompt_store = SqliteRecordStore(conn, "next_prompt")
    app.lesson_store = SqliteRecordStore(conn, "lesson")
    app.class_store = SqliteRecordStore(conn, "app_class")
    app.proposal_store = SqliteRecordStore(conn, "lesson_proposal")
    app.thing_store = SqliteRecordStore(conn, "thing")
    app.rule_store = SqliteRecordStore(conn, "rules")
    app.choice_store = SqliteRecordStore(conn, "choice")
    app.wingman_store = SqliteRecordStore(conn, "wingman")
    app.meme_store = SqliteRecordStore(conn, "meme")
    app.update_store = SqliteRecordStore(conn, "update")
    from cyber_worker.engine import mcp_labels
    app.mcp = McpHub(data / "mcp.json", data / "mcp" / "logs",  # 工具的中文名字用当时设置里的模型写
                     labeler=lambda server, tools: mcp_labels.label(app.llm, server, tools) if app.llm else {},
                     node_root=data / "node")
    app.agents = AgentHub(data / "agents", data / "node")
    os.environ[PROGRAMS_ENV] = str((data / "agents").resolve())  # 会员登录也用这里装的官方程序
    if config.netcap.enabled:
        nc = config.netcap
        app.netcap = CaptureService(data / "netcap", SqliteExchangeStore(data / "netcap"), keep_days=nc.keep_days,
                                    body_max=nc.body_max_mb * 1024 * 1024,
                                    passthrough={h.strip() for h in nc.passthrough.split(",") if h.strip()},
                                    interceptors=[BlockInterceptor(set(nc.block_allow.split(",")))] if nc.block else [])
        app.netcap.page_scroller = lambda url, pages, enough, stop: page_more.scroll_page(  # 外壳在 studio 启动时才编好
            url, pages, enough, stop, path=str(headless.helper(data)))
    _move_old_memory(data / "memory.json", app.memory_store)
    app.monitor.paused = config.monitor.paused
    return app
