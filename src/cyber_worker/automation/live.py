"""助手的任务：先找能复用的工作流，有就填上变量直接回放，没有才新建、边做边录、保存。全程在虚拟屏里，页面看直播。

工作流 = 固定的步骤 + 会变的 {变量}。存下来的步骤就是回放时真正执行的步骤，编辑器里看到的也是它们。

这里不碰任何平台接口：虚拟屏、被操作的程序由外面传进来（macOS 的实现在 io/mac_live.py），
工作流库也由外面传进来（studio/library.py）。还没接模型，所以现在只会用计算器做算术；
接上模型后，换掉「看懂指令」和「新建时怎么操作」，找工作流、录步骤、回放这条路不变。
"""

from __future__ import annotations

import queue
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext, suppress
from pathlib import Path
from typing import Any

import numpy as np

from cyber_worker.automation.agent.aside import AsideQuestions
from cyber_worker.automation.agent.background_io import BackgroundIO  # noqa: F401

# 旧的导入路径（from cyber_worker.automation.live import …）照用：这些名字已经搬进 automation/agent/
from cyber_worker.automation.agent.base import (  # noqa: F401
    VARIABLE,
    Display,
    Driver,
    Library,
    LiveBusy,
    LiveCancelled,
    LiveError,
    LiveModelDown,
    Recorded,
    Rect,
    Target,
)
from cyber_worker.automation.agent.capture import (
    CaptureMixin,
    record_title,  # noqa: F401
)

# 旧的导入路径（from cyber_worker.automation.live import …）照用：这些名字已经搬进 automation/agent/
from cyber_worker.automation.agent.checkpoint import Checkpoints, unpack
from cyber_worker.automation.agent.common import new_texts, off_screen, remember_viewed  # noqa: F401
from cyber_worker.automation.agent.guards.finish import drop_pointers, gives_nothing, left_on_screen, unseen_numbers  # noqa: F401
from cyber_worker.automation.agent.guards.progress import NO_EFFECT, Attempts, Stuck  # noqa: F401
from cyber_worker.automation.agent.guards.screen import Reread, Revisits, StaleNotes  # noqa: F401
from cyber_worker.automation.agent.guards.typing import typed_stale, typed_unseen  # noqa: F401
from cyber_worker.automation.agent.jobs import (
    JobControl,
    job_progress,  # noqa: F401
)
from cyber_worker.automation.agent.loop import (  # noqa: F401
    HISTORY,
    AgentLoop,
    goes_on,
    just_moves,
    parse_sum,
    shown_cards,
    tasky,
    with_sticker,
)
from cyber_worker.automation.agent.next_prompt import NextPrompts
from cyber_worker.automation.agent.recording import Recording  # noqa: F401
from cyber_worker.automation.agent.secrets import (
    SecretsMixin,
    seal,  # noqa: F401
)
from cyber_worker.automation.agent.state import (  # noqa: F401
    ACTIVE,
    Job,
    Run,
    Step,
    fallback_objective,
    marker,
    post_words,
    retro,
    step_progress,
)
from cyber_worker.automation.agent.tools import hover_scan, publish  # noqa: F401  hover_scan 登记工具
from cyber_worker.automation.agent.tools.app import (
    AppTools,
)
from cyber_worker.automation.agent.tools.cards import CardTools
from cyber_worker.automation.agent.tools.chat_along import ChatAlongTools
from cyber_worker.automation.agent.tools.click_look import ClickLookTools, chars_by_ocr  # noqa: F401
from cyber_worker.automation.agent.tools.desktop_shot import DesktopShotTools
from cyber_worker.automation.agent.tools.files import FileTools
from cyber_worker.automation.agent.tools.game import (
    GameTools,
)
from cyber_worker.automation.agent.tools.glance import GlanceTools
from cyber_worker.automation.agent.tools.install import InstallTools
from cyber_worker.automation.agent.tools.listen import ListenTools
from cyber_worker.automation.agent.tools.local_files import LocalFileTools
from cyber_worker.automation.agent.tools.look import (  # noqa: F401
    PROBE,
    LookTools,
    label_of,
    sure_text,
    with_verb,
)
from cyber_worker.automation.agent.tools.look_image import SIDES, behind, blocked_side, bounced, crop_box, fit_into, own_box  # noqa: F401
from cyber_worker.automation.agent.tools.mcp_call import McpTools
from cyber_worker.automation.agent.tools.media import (  # noqa: F401
    HUMAN_CHECK,
    MediaTools,
    around,
    brief_text,
    edit_card,
    name_key,
    span_said,
    video_card,
    video_row,
)
from cyber_worker.automation.agent.tools.network import NetworkTools
from cyber_worker.automation.agent.tools.places import PlaceTools
from cyber_worker.automation.agent.tools.read import (  # noqa: F401
    BLIND_CHARS,
    ReadTools,
    between,
    both_ends,
    card_progress,
    content_lines,
    entries,
    estimate,
    keep_in_order,
    merge_screen,
    read_progress,
    time_order,
)
from cyber_worker.automation.agent.tools.read_listing import ListingReadTools
from cyber_worker.automation.agent.tools.read_long import LongReadTools
from cyber_worker.automation.agent.tools.read_scroll import ScrollReadTools
from cyber_worker.automation.agent.tools.run_agent import AgentTools
from cyber_worker.automation.agent.tools.screen import (  # noqa: F401
    EDGE,
    NOT_FOUND,
    SELECTED_MARK,
    TOGGLE_OFF,
    TOGGLE_ON,
    ScreenTools,
    place,
    relocated,
    said_names,
    target_moved,
)
from cyber_worker.automation.agent.tools.screenshot import ScreenshotTools
from cyber_worker.automation.agent.tools.scroll_shot import ScrollShotTools
from cyber_worker.automation.agent.tools.see_image import SeeImageTools
from cyber_worker.automation.agent.tools.show import (  # noqa: F401
    MARK_MAX,
    MARK_MIN,
    MOMENT_R,
    ShowTools,
    reading_time,
)
from cyber_worker.automation.agent.tools.subtitle import SubtitleTools
from cyber_worker.automation.agent.tools.sweep import SweepTools
from cyber_worker.automation.agent.tools.tablet import TabletTools
from cyber_worker.automation.agent.tools.web import (  # noqa: F401
    WebTools,
    card_line,
    file_row,
    kind_word,
)
from cyber_worker.automation.agent.tools.whole import WholeTools
from cyber_worker.automation.agent.tools.workflows import (  # noqa: F401
    WORKFLOW_NAME,
    WorkflowTools,
    expected,
    same_number,
)
from cyber_worker.automation.agent.transcript import Transcript
from cyber_worker.automation.agent.updates import (
    RunUpdates,
)
from cyber_worker.automation.agent.upkeep import Upkeep
from cyber_worker.automation.agent.voice_turns import VoiceTurns
from cyber_worker.automation.verify import Verifier
from cyber_worker.automation.workers import SHORT_MAX, Worker, short_of
from cyber_worker.engine import choice, planner
from cyber_worker.engine import grit as effort
from cyber_worker.engine.chat import Hunch
from cyber_worker.engine.coordinator import Route, just_a_reply
from cyber_worker.engine.links import find_links
from cyber_worker.engine.ports.agents import AgentHost
from cyber_worker.engine.ports.llm import LLMCancelled
from cyber_worker.engine.ports.mcp import ToolServers
from cyber_worker.engine.shown import for_user
from cyber_worker.engine.voice import urgent

BACKGROUND_TRIES = 3  # 事后整理被新的事叫停，最多从头做几次
MISSES_OFF = 2  # 回放连着失败几次就先停用（circuit breaker）
MISSES_REST = 24 * 3600  # 停用满多少秒再给一次机会；点名要用的不受停用限制
SOURCES_KEPT = 50  # 记着最近多少句聊天软件发来的话从哪来
REACH_QUIET = 20 * 60  # 你这么久没说话（哪里说的都算）它才主动开口：同页面的 REACH_QUIET_MS


Tools = tuple[Display, Target]


def cv2_absdiff(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    import cv2
    return cv2.absdiff(a, b)


HANDBACK_SHOWN = "✋ 交还给助手"  # 聊天里你那一句：交还在你这边显示的样子
HANDED_BACK = "我自己操作完了，交还给你：先看一眼现在的画面，从这里接着做。我刚才在里面输入的内容你看不到，也不用问"


FINISHED_KEEP = 600.0  # 做完的帮手状态里再留多久：手机熄屏、断线一会儿再连上，也拿得到它的结果
STOP_REPLY = "好，这就停"
STOP_TYPE, STOP_LAG = 0.05, 1.0  # 叫停后先说完再停：气泡每个字打多久（同页面 linger）+ 页面拿到这句的余量（秒）


def _same_program(target: str, programs: set[str]) -> bool:
    t = target.casefold().removesuffix(".app")
    return any(t == p.casefold().removesuffix(".app") for p in programs)


class LiveRunner(LookTools, ClickLookTools, SweepTools, ListingReadTools, ScrollReadTools,
                 LongReadTools, ReadTools, PlaceTools, WebTools, MediaTools,
                 GameTools, CardTools,
                 AppTools, ShowTools, ScreenshotTools, ScrollShotTools, DesktopShotTools, ListenTools,
                 ChatAlongTools, SeeImageTools, GlanceTools, FileTools, SubtitleTools,
                 TabletTools, InstallTools, LocalFileTools,
                 WholeTools, McpTools, AgentTools, NetworkTools,
                 JobControl, CaptureMixin, SecretsMixin, ScreenTools, WorkflowTools, RunUpdates, AsideQuestions, NextPrompts,
                 Upkeep, VoiceTurns,
                 Checkpoints, Transcript, AgentLoop):
    """助手（总管）和它的帮手：一件事一个帮手，可以同时有几个在干（各用各的虚拟屏）。
    页面轮询 state() 和 frame()（都是正看着的那个帮手的），version 变了才取。"""

    def __init__(self, make: Callable[[], Tools] | None, library: Library | None = None, *,
                 sleep: Callable[[float], None] = time.sleep, cancel_error: type[Exception] = LiveCancelled,
                 agent: Callable[[], tuple[Display, Driver]] | None = None, plan: Callable | None = None,
                 judge: Callable[[str, str], str] | None = None, learn: Callable[[list[str]], None] | None = None,
                 read_text: Callable[[np.ndarray], str] | None = None,
                 tidy: Callable[[str, list[str], tuple[str, ...]], list[int] | None] | None = None,
                 lessons: Callable[[str, list[str]], None] | None = None,
                 review: Callable[..., int] | None = None,
                 chat: Callable[[str, tuple, str], str | None] | None = None, quiet: float = 8.0,
                 reach: Callable[[str, tuple, str], str | None] | None = None,
                 record: Callable[[dict], None] | None = None,
                 motion: Callable[[], bool] = lambda: False, game: Callable[[], dict | None] | None = None,
                 route: Callable[[str, list[dict], tuple], object] | None = None,
                 icons: dict[str, str] | None = None, kind_titles: dict[str, str] | None = None) -> None:
        self._route = route  # 总管：几个帮手在干活时，新说的一句交给谁、停哪个、还是另派一个（engine/coordinator）
        self._icons = icons or {}  # 帮手种类 → 帮手栏上的图标
        self._kind_titles = kind_titles or {}  # 帮手种类 → 中文名（电脑帮手）：起好简称前先显示它
        self.namer: Callable[[str, str], str] | None = None  # 任务名、目标 → ≤4 字简称（engine/short_name）
        self._game = game  # 实时游戏交给游戏智能体（cyber_worker.game，子进程）：给它的环境变量；None = 这里交不了
        self._motion = motion  # 「显示操作效果」开着：光标按规划的路线游过去，到了才按
        self._record = record  # 一件事做完，把每一步用了多久交出去存起来
        self._reach = reach  # 主动找你说一句（问候、关心）：页面看时机，这里问模型
        self._chat = chat  # 闲聊走短路：只带很短的说明问一次，是闲聊就直接回；要动手、拿不准返回 None，走完整流程
        self._quiet = quiet  # 后台整理（记忆、经验）等你这么久不说话再做，不挡你的下一句
        self._said_at = 0.0
        self._from_chat = False  # 你最近一句是在聊天软件里说的：它主动说的、顺口问的、记忆更新也发到那里
        self.said_on = "computer"  # 你最近一句在哪说的：computer / phone（手机 App）/ chat（聊天软件）
        self._reach_waiting = False  # 它主动说了一句、你还没回：不再说
        self._reaching = False  # 正在想要不要主动说：几个标签页同时来问只有一个算数
        self._read_text = read_text  # 认字：控件读不到的程序（比如微信）靠它看画面
        self.read_placed = None  # 认字带位置（字, y, 高，像素）：截长图读时记下每一条在哪（工作室给）
        self._places: dict = {}  # 程序 → 最近一次滚着读的内容各在哪（scroll_to_item 用）
        self._make = make
        self._agent_tools, self._plan = agent, plan  # 模型操作用的程序和规划（engine/planner），由外面传进来
        self._judge, self._learn = judge, learn  # 办没办成（只从办成的里学）、从用户的话里记东西
        self._tidy = tidy  # 录下的步骤哪些值得存：走错的、下次不对的不进工作流
        self._lessons = lessons  # 走过弯路的：整理成这个程序的经验，下次少犯错
        self._review = review  # 模型自己写的内容放进待审队列，用户点了才发
        self.put_off: Callable[[int], None] | None = None  # 用户选了「先不发」：待审队列里那一条记上
        self.review_card: Callable[[int], dict | None] | None = None  # 待审队列里那一条现在的样子
        self.compose = None  # (Brief, 图片字节) -> Composed | None：评论、发帖、朋友圈的成稿（工作室给，engine/voice/compose）
        # 帮手：每件事一个，状态各管各的。干活的线程只认自己那个（_local），页面接口落在 _focus 那个上
        self._workers: dict[str, Worker] = {}
        self._focus: str | None = None
        self._worker_seq = 0
        self._idle = Worker("w0")  # 还没有帮手时的空位：state() 照样回 None
        self._local = threading.local()
        self._persona = ""
        self.grit = effort.DEFAULT  # 人格的勤奋（1–10），页面每次发话时带来
        self.keep_display = False  # 设置 › 录制与执行 › 任务结束后保留虚拟显示器（工作室按设置给，默认留着）
        self.handback_url = ""  # 交还给助手的接口（工作室按自己的地址给）：助手的浏览器上「交还给助手」点了访问它
        self.recording: dict | None = None  # 设置 › 录像与直播：{root, enabled, max_gb}；None = 不录（工作室按设置给）
        self.notify: Callable[[str, dict], None] | None = None  # 通知事件（event kind, payload）：工作室接到推送渠道
        self.on_step: Callable[[str, int, Any], None] | None = None  # 开始新的一步（哪件事、第几步、这一步）：语音播报进录像
        self.said_by: Callable[[str], float | None] | None = None  # 等这件事的播报念完，回念到什么时候；没念过是 None
        self.closing: dict[str, Any] = {}  # 做完了、还在录结尾的录像：哪件事 → 录像
        self.scene = None  # 直播场景源（automation/broadcast/scene.SceneFeed）：推流用；录像录各帮手自己的屏
        from cyber_worker.automation.broadcast.audio import AudioBus
        self.audio = AudioBus()  # 声音总线：游戏声音、操作音效 → 录像、推流
        self.speech_models: Path | None = None  # 语音识别模型放哪（工作室给 user_data/models/speech）
        self.llm_env: Callable[[], dict | None] | None = None  # 设置里的模型交给子进程用的环境变量（自动剪辑问说错重来）
        self.model_of: Callable[[], dict] | None = None  # 现在用的模型 {name, icon}：工作室按设置 › 模型服务给
        self.growth: Callable[[Any, str, str], dict | None] | None = None  # 做成一件事记修为（engine.growth），返回给了多少
        self.free_context: Callable[[], object] | None = None  # 交差的那一刻：收回这件事占的模型上下文
        self.turn_over: Callable[[str], object] | None = None  # 这件事做完了：在模型那边排的位置让出来
        self.rewarm: Callable[[], object] | None = None  # 做完一件：后台把下一件开头都一样的那段读进模型缓存
        self.quick_judge: Callable[[str, str], str] | None = None  # 不深度思考的结果判定：只用来挡住没办成的，不让修为等太久
        self.on_edit: Callable[[], None] | None = None  # 自动剪辑剪好了一个：告诉视频页刷新「剪好的视频」
        self.sound_on: Callable[[], bool] = lambda: True  # 「操作音效」开着：直播里有点击、打字声（工作室按设置给）
        self.record_sound_on: Callable[[], bool] = lambda: True  # 录像里要不要点击、打字声
        self.audio_tap_app: Path | None = None  # 按进程抓声音的辅助应用（macOS，工作室给 user_data/bin 里那个）
        self.video_dir: Path | None = None  # 视频帮手下载、分析的视频放哪（工作室给 user_data/videos）
        self.capture_dir: Path | None = None  # 图片库：截下来的图、show 用到的本机图片（工作室给 user_data/captures）
        self.card_snap = None  # 卡片 → 截图路径（工作室给；推送机器人用，没连机器人回 None）
        self.parse_file: Path | None = None  # 设置 › 解析服务 的地址列表（user_data/parse_services.json）
        self.inbox = None  # 助手浏览器的下载（browser_downloads.Inbox）：网页发起的下载、download_file 下的
        self.downloads = None  # 视频页的下载队列（DownloadQueue 或返回它的函数）：助手下的视频也排在那里，两边进度一致
        # 视频分析做完写总结：(视频名, 分镜, 片长, 没声时的分镜图) → {overall, parts} 或 None（工作室接上 engine/video_summary）
        self.summarize: Callable[..., dict | None] | None = None
        self.idle_ask: Callable[[], AbstractContextManager[None]] = nullcontext  # 套上它问模型：别的请求一来就让路
        self.netcap = None  # 抓包服务（automation/netcap.service.CaptureService）：net_* 工具、读评论时补全
        self.mcp: ToolServers | None = None  # 接上的 MCP 服务器（设置 › MCP）：mcp_call 调它们的工具
        self.agents: AgentHost | None = None  # 能派活的智能体（设置 › 智能体）：run_agent 把活交给它们
        self.is_urgent: Callable[[str], bool] | None = None  # 字面像急症的话，按意思看是不是真在发生（engine/voice/urgent）
        self.check_sources: Callable | None = None  # 重放一次出处核对（调试模式用）：→（对不上的, 改好的回答）
        self.touch_up: Callable | None = None  # 出处、数字对不上的句子定点改（engine/touch_up.repair 接好模型）
        self.opinions: Callable | None = None  # 去掉没人说过的好评差评（engine/voice/opinions）
        self.unsaid: Callable[[str, str], list[str]] | None = None  # 代写的稿子里替用户编的事（engine/voice/grounded）
        # 交差前对着用户的要求核对（engine/final_check）：（用户的话, 回答, 查过没有）→ 哪几处
        self.final_review: Callable | None = None
        self.eligibility: Callable | None = None  # 几种做法比金额时，逐个核对够不够年限
        self.source_conflicts: Callable | None = None  # 答错会出事的：查到的资料里有没有更严的说法
        self.unseen_rest: Callable[..., bool] | None = None  # 页面没看到尽头：没看的会不会让结论变
        self.attribution: Callable | None = None  # 交差前核对出处（engine/attribution）：（回答, 来源, 用户的话）→ 改好的
        self.rethink: Callable[[str, list[str], str], Any] | None = None  # 卡住时换个思路（engine/second_opinion）
        self.fix_speakers: Callable[[list[dict]], dict[int, int]] | None = None  # 按台词核对说话人（工作室接模型）
        self.name_speakers: Callable | None = None  # 定每个声音的叫法（看画面、补「男」「女」、重名补画面特征；工作室接模型）
        self.locate_many: Callable[[bytes, list], list] | None = None  # 一次框出几样东西（按看到的拖）
        self.locate_all: Callable[[bytes, str], list] | None = None  # 按看到的点：放大的那块图 + 要点什么 → 所有符合的框
        self._verifier: Verifier | None = None  # 统一核对（automation/verify.py）：第一次用时造
        self.qr_judge: Callable | None = None  # 扫码拿不准时问模型：标好号的截图 + 几个码 → 哪个是登录码、状态、该点哪儿
        self.same_cell: Callable | None = None  # 程序拿不准时问模型：点前点后两张小图 → 还是那张（True）/ 换了（False）
        self.same_files: Callable | None = None  # 交之前核对附件：([(种类, 原文件的样子)], 现在的画面) → (对不对, 画面上的是什么)
        self.is_it: Callable | None = None  # 点之前核对选中的那处：(裁出来的图, 要找什么) → (是不是, 看到的是什么)
        self.rank_marks: Callable | None = None  # 标好号的候选让看图模型打把握：(png, 是什么, 要哪个, 几个) → {号: 把握}
        self.pick_main: Callable | None = None  # 按一样东西挑格子：回（它是主角的格子, 只在背景里有的格子）
        self.segmenter = None  # 认整体（engine/ports/segment.Segmenter）：模型在不在本机由 tools/whole.ready 问、缺了问你下
        self.pick_cells: Callable | None = None  # 格子题：标了编号的图 + 题目 + 几格 → 含有它（哪怕一部分）的格子编号
        self.ocr: Callable | None = None  # 认字的小模型（图 → 一行一个框，带把握）：放大看字时先用它
        self.ocr_engine = None  # 同一个认字模型本身（read / read_line）：打牌时截图认牌
        self._sources: dict[str, str] = {}  # 聊天软件发来的话 → 来自哪里（came_from）
        self.rule_book = None  # engine/rulebook.RuleBook：游戏的规则本（你改的照着玩，游戏拒过的记下来）
        self.thing_book = None  # engine/things.ThingBook：画面上的东西（牌的花色样子也存这里）
        self.pick_frame: Callable[..., int | None] | None = None  # 按看到的滑：几张拼成一张 → 最对的那张
        # 给要说的一句话配表情包：(这句, 用户说的, 说话方式) → (这句（放了 [表情包]）, {src, alt} 或 None)
        self.react: Callable[[str, str, str], tuple[str, dict | None]] | None = None
        self.look_whole: Callable[[bytes, str], tuple[str, Any]] | None = None  # 放大看：先看整张，答案或要放大的框
        self.check_frame: Callable[[bytes, str], bool | None] | None = None  # 按看到的滑：松手前看一眼对不对
        self.look: Callable[[bytes, str], str] | None = None  # 放大看：放大的那块图 + 想看清什么 → 模型看到的（工作室接模型）
        self.locate: Callable[[bytes, str], tuple | None] | None = None  # 放大前定位：整个窗口的截图 + 要看什么 → 框（0–1）
        self.clip_range = None  # 剪下一段：找全开头结尾、凑总长（studio/wiring/clip_range）
        self.find_moment = None  # 在分析过的视频里找片段（engine/video_find.find，工作室接上模型）
        self._you_next: dict[str, float] = {}  # 每个帮手下一声你打字的声音排在什么时候（一个隔 YOU_TYPE_GAP）
        self.answered_as = ""  # 刚才那句回答在聊天里怎么写（回序号时写选的那一项）
        self.web = None  # 上网查（engine/ports/web.WebLookup）：后台搜、后台读网页，不碰用户的浏览器；没接上就说用不了
        self.clipboard_files: Callable[[list[Path]], None] | None = None  # 几个文件一起放进剪贴板（工作室接上）
        self.clipboard: tuple[Callable[[], str], Callable[[str], None]] | None = None  # 剪贴板（读, 写）：各平台自己接
        self.extract: Callable[[str, str], tuple[str, bool]] | None = None  # 抽取内容（页面文字, 要什么）→（挑到的, 看完了没有）
        self.read_words: Callable[[str], dict] | None = None  # 读长内容：这个平台（程序名、网址）把「展开」「更多回复」叫什么
        self.see: Callable[[bytes, str], str] | None = None  # 把一张图交给模型看：（图, 要看什么）→ 看到的
        # 本机图片向量模型（infra/vision/dino.Dino）：点过的那一块是整块换了新内容还是只打了勾；没有就比像素
        self.image_embedder = None
        # 造它的办法（模型下好了才造：设置 › 功能组件里刚下好的，不用重启就用上）
        self.make_image_embedder: Callable[[], Any] | None = None
        self.embed = None  # 本机图文向量模型（infra/vision/clip.Clip）：按画面找人找物先用它挑候选；没有就一张张看网格图
        self.make_embed: Callable[[], Any] | None = None  # 画面搜索模型刚下好：用它建一个
        self.models = None  # 本机小模型的架子（infra/models.Shelf）：缺哪个、下哪个；None = 不管（测试）
        self._skip_models: set[str] = set()  # 这次启动里你说过先不下的模型：不再追着问
        self._list_files: dict[str, str] = {}  # 下载卡片上抓取清单那一行的编号 → 表格路径
        self._lists: list[dict] = []  # 最近抓的清单（新的在后）：{title, url, at, items: [(标题, 链接)], total, file}
        self._found: dict[str, dict] = {}  # 每个视频里找全过的（视频文件夹 → 找什么 → 全部镜头）：接着问同一个人直接用，不重找
        self._last_listed: list[str] = []  # 最近一张卡片列的是哪几个视频：接着说「加个图」写 videos: ["last"] 就是它们
        self._last_brief: Path | None = None  # 对话里最近用到的视频（分析、找片段、给用户看）：追问没说哪个视频时默认它
        # 选择题选好了：(情况, 选的那项, 原话) → 学偏好（工作室接上 engine/choice.Habits + 记忆）
        self.chose: Callable[[str, str, str], None] | None = None
        self.overruled: Callable[[str, str], None] | None = None  # 照偏好做的事被你中途改了：(情况, 你说的话)
        self.on_memo: Callable[[list[dict], str], None] | None = None  # 记忆改了：推给页面（工作室接上 hub）
        # 每个帮手自己的直播场景（录像用）：scene_for(帮手编号, 大小) → 场景源（start/frame/frame_at/stop），
        # 只显示这个帮手、永远是全屏直播的排版；None = 录像录它的虚拟屏原画面、程序自己画光标（不是 macOS 时）
        self.scene_for: Callable[[str, tuple[int, int] | None], Any] | None = None
        self._kept: dict | None = None  # 上一件事留下的虚拟显示器、程序、取画面的线程：下一件事接着用
        self._last_was_task = False  # 上一件是动手干活的（不是闲聊）：接着说的话也当干活
        self._history: list[tuple[str, str]] = []
        self.actions = None  # 软件操作清单（studio/actions.Registry）：工作室给，助手的 app_query / app_do 用
        self._transcript_init()
        self._queued: list[tuple[str, str]] = []  # 它在想怎么回你时你又说的话：回完一句接着回下一句
        self._video_queue: list[tuple[str, str]] = []  # 视频帮手忙时又来的视频活（文字, 说话方式）：先来先做
        self.queued_as, self.queued_place = "", 0  # 排队那句轮到时用的文字；排在第几个（视频的队，正在做的算第 1 个）
        self._prev: dict | None = None  # 接着做下一句时，上一句做完的样子
        self.spoken_sticker: dict | None = None  # 那句配的表情包
        self.spoken_entry = ""  # 那句在聊天记录里的编号
        self.reach_entry = ""  # 最近一次主动说的那句的编号
        self.spoken = ""  # 总管自己回你的那句（say 返回 "answered" / "asked" 时）
        self.spoken_options: list[dict] = []  # 那句里让你挑的几种做法
        self._aside_init()
        self._next_init()
        self._upkeep_init()
        self._asked: tuple[str, list[dict]] = ("", [])  # 总管反问时你原来那句话和让你挑的做法：你挑了就连同原话一起处理
        self._library = library
        self._sleep = sleep
        self._cancel_error = cancel_error
        self._lock = threading.Lock()
        self.version = 0


    # ---------- 帮手 ----------
    @property
    def _w(self) -> Worker:
        """当前这个帮手：干活的线程是它自己那个，别的线程（页面接口）是正看着的那个。"""
        return getattr(self._local, "worker", None) or self._workers.get(self._focus or "") or self._idle

    def _bound(self, worker: Worker, fn: Callable, *args) -> Callable[[], None]:
        """在另开的线程里替这个帮手干活：线程里的 self._run、self._inbox 这些都是它的。"""
        def go():
            self._local.worker = worker
            fn(*args)
        return go

    def _proxy(name: str):  # 类里用的小工具：把 self._xxx 转到当前帮手的 xxx
        return property(lambda self: getattr(self._w, name), lambda self, v: setattr(self._w, name, v))

    _run = _proxy("run")
    _inbox = _proxy("inbox")
    _cancel = _proxy("cancel")
    _jobs = _proxy("jobs")
    _notices = _proxy("notices")
    _job_seq = _proxy("job_seq")
    _map = _proxy("map")
    _step_began = _proxy("step_began")
    _acting = _proxy("acting")
    _glider = _proxy("glider")
    _frame = _proxy("frame")
    del _proxy

    @property
    def frame_version(self) -> tuple[str, int]:
        """正看着的那个帮手的画面换到第几帧：换了看哪个帮手也算变了。"""
        w = self._w
        return w.id, w.frame_version

    def _busy(self) -> list[Worker]:
        """正在干活的帮手（先问到你的、正看着的、最近有动静的排前面）。调用时要拿着 _lock。"""
        busy = [w for w in self._workers.values()  # 正在停的不再接话
                if w.run and w.run.status in ACTIVE and not w.cancel.is_set() and not w.stopping]
        return sorted(busy, key=lambda w: (w.run.status != "waiting", w.id != self._focus, -w.last_activity))

    def using_device(self, serial: str) -> bool:
        """有没有帮手正在这台手机 / 平板上操作。"""
        with self._lock:
            drivers = [w.driver for w in self._busy() if w.driver is not None]
        return any(d.touch() and d.device_serial() in ("", serial) for d in drivers if hasattr(d, "device_serial"))

    def _prune(self) -> None:
        """做完的帮手留一会儿（页面要拿到它的结果），再去掉。帮手栏上还显不显示它由页面定。调用时要拿着 _lock。"""
        now = time.monotonic()
        busy = lambda w: bool(w.run and w.run.status in ACTIVE)  # noqa: E731
        self._workers = {k: w for k, w in self._workers.items()
                         if busy(w) or k == self._focus or now - w.ended_at < FINISHED_KEEP}

    def worker_steps(self) -> tuple[str, dict[str, list]]:
        """（正看着的帮手, {帮手: (这件事的步骤, 做过的操作)}）：直播按正看着的那个合成操作音效。"""
        with self._lock:
            return self._focus or "", {w.id: (list(w.run.steps), list(w.run.ops)) for w in self._workers.values()
                                       if w.run is not None}

    def watched_run(self) -> str:
        """正看着的那件事的编号；没有、被停掉了是空的。"""
        with self._lock:
            w = self._workers.get(self._focus or "")
            return w.run.id if w is not None and w.run is not None and w.run.status != "stopped" else ""

    def take_over(self, worker: str = "") -> str:
        """你来操作（take over）：这个帮手正在用的窗口挪到你的屏幕上、放到最前面，它停下来不问模型、不看画面，
        在画面上按键的后台活（玩游戏）也暂停，等你交还。worker 空 = 正看着的那个。返回程序名；没在干活、没有窗口抛 LiveError。"""
        with self._lock:
            w = self._workers.get(worker or self._focus or "")
            if w is None or w.run is None or w.run.status not in ACTIVE:
                raise LiveError("现在没有在干活的帮手")
            if w.run.taken:
                return ""
            driver = w.driver
        if driver is None or not hasattr(driver, "lend"):
            raise LiveError("它现在没有打开的窗口，没什么可以交给你操作的")
        back = f"{self.handback_url}?worker={w.id}" if self.handback_url else ""
        name = driver.lend(back)
        self._freeze(w, True)  # 后台在玩游戏的先停手，不跟你抢键盘鼠标
        with self._lock:
            w.run.taken = True
            self.version += 1
        return name

    def hand_back(self, worker: str = "") -> bool:
        """你操作完了，交还给助手：窗口挪回它的虚拟屏，它先看一眼现在的画面再接着做（在等你回答的，这就是回答）。"""
        with self._lock:
            w = next((x for x in ([self._workers.get(worker)] if worker else list(self._workers.values()))
                      if x is not None and x.run is not None and x.run.taken), None)
            if w is None:
                return False
            if w.run.returning:  # 窗口正在挪回去（要一两秒）：又点了一下，不再交还一遍
                return True
            w.run.returning = True
            driver = w.driver
        try:
            if driver is not None and hasattr(driver, "take_back"):
                driver.take_back()
        finally:
            self._freeze(w, False)
            with self._lock:
                run = w.run
                run.taken = run.returning = False
                asked = run.status == "waiting"
                last = run.talk[-1] if run.talk else {}
                # 刚交还、它还没动手又接管交还一次：上一句它还没听到，一句就够
                again = last.get("shown") == HANDBACK_SHOWN and not last["heard"]
                self.version += 1
                if not again:
                    run.told += 1
                    # 聊天里是你的一句短话（每交还一次一条气泡，思考链从这里接新卡片），交给它的是 HANDED_BACK
                    run.talk.append({"you": HANDED_BACK, "shown": HANDBACK_SHOWN, "at": len(run.steps), "heard": asked,
                                     "reply": "", "answer": True, "q": run.note if asked else ""})
            if not again:
                w.inbox.put(HANDED_BACK)
        return True

    def _hold(self, run: Run) -> None:
        """你在操作：不问模型、不动手（窗口在你的屏幕上），等你交还；叫停照样停。"""
        while run.taken:
            self._check()
            time.sleep(0.2)

    def focus(self, worker: str) -> bool:
        """页面点了帮手栏上的一个：直播窗、字幕、思考链换成它的。"""
        with self._lock:
            if worker not in self._workers:
                return False
            self._focus = worker
            self.version += 1
        return True

    @property
    def supported(self) -> bool:
        return self._make is not None

    def state(self) -> dict | None:
        with self._lock:
            if not self._run:
                return None
            self._prune()
            d = self._run.snapshot()
            if self._prev and self._prev["id"] != d["id"]:
                d["prev"] = self._prev  # 上一句刚做完就接着做排队的下一句：页面靠这个把上一句收尾，不卡在「操作中」
            d["worker"] = self._w.id
            # 帮手栏按派出去的先后排，顺序不随你点哪个而变（正看着的只是高亮）；_busy 的排法是给分派用的
            order = list(self._workers.values())
            d["workers"] = [self._card(w) for w in order]  # 帮手栏：两个以上在干活时页面才显示
            return d

    def run_status(self, run_id: str) -> dict | None:
        """某一次任务现在怎样（status、result、note、error）：还在干的看帮手手上的，做完的看聊天记录；都没有是 None。"""
        with self._lock:
            for w in self._workers.values():
                if w.run is not None and w.run.id == run_id:
                    return {k: getattr(w.run, k) for k in ("status", "result", "note", "error", "publish")}
            for e in reversed(self._transcript):
                r = e.get("run")
                if r and r.get("id") == run_id:
                    return {k: r.get(k) for k in ("status", "result", "note", "error", "publish")}
        return None

    @property
    def persona(self) -> str:
        """最近一次页面带来的说话方式（定时任务替你开口时照用）。"""
        return self._persona

    @persona.setter
    def persona(self, value: str) -> None:
        self._persona = value

    def busy(self) -> bool:
        """手上有活（有帮手在干、有话排着队）。"""
        with self._lock:
            return bool(self._busy() or self._queued or self._video_queue)

    def others_busy(self) -> bool:
        """除了正在问的这件事（助手自己在做的那件），还有没有活在做、有话排着队。"""
        with self._lock:
            me = getattr(self._local, "worker", None)
            return bool([w for w in self._busy() if w is not me] or self._queued or self._video_queue)

    def at_end(self, fn: Callable[[], object]) -> bool:
        """助手自己在做的这件事交差以后再做 fn。不是从它干活的线程里叫的（页面按钮）返回 False，由调用的人马上做。"""
        worker = getattr(self._local, "worker", None)
        if worker is None or worker.run is None or worker.run.status not in ACTIVE:
            return False
        worker.run.at_end.append(fn)
        return True

    def reach(self, why: str, persona: str = "", away: bool = False) -> str | None:
        """它主动开口（页面定的时机：在线时间、你有一阵没说话）。手上有活、有话排着队就不说；上次说的你还没回不说；
        你刚说过话（哪里说的都算）不说。away：页面没在看（你不在电脑前），只在你最近是在聊天软件里说话时才说（发到那里）。
        说了就记进最近的对话（用户那一句是空的），你接着回它也听得懂。"""
        if self._reach is None or self._reach_waiting or (away and not self._from_chat):
            return None
        if self._said_at and time.monotonic() - self._said_at < REACH_QUIET:
            return None
        with self._lock:
            if self._busy() or self._queued or self._video_queue or self._reaching:
                return None
            self._reaching = True
            history = tuple(self._history)
        try:
            text = self._reach(why, history, persona)
        finally:
            self._reaching = False
        if not text:
            return None
        with self._lock:
            if self._busy() or self._queued or self._video_queue:
                return None  # 它想的时候你发话了：不插嘴
            self._history = [*self._history, ("", text)][-HISTORY:]
            self._reach_waiting = True
        self.reach_entry = self._keep({"kind": "reach", "text": text})
        self._emit("reach", text=str(text), sticker=getattr(text, "sticker", None), to_chat=self._from_chat)
        return text

    def frame(self) -> bytes | None:
        return self._frame

    def worker_state(self, worker: str) -> dict | None:
        """只看某一个帮手（它自己的直播场景用）：它这件事的进度；不带帮手栏。没有这个帮手返回 None。"""
        with self._lock:
            w = self._workers.get(worker)
            if w is None or w.run is None:
                return None
            d = w.run.snapshot()
            d["worker"], d["workers"] = w.id, []
            return d

    def worker_frame(self, worker: str) -> tuple[tuple[str, int], bytes | None]:
        """某一个帮手的最新画面和它的帧号。"""
        w = self._workers.get(worker)
        return ((worker, w.frame_version), w.frame) if w is not None else ((worker, -1), None)

    def _background(self, name: str, fn: Callable, *args, otherwise: Callable[[], object] | None = None) -> None:
        """记忆、经验这类后台整理：等手上没活、你一阵子没说话再问模型，免得你接着问的那句排在它后面。
        做到一半来了新的事，它会被叫停（LLMCancelled）：等空下来再从头做，最多做 BACKGROUND_TRIES 次。
        otherwise：几次都被打断，最后做这个。"""
        def go():
            for _ in range(BACKGROUND_TRIES):
                give_up = time.monotonic() + 600
                while time.monotonic() < give_up:
                    with self._lock:
                        busy = bool(self._busy())
                    if not busy and time.monotonic() - self._said_at >= self._quiet:
                        break
                    time.sleep(0.5)
                with suppress(LLMCancelled):
                    self._upkeep(fn, *args)()
                    return
            if otherwise is not None:
                otherwise()
        threading.Thread(target=go, daemon=True, name=name).start()

    def came_from(self, text: str, source: str) -> None:
        """聊天软件发来的这句马上要 say：记下来自哪里，开的任务、直接回的闲聊都标上（页面写「来自 Telegram」）。"""
        with self._lock:
            self._sources[text] = source
            while len(self._sources) > SOURCES_KEPT:
                self._sources.pop(next(iter(self._sources)))

    def said_away(self) -> None:
        """刚才那句是在手机 App 里说的：它主动说的、顺口问的、记忆更新也发到手机（同聊天软件）。"""
        self._from_chat, self.said_on = True, "phone"

    def say(self, text: str, persona: str = "", workflow: str = "",
            inputs: dict[str, str] | None = None) -> tuple[str, bool | str]:
        """用户说了一句话。没有帮手在干活：开始新任务。有帮手在问你问题：回的是选项就是回答，否则总管看是回答还是
        另一件事（拿不准、总管没接都当回答）。它还在想怎么回你上一句：排队。
        其余（有帮手在干活）都由总管看意图：闲聊、问常识自己直接回；说的是哪个帮手的事就交给它；要动手的另一件事
        另派一个帮手；拿不准就问你一句。
        返回（任务 id, True 交给了进行中的 / "queued" 排队 / "dispatched" 另派了帮手 / "stopped" 停了一个 /
        "answered" 总管直接回了 / "asked" 总管问你 / False 新开的）；回的、问的那句在 self.spoken。"""
        self._said_at = time.monotonic()
        self._from_chat, self._reach_waiting = text in self._sources, False
        self.said_on = "chat" if self._from_chat else "computer"
        self._persona = persona or self._persona
        if not workflow and self._answer_aside(text):  # 回的是它顺口问的那道（要不要留一条经验）：照办
            self._drop_next()
            return "", "answered"
        text = self._with_asked(self._heed_next(text))
        self.queued_as, self.queued_place = text, 0
        with self._lock:
            busy = self._busy()
        if not busy or self._plan is None or workflow:
            return self.start(text, persona, workflow, inputs=inputs), False
        waiting = [w for w in busy if w.run.status == "waiting"]
        asker = waiting[0] if waiting else None
        if asker is not None:  # 它问了你问题：多半是回答，但也可能是另一件事（总管看意图）
            if self._route is None or just_a_reply(text) or (
                    asker.run.options and choice.pick(text, asker.run.options) is not None) or (
                    asker.run.questions and choice.answers_all(text, asker.run.questions)):
                return self._tell(asker, text), True  # 回的是选项（「2」「选二」）：一看就是回答，不用问模型
        else:
            if planner.only_input(text) and self._video_busy(busy):  # 视频帮手在忙、只发来链接 / 文件：排队，轮到时模型定
                return self._queue_video(text, persona)
            run = busy[0].run
            if len(busy) == 1 and not self._jobs_of(busy[0]) and not (run.steps or run.live or run.task):
                # 它只是在想怎么回你一句话（还不知道要动手）：你再说的是下一句，排队，回完这句接着回，不当成插话。
                with self._lock:
                    self._queued.append((text, persona))
                    self.version += 1
                self._tell_pages("queued")
                return run.id, "queued"
        if asker is None and urgent.signs(text):  # 像急症：不等总管，马上另派一个，由它判断是不是真的、先说打 120
            return self._spawn(text, persona), "dispatched"
        do, worker, picked = self._decide(text, busy, fallback=asker)
        if do == "dispatch" and (picked.kind == "video" or self._video_task(text)) and self._video_busy(busy):
            return self._queue_video(text, persona)  # 总管说是另一个视频的活：照样排队，不另派
        if do == "dispatch":
            return self._spawn(text, persona, kind=picked.kind, short=picked.short, title=picked.title), "dispatched"
        if do == "answer":
            answer = self._chat(text, tuple(self._history), self._persona) if self._chat else None
            if answer and not isinstance(answer, Hunch):
                return "", self._spoke(text, answer, "answered")
            if not isinstance(answer, Hunch):  # 短路没答上来（出错、读不懂）：不是另一件事，交给眼前的帮手顺口回
                # （不给在等你回答的那个：总管判断过这句不是回答）
                return self._tell(next((w for w in busy if w is not asker), busy[0]), text), True
            # 总管判断这句和哪个帮手的事都无关，短路又说要动手（或者拿不准要去查）：是另一件事，另派帮手（塞给眼前的帮手会打断它）
            got = answer
            return self._spawn(text, persona, hunch=got.text, intent=got.intent), "dispatched"
        if do == "ask":
            return "", self._spoke(text, picked.text, "asked", list(picked.options))
        if do == "command":  # 应用自己的命令（我来操作、全屏、停播……）：马上做，帮手接着干它的
            try:
                said = self.actions.run(picked.action, picked.args, said=text)["say"] if self.actions else "这里做不了"
            except (ValueError, KeyError, TypeError) as e:
                said = f"没做成：{e}"
            return "", self._spoke(text, said, "answered")
        if do == "stop":
            everyone = picked is not None and picked.all  # 总管看出要全停（「都别做了」）：每个帮手都停，排队的也不做了
            for w in (busy if everyone else [worker]):
                self._halt(w, text)
            if everyone:
                with self._lock:
                    self._video_queue.clear()
                    self._queued = []
            return worker.run.id, "stopped"
        return self._tell(worker, text), True

    def _halt(self, worker: Worker, text: str) -> None:
        """停掉这个帮手：先说一句「好，这就停」，气泡打完了再真停（立刻停的话，页面还没冒出这句，任务就结束了）。"""
        with self._lock:
            worker.run.told += 1
            worker.run.talk.append({"you": text, "at": len(worker.run.steps), "heard": True, "reply": STOP_REPLY,
                                    "when": self.spoke_at(worker.run, self._said_at),
                                    "answer": False, "settled": True})
            worker.stopping = True
            self.version += 1

        def halt() -> None:
            worker.cancel.set()
            for job in list(worker.jobs.values()):
                job.stop.set()

        timer = threading.Timer(len(STOP_REPLY) * STOP_TYPE + 0.2 + STOP_LAG, halt)
        timer.daemon = True
        timer.start()

    def _with_asked(self, text: str) -> str:
        """总管刚反问过你：回的是它给的做法之一（点的、回序号），就把你原来那句话带上（「海贼王是第几集？（另开一个帮手查）」），
        选项本身不是一件事。回的是别的话就照常处理（问过的话在最近的对话里，看得懂）。"""
        said, options = self._asked
        self._asked = ("", [])
        at = choice.pick(text, options) if said and options else None
        return text if at is None else f"{said}（{options[at]['title']}）"

    def _spoke(self, text: str, answer: str, kind: str, options: list[dict] | None = None) -> str:
        """总管自己回的一句（直接回答、或者问你交给谁）：进聊天记录和最近的对话，下一句接着看得懂。
        让你挑的几种做法（options，或者写在一句话里的「1）……2）……」）单独给页面画成一项一行。"""
        options = list(options or [])
        shown = answer
        if not options:
            shown, options = choice.options_in(answer)
        self.spoken, self.spoken_options = shown, options
        self.spoken_sticker = getattr(answer, "sticker", None)
        if kind == "asked" and options:
            self._asked = (text, options)
        with self._lock:
            history_text = answer if not options else shown + "\n" + "\n".join(
                f"{i}. {o['title']}" for i, o in enumerate(options, 1))
            self._history = [*self._history, (text, with_sticker(history_text, self.spoken_sticker))][-HISTORY:]
        said = {"you": text, "text": for_user(shown, strict=False), **({"options": options} if options else {}),
                **({"source": self._sources[text]} if text in self._sources else {}),
                **({"sticker": self.spoken_sticker} if self.spoken_sticker else {})}
        with self._lock:  # 帮手们正在干：这一来一回也记在它们这件事上，看着哪个帮手，哪个的录像里就有
            for w in self._busy():  # 过程记录：录像里你说这句的那一刻（不是回话想好的时候）
                w.run.chats.append({**said, "when": self.spoke_at(w.run, self._said_at)})
            self.version += 1
        self.spoken_entry = self._keep({"kind": "chat", **said})
        return kind

    def _decide(self, text: str, busy: list[Worker], fallback: Worker | None = None):
        """交给谁：问总管（模型）；没接、读不懂、出错就交给 fallback（在等你回答的那个：当回答），
        没有就交给排最前的那个帮手（和以前一样当插话）。"""
        if self._route is not None:
            with self._lock:
                roster = [{"id": w.id, "title": w.title or w.run.text, "progress": self._card(w)["progress"],
                           **({"post": post_words(w.run.post)} if w.run.post and w.run.publish != publish.OK else {}),
                           **({"asking": w.run.note} if w.run.status == "waiting" else {}),
                           **({"unnamed": True} if w.auto_short and not w.named else {})} for w in busy]
                history = tuple(self._history)
            try:
                got = self._route(text, roster, history)
            except Exception:  # noqa: BLE001 —— 总管出错不能吞掉这句话：照旧交给眼前的帮手
                got = None
            if got is not None:
                self._rename(busy, got.names)
                if got.do in ("dispatch", "answer", "ask", "command"):
                    return got.do, None, got
                worker = next((w for w in busy if w.id == got.worker), None)
                if worker is not None:
                    return got.do, worker, got
            if fallback is None and self._new_input(text, busy):
                return "dispatch", None, Route("dispatch", title=text)
        return "steer", fallback or busy[0], None

    @staticmethod
    def _new_input(text: str, busy: list[Worker]) -> bool:
        """总管没判断出来时：带着帮手们都没见过的链接，又不只是一个链接，是另一件事；当插话塞过去会顶掉它原来那件。"""
        links = [url for _, _, url in find_links(text)]
        known = " ".join([w.run.text for w in busy] + [str(t.get("you") or "") for w in busy for t in w.run.talk])
        return bool(links) and not planner.only_input(text) and not any(link in known for link in links)

    def _next(self, stopped: bool) -> None:
        """这一句做完了：排着队的、插了话却没来得及读的，合成一句一起交给它（一次回完，不一句一句排着回），
        一句都不丢。你点了停下就都不做了。"""
        leftover = []
        while True:
            try:
                said = self._inbox.get_nowait()
            except queue.Empty:
                break
            if said != HANDED_BACK:  # 交还的提示只给正在做的那件事：做完了才交还，不变成下一件事
                leftover.append((said, self._persona))
        with self._lock:
            pending = [] if stopped else [*leftover, *self._queued]
            self._queued = []
        if pending:
            text, persona = "\n".join(t for t, _ in pending), pending[-1][1]
            with self._lock:
                self._prev = self._run.snapshot() if self._run else None
            self._spawn(text, persona)  # 别的帮手还在干也不等：另开一个
        self._next_video()

    def start(self, text: str, persona: str = "", workflow: str = "", *, one_off: bool = False, unattended: bool = False,
              post: dict | None = None, shown: str = "", review_item: int = 0,
              inputs: dict[str, str] | None = None) -> str:
        """post：要发的那条，填好了先问用户、点了才按发布；shown：聊天里显示成用户说的哪句；
        review_item：待审队列交过来去发的是第几条。"""
        with self._lock:
            if self._busy():
                raise LiveBusy
        return self._spawn(text, persona, workflow, one_off=one_off, unattended=unattended, post=post, shown=shown,
                           review_item=review_item, inputs=inputs)

    def dispatch(self, text: str, workflow: str = "", inputs: dict[str, str] | None = None) -> str:
        """不管手上有没有活，直接另派一个帮手做这件（每日小任务的「去做」）：不经过总管猜意图。
        workflow：照这个存好的工作流做，不经过模型；inputs：它的变量填什么。返回任务编号。"""
        return self._spawn(text, workflow=workflow, inputs=inputs)

    def _spawn(self, text: str, persona: str = "", workflow: str = "", *, kind: str = "", short: str = "",
               title: str = "", hunch: str = "", intent: str = "", one_off: bool = False,
               unattended: bool = False, post: dict | None = None, shown: str = "", review_item: int = 0,
               resumed: tuple[str, dict] | None = None, inputs: dict[str, str] | None = None) -> str:
        """新的一件事：派一个新帮手（不管别的帮手在不在干）。resumed：重启前没做完的（编号, 存的那份），接着做。"""
        if self._make is None or self._library is None:
            raise LiveError("这台电脑上助手还不能动手", "现在只支持 Mac，Windows 版之后会加上。")
        kind = kind if kind in self._icons else "desktop"
        with self._lock:
            self._persona = persona or self._persona  # 没带（定时任务、聊天软件、接口）：沿用上次的，最初是存着的人格
            run = Run(uuid.uuid4().hex, text, workflow=workflow, inputs=dict(inputs or {}), hunch=hunch, intent=intent,
                      one_off=one_off, unattended=unattended, post=post, publish=publish.HOLD if post else "", shown=shown,
                      review_item=review_item, task=bool(post),  # 交过来去发的：一开始就知道是要动手的活，你补的话马上给它
                      model=self.model_of() if callable(self.model_of) else {}, source=self._sources.get(text, ""))
            if resumed is not None:
                run.id, run.saved_point = resumed[0], True
                run.restarts = int(resumed[1].get("restarts") or 0) + 1
                unpack(run, resumed[1])
            self._worker_seq += 1
            first = short or self._kind_titles.get(kind) or short_of(text)  # 起好简称前先显示种类名，不截原话
            worker = Worker(f"w{self._worker_seq}", kind=kind, short=first[:SHORT_MAX], title=title or shown or text,
                            icon=self._icons.get(kind, ""), run=run, auto_short=not short)  # 光标重新游进来
            self._prune()
            if not self._busy():  # 别的帮手正在干：画面不换过来，帮手栏里多一格，用户点了才换
                self._focus = worker.id
            self._workers[worker.id] = worker
            self.version += 1
        if resumed is not None and self.restore_origin is not None and resumed[1].get("origin"):
            self.restore_origin(run.id, *resumed[1]["origin"])  # 从聊天软件派来的：结果还发回那里
        self._tell_pages("active")  # 先告诉页面再开工：答得快的，「做完了」不能比「开始了」先到
        threading.Thread(target=self._bound(worker, self._work, run), daemon=True, name=f"live-{worker.id}").start()
        self._persist()  # 记下正在做这件：重启打断了下次说一声
        return run.id

    def cancel(self, worker: str = "") -> bool:
        """停下（「停下」按钮、急停）。worker 空 = 全都停。返回当时有没有任务在跑。"""
        with self._lock:
            busy = [w for w in self._busy() if not worker or w.id == worker]
            if not worker:  # 全都停：排着队的视频活也不做了
                self._video_queue.clear()
        for w in busy:
            w.cancel.set()
        return bool(busy)

    def _claim(self, target: str, driver) -> None:
        """要开这个程序了（模型说开、回放工作流开都一样）：别的帮手正在用就不开；别的帮手、留着的屏上开着却没在用的，
        叫它放手，这边自己开（不然会被当成「你自己开着的程序」，不敢碰）。开成了记到这个帮手名下。"""
        with self._lock:
            owner = next((w for w in self._busy() if w is not self._w and _same_program(target, w.programs)), None)
        if owner is not None:  # 两个帮手不同时操作一个程序
            raise LiveError(f"「{target}」{owner.short or '另一个帮手'}正在用，等它做完再开")
        self._take_over(target, driver)

    def _take_over(self, target: str, driver) -> None:
        """别的帮手（或留着的虚拟屏）开着这个程序却没在用：叫它关掉，这边自己开。正在用的上面已经拦下了。"""
        with self._lock:
            others = [w.driver for w in self._workers.values() if w is not self._w and w.driver is not None]
            kept = (self._kept or {}).get("target")
        for d in {id(x): x for x in [*others, kept] if x is not None and x is not driver}.values():
            if getattr(d, "holds", lambda _t: False)(target):
                with suppress(Exception):  # 关不掉就让这边照常去开，开不了会说清楚
                    d.give_up(target)

    def drafted(self, item_id: int, text: str, draft: str) -> str:
        """替用户拟好了一条回复：聊天里告诉他，下面跟着那张卡片（样子按待审队列里现在的画，记录里只留编号）。
        text 空 = 自动发的，只放卡片。记进最近的对话，用户接着说「改活泼点」也听得懂。"""
        if text:
            with self._lock:
                self._history = [*self._history, ("", f"{text}：「{draft}」（等你确认再发）")][-HISTORY:]
        return self._keep({"kind": "draft", "item": item_id, "text": text})

    def remembered(self, changes: list[dict]) -> None:
        """记忆里记下、改了、忘了什么：聊天里告诉你（记进聊天记录，刷新也在），页面马上收到。"""
        lines = [c for c in changes if c.get("content")]
        if not lines:
            return
        entry = self._keep({"kind": "memo", "changes": lines})
        if self.on_memo is not None:
            self.on_memo(lines, entry)
        self._emit("memo", changes=lines, to_chat=self._from_chat)


