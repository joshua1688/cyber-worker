"""通知分发（notification dispatcher）：工作室的事件 → 各渠道（按每个渠道订阅的事件类型过滤）；
双向渠道收到的消息（inbound）→ 助手（等同在助手小窗里说话）或审核（「发 N」/「不发 N」）。
发送规则不变：从聊天软件派的活照样走助手的检查，模型自己写的、要发给别人的话照样先进审核。"""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace

from cyber_worker.engine import choice, notify_login, quote_chain
from cyber_worker.engine.markup import without_images
from cyber_worker.engine.open_asks import ASIDE as ASIDE_ASK
from cyber_worker.engine.open_asks import OpenAsks
from cyber_worker.engine.outbox import Outbox
from cyber_worker.engine.planner.checks import closed
from cyber_worker.engine.ports.notify import (
    ASK,
    DONE,
    FAILED,
    REVIEW,
    Button,
    Channel,
    Inbound,
    Logged,
    MessageLog,
    Notice,
    RateLimited,
)
from cyber_worker.engine.units import span_text
from cyber_worker.engine.voice import bubbles
from cyber_worker.engine.voice.humanize import STICKER_MARK, plain, without_mark

REVIEW_CMD = re.compile(r"^\s*(不发|发)\s*#?(\d+)\s*$")
UNDO_CMD = re.compile(r"^\s*撤销\s*#(\S+)\s*$")  # 「设置改了」卡片下面的「撤销」按钮（notice_cards.buttons_of）
ATTACHED = "附图：截图编号 "  # 跟在用户那句话后面，助手用 see_image 看
QUOTE_MAX = 300  # 引的那条最多带多少字
COMMAND = re.compile(r"^\s*/(\w+)(?:@\w+)?\s*(.*)$", re.S)  # 聊天软件的斜杠命令（/start、群里是 /help@机器人名）
LABEL_MAX = 30  # 按钮上的字
HELP = ("我是你电脑上的助手。在这里可以：\n"
        "• 直接说要做的事，比如「帮我把下载的视频分析一下」，做完把结果发回这里\n"
        "• 我问你问题时，点消息下面的按钮或直接回复\n"
        "• 有东西等你审核时，回「发 3」照这样发，「不发 3」就不发\n"
        "• 说「停」让手上的事停下")
ORIGIN_KEEP = 200  # 记住多少个「从聊天软件派来的任务」，做完把结果回到那个会话
WORKING = "working"  # 助手确定这件事要动手干（不是闲聊）：只回给派活的会话，不是可订阅的推送
STATUS = "status"    # 干活时换阶段 / 换步骤：派活的会话里那条状态消息跟着改字
TALK = "talk"        # 它回你干活时插的一句话
MEMO = "memo"        # 记忆更新：记住 / 改了 / 忘了
ASIDE = "aside"      # 它顺口问的一道（后台拿不准的事），带选项
REACH = "reach"      # 它主动找你说一句（问候、关心）
DOT_GAP = 1.2        # 状态后面的点隔多久跳一下（1 → 2 → 3 个，改一次消息；字变了也是跟着这一下改）；
                     # 渠道有 status_gap(会话) 就照它（官方的频率限制，比如 Telegram 群里慢一些）
DOTS = 3
DOT_BACKOFF = 10.0   # 改消息被平台拒了、又没说等多久：点先停这么久，不算渠道出错
CUT_OFF = "⚠️ 工作室重启了，这件事没做完，再说一次就行"
DOT_TICK = 0.3       # 跳点线程多久看一次哪条该跳了
PHASES = {"plan": "📝 规划中", "think": "🤔 思考中", "act": "🖱️ 操作中", "wait": "⏳ 等待中"}
BRIEF_MAX = 28       # 渠道改不了消息时「开始做：…」后面那句最多几个字（助手概括的目标，和卡片上一样长）

# say() 的第二个返回值 → 回给用户的一句；新开一件事（False）不先回「收到」：能改消息的渠道发一条状态消息，
# 和页面思考链最后一行一样（思考中 → 规划中 → 操作中：这一步），答好了 / 做完了换成回答；
# 改不了消息的渠道想的时候不发，要动手干活时说一句「开始做：…」
ACK = {True: "收到。", "queued": "收到，手上这句回完就接着做。",
       "dispatched": "收到，另派了一个帮手去做。", "stopped": "好，停了。"}


BAR_CELLS = 8   # 进度条几格：手机竖屏一行放得下「8 格 + 百分比」；🟩 走过的、⬜ 没走的（▓░ 在 Telegram 上是黑块）


def bar(pct: float) -> str:
    done = max(0, min(BAR_CELLS, round(float(pct) * BAR_CELLS / 100)))
    return "🟩" * done + "⬜" * (BAR_CELLS - done)


_SAME_UNIT = re.compile(r"([\d.]+) ?([KMG]B) ?/ ?([\d.]+) ?\2")  # 「24 MB / 53 MB」→「24 / 53 MB」


def progress_line(pct: object, text: str = "") -> str:
    """状态消息的进度：一行进度条 + 百分比，下一行小字（24 / 53 MB · 还要 12 秒）；一行塞不下手机屏幕。
    没有百分比只写小字。"""
    head = f"{bar(pct)} {int(pct)}%" if isinstance(pct, int | float) else ""  # type: ignore[arg-type]
    words = _SAME_UNIT.sub(r"\1 / \3 \2", text.strip())
    return "\n".join(x for x in (head, words) if x)


NAME_MAX = 16  # 状态消息里视频名最多几个字（手机竖屏一行放得下）


def short_name(name: str) -> str:
    name = " ".join(str(name).split())
    return name if len(name) <= NAME_MAX else name[:NAME_MAX - 1] + "…"


def job_lines(verb: str, subject: str = "", count: object = None, pct: object = None, text: str = "") -> str:
    """后台活 / 上传 / 分割的状态消息，一行一样东西：
    「⬇️ 正在下载 2/3」/ 视频名 / 进度条 百分比 / 大小 · 还要几秒。只有一个时不写 2/3。"""
    head = verb
    if isinstance(count, list | tuple) and len(count) == 2 and int(count[1]) > 1:
        head += f" {int(count[0])}/{int(count[1])}"
    return "\n".join(x for x in (head, short_name(subject) if subject else "", progress_line(pct, text)) if x)


def brief(goal: str) -> str:
    """状态消息里的一句：助手概括的目标整句放上；万一太长才截短，截短时把没配对的括号补上。"""
    text = " ".join(goal.split())
    return text if len(text) <= BRIEF_MAX else closed(text[:BRIEF_MAX - 1] + "…")


def _goal_of(payload: dict) -> str:
    """事件里助手概括的目标（goal）；老的调用只给 title 就用 title。"""
    raw = payload["goal"] if "goal" in payload else payload.get("title", "")
    return _without_attached(str(raw or "")).strip()


def _short_of(payload: dict) -> str:
    """助手给的短标题（任务名）：状态消息「规划中：」后面只放它；没给就空（只写「规划中…」）。"""
    return _without_attached(str(payload.get("short") or "")).strip()


_TOOK = "用时 "
_TOOK_LINE = re.compile(rf"{_TOOK}[\d ]+(?:小时|分钟?|秒)[\d 分钟秒]*")


def took_line(seconds: float) -> str:
    """结果最后那行用时，和助手窗口里写法一样。"""
    return _TOOK + span_text(seconds)


def is_took_line(text: str) -> bool:
    return _TOOK_LINE.fullmatch(text.strip()) is not None


@dataclass
class _Status:
    """派活的会话里那条状态消息。handle 由发送线程填（发出去才知道编号）。"""
    bot_id: str
    target: str
    goal: str = ""     # 状态消息上的短标题（任务名）
    want: str = ""     # 该显示的字（不带后面跳动的点）
    at: float = 0.0    # 上次排进发送队列的时间
    handle: str = ""
    frame: int = 0     # 跳动的点现在几个（frame % DOTS + 1）
    sent: str = ""     # 上次发出去的字（一样就不再改：有进度行时点不跳，进度没变就不白改一次）
    busy: bool = False   # 上一下还在发送队列里：这一下跳过，不往队列里堆
    rest: float = 0.0    # 下一下最早什么时候（按间隔排；被平台拒了就照它说的往后推）


@dataclass
class Bot:
    id: str
    name: str
    channel: Channel
    events: set[str] = field(default_factory=set)
    inbound: bool = True
    source: str = ""  # 哪个平台（Telegram、飞书……）：助手窗里标「来自 Telegram」；name 是你给它起的名字


class Notifier:
    """say(text) → (run_id, 结果)，同 LiveRunner.say；spoken() → 助手刚直接回的那句；
    approve(item_id) / reject(item_id)：审核（出错抛 KeyError / ValueError）。"""

    def __init__(self, say: Callable[[str], tuple[str, object]], spoken: Callable[[], object] = lambda: "",
                 approve: Callable[[int], object] | None = None, reject: Callable[[int], object] | None = None,
                 on_error: Callable[[str, str], None] | None = None,
                 came_from: Callable[[str, str], None] = lambda text, source: None,
                 log: MessageLog | None = None, recall: Callable[[str], str] | None = None,
                 undo: Callable[[str], str] | None = None, sticker_file: Callable[[str], str | None] | None = None,
                 login_link: Callable[[str, str, list[str], str], str | None] | None = None,
                 give_secrets: Callable[[str, dict], object] | None = None,
                 hold: Callable[[str], object] | None = None, secrets_in_chat: Callable[[], bool] = lambda: False):
        self.say, self.spoken, self.approve, self.reject, self.on_error = say, spoken, approve, reject, on_error
        # 要登录：局域网链接（帮手, 那件事, 要填哪几样, 网站）→ 网址；交账号密码给帮手；「回电脑前再弄」让问题多等一阵
        self.login_link, self.give_secrets, self.hold, self.secrets_in_chat = login_link, give_secrets, hold, secrets_in_chat
        self._login: notify_login.LoginAsk | None = None  # 最近一次要登录的提问（回序号、点按钮时对上）
        self._asks = OpenAsks()  # 发出去的提问哪些还等着答
        self._flows: dict[tuple[str, str], notify_login.SecretFlow] = {}  # 会话 → 正在一样一样回账号密码
        self.undo = undo                  # 改动编号 → 回给用户的一句（撤销了 / 撤销不了的原因）
        self.sticker_file = sticker_file  # 表情包地址（页面取图用的）→ 本地图片；做不出来回 None
        self.came_from = came_from  # 这句话是从哪个聊天软件发来的（页面上标「来自 Telegram」，Bot.source）
        self.log = log        # 消息账：收发的消息都记下（编号、引用了哪条、属于哪件事），引用回复顺着找源头
        self.recall = recall  # run_id → 那件事的一句说明（目标、做成没有、为什么）
        self._asked_by: dict[str, str] = {}  # run_id → 派出它的那条消息的编号：助手的回复记成接着那条说的
        self.bots: dict[str, Bot] = {}
        self._origin: dict[str, tuple[str, str]] = {}  # run_id → (bot id, 会话)
        self._last_chat: tuple[str, str] | None = None  # 你最近在哪个会话里跟它说话：它主动说的、顺口问的、记忆更新发到这里
        self._talk_to: dict[str, tuple[str, str, str]] = {}  # run_id → (bot id, 会话, 你插的那句)：它回插话时回到这里
        self._status: dict[str, _Status] = {}  # run_id → 状态消息
        self._dots: threading.Thread | None = None  # 状态消息后面的点在跳（_dot_loop）
        self._lock = threading.Lock()
        self._out = Outbox(self._send, lambda bot_id: bot_id in self.bots, self._send_failed)

    # ---------- 渠道管理 ----------
    def put(self, bot: Bot) -> None:
        """加入或替换一个渠道；双向渠道开始收消息。"""
        old = self.bots.get(bot.id)
        if old is not None and old.channel is not bot.channel:
            old.channel.stop()
        with self._lock:
            self.bots[bot.id] = bot
        if bot.channel.two_way and (old is None or old.channel is not bot.channel):
            bot.channel.start(lambda m, bid=bot.id: self.heard(bid, m))

    def remove(self, bot_id: str) -> None:
        with self._lock:
            bot = self.bots.pop(bot_id, None)
        if bot is not None:
            bot.channel.stop()

    def close(self) -> None:
        """工作室关闭：还在改的状态消息改成一句说明（之后没人再改它），再停掉各渠道（没传完的上传也会说明）。"""
        with self._lock:
            left, self._status = list(self._status.values()), {}
        for st in left:
            bot = self.bots.get(st.bot_id)
            if bot is not None and st.handle:
                with suppress(Exception):
                    bot.channel.edit_status(st.target, st.handle, CUT_OFF)
        for bid in list(self.bots):
            self.remove(bid)

    def sending(self) -> bool:
        """还有消息在发 / 排着队（传视频可能要几分钟）：重启工作室前等它发完。"""
        return self._out.sending()

    # ---------- 推出去 ----------
    def publish(self, notice: Notice, only: str = "", skip: str = "", run_id: str = "") -> None:
        """异步发给订阅了这类事件的渠道（only：只发这一个；skip：跳过这一个；run_id：属于哪件事，记进消息账）。"""
        with self._lock:
            bots = [b for b in self.bots.values() if (b.id == only if only else notice.kind in b.events and b.id != skip)]
        for b in bots:
            self._out.put(b, notice, "", run_id)

    def _send(self, bot: Bot, notice: Notice | Callable[[], object], target: str, run_id: str) -> None:
        """真的发一条（发送线程里跑，outbox）。"""
        if callable(notice):  # 状态消息：发 / 改 / 换成结果，和别的消息排在同一个队列里，先后不乱
            sent = notice()
        elif target and hasattr(bot.channel, "reply"):
            sent = bot.channel.reply(target, notice)
        else:
            sent = bot.channel.send(notice)  # type: ignore[func-returns-value]
        self._logged(bot, target or str(getattr(bot.channel, "target", "") or ""), sent, run_id)

    def _send_failed(self, bot_id: str, why: str) -> None:
        if self.on_error is not None:
            self.on_error(bot_id, why)

    def _logged(self, bot: Bot, target: str, sent: object, run_id: str) -> None:
        """发出去的记进消息账（渠道回 [(编号, 内容摘要)]；拿不到编号的渠道不记）。"""
        if self.log is None or not target or not isinstance(sent, list):
            return
        for mid, text in sent:
            self.log.add(Logged(bot.id, target, str(mid), "bot", str(text), self._asked_by.get(run_id, ""), run_id))

    def _reply(self, bot_id: str, target: str, said: Notice | str, run_id: str = "") -> None:
        bot = self.bots.get(bot_id)
        if bot is not None and said:
            self._out.put(bot, said if isinstance(said, Notice) else Notice("reply", "", said), target, run_id)

    def _sticker(self, stk: object) -> str:
        """这句配的表情包（页面用的 {src, alt}）→ 本地图片路径；没配、做不出来回空。"""
        src = stk.get("src") if isinstance(stk, dict) else ""
        if not src or self.sticker_file is None:
            return ""
        try:
            return self.sticker_file(str(src)) or ""
        except Exception:  # noqa: BLE001 —— 表情包发不出来不影响回答
            return ""

    # ---------- 状态消息 ----------
    def _editable(self, bot_id: str) -> bool:
        bot = self.bots.get(bot_id)
        return bot is not None and bool(getattr(bot.channel, "EDITS", False))

    def _show_status(self, run_id: str, text: str) -> None:
        """状态消息改成 text（后面的点自己跳）：还没发出去就马上发，发出去了由跳点那一下带上新字。"""
        text = text.removesuffix("…")  # 「思考中…」：省略号换成跳动的点
        with self._lock:
            st = self._status.get(run_id)
            if st is None or st.want == text:
                return
            st.want = text
            first = not st.handle and not st.busy
            st.frame = 0 if first else -1  # 换了字：点从一个重新数（跳点那一下先 +1）
            self._start_dots()
        if first:
            self._flush_status(run_id)

    def _start_dots(self) -> None:
        """跳点的线程（有状态消息时才转，全没了就停）。调用时拿着 self._lock。"""
        if self._dots is None or not self._dots.is_alive():
            self._dots = threading.Thread(target=self._dot_loop, daemon=True, name="notify-dots")
            self._dots.start()

    def _dot_loop(self) -> None:
        while True:
            time.sleep(DOT_TICK)
            with self._lock:
                if not self._status:
                    self._dots = None
                    return
                due = [r for r, st in self._status.items()
                       if st.handle and not st.busy and time.monotonic() >= st.rest]
            for run_id in due:
                self._flush_status(run_id, step=True)

    @staticmethod
    def _dotted(st: _Status) -> str:
        dots = "." * (st.frame % DOTS + 1)
        if "🟩" in st.want or "⬜" in st.want:  # 有进度条：方块往前走就看得出在动，不再加点
            return st.want
        head, sep, rest = st.want.partition("\n")  # 几行的（正在下载 / 名字）：点跟在第一行后面
        return head + dots + sep + rest

    def _flush_status(self, run_id: str, step: bool = False) -> None:
        """把状态消息改成现在该显示的字 + 点（step：点往前跳一格）。"""
        with self._lock:
            st = self._status.get(run_id)
            if st is None or st.busy:
                return
            st.frame += 1 if step else 0
            text = self._dotted(st)
            if st.handle and text == st.sent:
                return
            st.busy, st.at, st.sent = True, time.monotonic(), text
        bot = self.bots.get(st.bot_id)
        if bot is None:
            st.busy = False
            return
        gap_of = getattr(bot.channel, "status_gap", None)
        gap = max(DOT_GAP, float(gap_of(st.target))) if callable(gap_of) else DOT_GAP

        def put() -> None:
            try:
                if st.handle:
                    bot.channel.edit_status(st.target, st.handle, text)
                else:
                    st.handle = bot.channel.post_status(st.target, text)
                st.rest = time.monotonic() + gap  # 从真发出去算起，间隔不会被排队挤短
            except RateLimited as e:  # 平台说太勤：照它说的等，再多等一个间隔；不算渠道出错
                st.rest = time.monotonic() + (e.retry_after or DOT_BACKOFF) + gap
                if not st.handle:
                    raise
            except Exception:  # 改状态被拒（别的原因）：点先停一会儿，不算渠道出错
                if not st.handle:
                    raise
                st.rest = time.monotonic() + DOT_BACKOFF
            finally:
                st.busy = False
        put.dot = True  # type: ignore[attr-defined]  # 只是改状态消息的字：重启前不用等它
        self._out.put(bot, put, st.target, run_id)

    def _end_status(self, run_id: str, notice: Notice) -> bool:
        """做完了：状态消息换成结果。没有状态消息回 False（照常回复）。"""
        with self._lock:
            st = self._status.pop(run_id, None)
        if st is None:
            return False
        bot = self.bots.get(st.bot_id)
        if bot is None:
            return True

        def put() -> object:
            if st.handle:
                return bot.channel.finish_status(st.target, st.handle, notice)
            return bot.channel.reply(st.target, notice)
        self._out.put(bot, put, st.target, run_id)
        return True

    @staticmethod
    def _status_text(st: _Status, payload: dict) -> str:
        phase = str(payload.get("phase", ""))
        head = PHASES.get(phase, PHASES["think"])
        step = _without_attached(str(payload.get("text", ""))).strip()
        short = _short_of(payload) or st.goal
        if phase == "wait" and payload.get("verb"):  # 后台活：和上传、分割一个排法
            got = payload.get("progress") or {}
            got = got if isinstance(got, dict) else {}
            return job_lines(str(payload["verb"]), _without_attached(str(payload.get("subject") or "")),
                             payload.get("count"), got.get("pct"), str(got.get("text") or ""))
        if phase in ("act", "wait") and step:
            got = payload.get("progress") or {}  # 别的带进度的一步（读评论、找片段…）：同一个排法，只是没有名字那行
            got = got if isinstance(got, dict) else {}
            return job_lines(f"{head}：{step}", "", None, got.get("pct"), str(got.get("text") or ""))
        return f"{head}：{short}" if phase == "plan" and short else f"{head}…"

    def origin_of(self, run_id: str) -> tuple[str, str] | None:
        """这件事是从哪个机器人的哪个会话派来的；在助手窗口里说的是 None。"""
        return self._origin.get(run_id)

    def restore_origin(self, run_id: str, bot: str, chat: str) -> None:
        """重启后接着做的事：结果照样发回派它来的那个会话。"""
        self._origin[run_id] = (bot, chat)

    def event(self, kind: str, payload: dict) -> None:
        """助手的事件：ask（提问）、end（一件事结束）、working（确定要干活）、recording（一局录像）等。"""
        run_id = str(payload.get("run_id", ""))
        origin = self._origin.get(run_id)
        if kind == WORKING:
            # 助手给的短标题；还没给就先只写「规划中…」，不把原话或长目标截一段放上去
            short = _short_of(payload)
            if origin is None:
                return
            if not self._editable(origin[0]):  # 改不了已发的消息：只说一句
                bot = self.bots.get(origin[0])
                if bot is not None and not getattr(bot.channel, "SAYS_START", True):
                    return
                said = short or _goal_of(payload) or _without_attached(str(payload.get("title", ""))).strip()
                self._reply(*origin, f"开始做：{brief(said)}" if said else "开始做了。", run_id=run_id)
                return
            with self._lock:
                if run_id not in self._status:  # 收到时就发了「思考中」的话接着改它
                    self._status[run_id] = _Status(origin[0], origin[1], short)
                self._status[run_id].goal = short
            self._show_status(run_id, f"{PHASES['plan']}：{short}" if short else f"{PHASES['plan']}…")
            return
        if kind == STATUS:
            if self._login is not None and self._login.run_id == run_id:  # 答过了、接着干活：不再按登录选项对
                self._login = None
            self._asks.close(run_id)
            st = self._status.get(run_id)
            if st is not None:
                self._show_status(run_id, self._status_text(st, payload))
            return
        if kind == "end":
            self._asks.close(run_id, ended=True)
            if self._login is not None and self._login.run_id == run_id:
                self._login = None
            # text：回答（Markdown）；body：回答 + 卡片转成的正文；images / videos：卡片里的图和视频（本地路径）
            answer = str(payload.get("text") or "")
            body = str(payload.get("body") or answer)
            media = {"images": tuple(payload.get("images") or ()), "videos": tuple(payload.get("videos") or ())}
            if origin is not None:  # 从聊天软件派来的：结果回到那个会话；要给用户的文件（attachments）只发到这里
                self._origin.pop(run_id, None)
                sent = attachments(payload.get("attachments") or (), media["videos"])
                mine = str(payload.get("reply_body") or body)  # 文件本身跟着发过去，正文里不再列
                sticker = self._sticker(payload.get("sticker"))
                said, rest = split_answer(answer, mine, bool(sticker))
                result = Notice("reply", "", plain(answer) or "做完了。", body=rest or ("" if said else "做完了。"),
                                images=media["images"], bubbles=said, sticker=sticker,
                                buttons=tuple(Button(str(b.get("label", "")), str(b.get("reply", "")))
                                              for b in payload.get("buttons") or []), **sent)
                if not self._end_status(run_id, result):  # 有状态消息就换成结果
                    self._reply(*origin, result, run_id=run_id)
            if payload.get("task") and payload.get("status") in (DONE, FAILED):
                status = payload["status"]
                sec = payload.get("seconds")
                title = ("做完了：" if status == DONE else "没做成：") + str(payload.get("title", ""))
                took = f"\n\n{took_line(float(sec))}" if sec and status == DONE else ""
                self.publish(Notice(status, title, (plain(answer) + took).strip(), body=(body + took).strip(), **media),
                             skip=origin[0] if origin else "", run_id=run_id)
            return
        if kind == TALK:  # 它回你的插话：回到你插话的那个会话（在窗口里插的话不发）
            with self._lock:
                to = self._talk_to.get(run_id)
                if to is None or to[2] != str(payload.get("you", "")):
                    return
                self._talk_to.pop(run_id, None)
            sticker = self._sticker(payload.get("sticker"))
            said = str(payload.get("text") or "")
            parts = tuple(bubbles.for_chat_app(said, sticker=bool(sticker)))
            self._reply(to[0], to[1], Notice("reply", "", plain(without_mark(said)), body="" if parts else without_mark(said),
                                             bubbles=parts, sticker=sticker), run_id=run_id)
            return
        if kind in (MEMO, ASIDE, REACH):  # 不是哪件事的回答：你最近在聊天软件里跟它说话，就发到那个会话
            last = self._last_chat
            if last is None or not payload.get("to_chat"):
                return
            notice = away_notice(kind, payload, self._sticker(payload.get("sticker")))
            if notice is not None:
                self._reply(*last, self._asks.stamp(notice, ASIDE_ASK, str(payload.get("text") or "")))
            return
        if kind == "qr":  # 扫码登录：换了新码 / 扫好了
            notice = self._qr_notice(payload)
            if origin is not None:
                self._reply(origin[0], origin[1], notice, run_id=run_id)
            else:
                self.publish(notice, run_id=run_id)
            return
        if kind == ASK:
            question, options = str(payload.get("text", "")), list(payload.get("options") or [])
            lead, images = str(payload.get("lead") or ""), tuple(payload.get("images") or ())
            if notify_login.is_login(options):
                options = self._login_options(payload, options)
            if payload.get("qr"):  # 登录二维码放在问题前面，说怎么从相册扫
                path = str(payload["qr"])
                lead = "\n\n".join(x for x in (f"![](<{path}>)", lead) if x)
                images, question = (path, *images), f"{question}\n\n{notify_login.QR_HOW}"
            notice = asked(question, options, list(payload.get("questions") or []), str(payload.get("title", "")),
                           lead, images, tuple(payload.get("videos") or ()))
            if question.strip() or options or payload.get("questions"):
                notice = self._asks.stamp(replace(notice, run_id=run_id), run_id, str(payload.get("text", "")))
                if self._login is not None and notify_login.is_login(list(payload.get("options") or [])):
                    self._login.ask = self._asks.last
            if origin is not None:
                self._reply(origin[0], origin[1], notice, run_id=run_id)
            self.publish(notice, skip=origin[0] if origin else "", run_id=run_id)
            return
        self.publish(Notice(kind, str(payload.get("title", "")), str(payload.get("text", "")),
                            str(payload.get("link", "")), str(payload.get("image", ""))))

    def _login_options(self, payload: dict, options: list[dict]) -> list[dict]:
        """要登录的提问：选项换成聊天软件里做得到的办法，记下来好对上回答。"""
        kinds = notify_login.kinds_of(options)
        worker, run_id, site = str(payload.get("worker") or ""), str(payload.get("run_id") or ""), str(payload.get("site") or "")
        link = None
        if kinds and self.login_link is not None:
            with suppress(Exception):
                link = self.login_link(worker, run_id, kinds, site)
        changed = notify_login.for_chat(options, link, bool(kinds) and self.secrets_in_chat())
        self._login = notify_login.LoginAsk(run_id, worker, kinds, site, changed)
        return changed

    @staticmethod
    def _qr_notice(payload: dict) -> Notice:
        path = str(payload.get("image") or "")
        if payload.get("state") == "new" and path:
            return Notice(ASK, "", notify_login.QR_NEW, body=f"{notify_login.QR_NEW}\n\n![](<{path}>)", images=(path,))
        return Notice(ASK, "", notify_login.QR_SCANNED, body=notify_login.QR_SCANNED)

    def _login_heard(self, bot: Bot, bot_id: str, msg: Inbound) -> bool:
        """要登录时在聊天里回的话：一样一样回账号密码、选了聊天软件里的登录办法。处理了回 True（不交给助手）。"""
        key = (bot_id, msg.target)
        flow = self._flows.get(key)
        if flow is not None and flow.until < time.monotonic():
            self._flows.pop(key, None)
            flow = None
        if flow is not None:
            self._secret_step(bot, bot_id, msg, flow)
            return True
        ask = self._login
        if ask is None or msg.images or (msg.ask or self._asks.current() or ask.ask) != ask.ask:  # 答的是另一问
            return False
        i = choice.pick(msg.text, ask.options)
        if i is None:
            return False
        o = ask.options[i]
        if o.get("hold"):
            if self.hold is not None:
                with suppress(Exception):
                    self.hold(ask.worker)
            self._reply(bot_id, msg.target, notify_login.HOLD_REPLY)
            return True
        if o.get("phone"):  # 画不了链接按钮的渠道回了序号：把链接发过去
            self._reply(bot_id, msg.target, f"点这里在手机上输：{o.get('url', '')}\n{notify_login.PHONE_DETAIL}")
            return True
        if o.get("chat"):
            if getattr(bot.channel, "delete", None) is None:
                self._reply(bot_id, msg.target, notify_login.NO_DELETE)
                return True
            self._flows[key] = notify_login.SecretFlow(ask, list(ask.kinds))
            self._reply(bot_id, msg.target, notify_login.ASK_ONE.format(kind=ask.kinds[0]))
            return True
        return False

    def _secret_step(self, bot: Bot, bot_id: str, msg: Inbound, flow: notify_login.SecretFlow) -> None:
        """收到一样账号密码：先删掉那条消息，再问下一样；齐了交给帮手。这些话不进消息账、不交给模型。"""
        key = (bot_id, msg.target)
        delete = getattr(bot.channel, "delete", None)
        if delete is not None and msg.msg_id:
            with suppress(Exception):
                delete(msg.target, msg.msg_id)
        if notify_login.cancelled(msg.text):
            self._flows.pop(key, None)
            self._reply(bot_id, msg.target, notify_login.CANCELLED)
            return
        flow.got[flow.left.pop(0)] = msg.text.strip()
        if flow.left:
            self._reply(bot_id, msg.target, notify_login.ASK_ONE.format(kind=flow.left[0]))
            return
        self._flows.pop(key, None)
        try:
            if self.give_secrets is None:
                raise RuntimeError("这里收不了账号密码")
            self.give_secrets(flow.ask.worker, flow.got)
        except Exception as e:  # noqa: BLE001 —— 帮手已经不在等了
            self._reply(bot_id, msg.target, f"没交上：{e}")
            return
        self._login = None
        self._reply(bot_id, msg.target, notify_login.GOT_ALL)

    def review_added(self, item_id: int, to: str, draft: str, auto_at: str = "", need: str = "") -> None:
        """need：要用户自己拿主意的事（代聊的人约见面、要联系方式这些），写在标题上。
        auto_at：开了自动发的，几点发（「16:59」）；不用确认，只留拦下的办法。"""
        if auto_at:
            self.publish(Notice(REVIEW, f"{auto_at} 自动发给「{to}」", f"{draft}\n回复「不发 {item_id}」拦下",
                                body=f"{_quoted(draft)}\n\n回「不发 {item_id}」拦下",
                                buttons=(Button("先别发", f"不发 {item_id}"),)))
            return
        self.publish(Notice(REVIEW, f"「{to}」要你拿主意：{need}" if need else f"待审核 #{item_id}：发给「{to}」",
                            f"{draft}\n回复「发 {item_id}」照这样发，「不发 {item_id}」就不发",
                            body=f"{_quoted(draft)}\n\n回「发 {item_id}」照这样发，「不发 {item_id}」就不发",
                            buttons=(Button("照这样发", f"发 {item_id}"), Button("不发", f"不发 {item_id}"))))

    # ---------- 回过来 ----------
    def claim(self, bot_id: str, run_id: str, result: object, text: str) -> None:
        """不经过 heard、在渠道自己的界面里说的话（手机 App 的聊天页）：这件事的提问、结果和回话也回到这个渠道。"""
        self._last_chat = (bot_id, "")
        if not run_id or result == "queued":
            return
        with self._lock:
            if result is True:
                self._talk_to[run_id] = (bot_id, "", text)
                return
            self._origin[run_id] = (bot_id, "")
            while len(self._origin) > ORIGIN_KEEP:
                self._origin.pop(next(iter(self._origin)))

    def heard(self, bot_id: str, msg: Inbound) -> None:
        bot = self.bots.get(bot_id)
        if bot is None:
            return
        if not bot.inbound:
            self._reply(bot_id, msg.target, "这个机器人现在只推送：在 设置 › 推送 里打开「回过来」，就能在这里派活")
            return
        if (gone := self._asks.past(msg.text, msg.ask)) and (bot_id, msg.target) not in self._flows:
            return self._reply(bot_id, msg.target, gone)
        if self._login_heard(bot, bot_id, msg):  # 要登录时回的话（选登录办法、一样一样回账号密码）：这里就处理了
            return
        cmd = None if msg.images else COMMAND.match(msg.text)
        if cmd:  # /start /help 和不认识的命令：回说明，不当成派活
            known = cmd.group(1).lower() in ("start", "help")
            return self._reply(bot_id, msg.target, HELP if known else f"不认识「/{cmd.group(1)}」这个命令。\n\n{HELP}")
        m = UNDO_CMD.match(msg.text)
        if m and self.undo is not None:
            return self._reply(bot_id, msg.target, self.undo(m.group(1)))
        m = REVIEW_CMD.match(msg.text)
        if m and self.approve is not None and self.reject is not None:
            item = int(m.group(2))
            try:
                (self.approve if m.group(1) == "发" else self.reject)(item)
            except KeyError:
                return self._reply(bot_id, msg.target, f"没有 #{item} 这一条")
            except ValueError as e:
                return self._reply(bot_id, msg.target, str(e))
            return self._reply(bot_id, msg.target, f"#{item} " + ("已批准，排队发送" if m.group(1) == "发" else "不发了"))
        text = msg.text
        if msg.images:  # 发来的图：编号写在话后面，助手看了才知道图里是什么
            text = (text or "看看这张图") + "（" + "，".join(ATTACHED + rel for rel in msg.images) + "）"
        if msg.quote:  # 引用回复：引的那条写在话前面，再顺着消息账往上补「前情」（更早几层、对上的那件事）
            found = quote_chain.walk(self.log, bot_id, msg.target, msg.reply_to)
            text = quoted_head(msg.quote, msg.quote_by) + quote_chain.prelude(found, msg.chain, self.recall) + text
        self._heard_log(bot_id, msg)
        self.came_from(text, bot.source or bot.name)
        self._last_chat, chat_ask = (bot_id, msg.target), f"{bot_id}|{msg.target}"
        self._asks.close(chat_ask)  # 总管在这里反问过的：这句就是回答，或者说了别的
        self._asks.last = ""
        try:
            run_id, result = self.say(text)
        except Exception as e:  # noqa: BLE001 —— 助手没接上
            return self._reply(bot_id, msg.target, f"没派成：{e}")
        if run_id:
            self._heard_log(bot_id, msg, str(run_id))
        if result in ("answered", "asked"):
            got = self.spoken()
            got = got if isinstance(got, tuple) else (got,)  # (话, 选项, 表情包)，后两样可以没有
            text, options, stk = got[0], (got[1] if len(got) > 1 else []), (got[2] if len(got) > 2 else None)
            if options:
                question = self._asks.stamp(asked(without_mark(text), options), chat_ask, without_mark(text))
                return self._reply(bot_id, msg.target, question, run_id=str(run_id or ""))
            sticker = self._sticker(stk)
            parts = tuple(bubbles.for_chat_app(text, sticker=bool(sticker)))
            return self._reply(bot_id, msg.target, Notice("reply", "", plain(without_mark(text)),
                                                          body="" if parts else without_mark(text),
                                                          bubbles=parts, sticker=sticker), run_id=str(run_id or ""))
        if run_id and result is not True:
            with self._lock:
                self._origin[str(run_id)] = (bot_id, msg.target)
                while len(self._origin) > ORIGIN_KEEP:
                    self._origin.pop(next(iter(self._origin)))
        if result is False:  # 新的一件事：不先回「收到」；能改消息的渠道先出一条「思考中」，答好了换成回答
            if run_id and self._editable(bot_id):
                with self._lock:
                    self._status[str(run_id)] = _Status(bot_id, msg.target)
                self._show_status(str(run_id), f"{PHASES['think']}…")
            return
        if result is True:  # 交给了在干活的帮手（插话、回答它的问题）：同窗口，不回「收到」；它真回了一句再发（talk 事件）
            if run_id:
                with self._lock:
                    self._talk_to[str(run_id)] = (bot_id, msg.target, text)
            return
        self._reply(bot_id, msg.target, ACK.get(result, "收到。"))


    def _heard_log(self, bot_id: str, msg: Inbound, run_id: str = "") -> None:
        """收到的话记进消息账（run_id：它派出的那件事，有了再补上）。"""
        if self.log is not None and msg.msg_id:
            words = msg.text or ("[图片]" if msg.images else "")
            self.log.add(Logged(bot_id, msg.target, msg.msg_id, "user", words, msg.reply_to, run_id))
            if run_id:
                with self._lock:
                    self._asked_by[run_id] = msg.msg_id
                    while len(self._asked_by) > ORIGIN_KEEP:
                        self._asked_by.pop(next(iter(self._asked_by)))


def split_answer(answer: str, body: str, sticker: bool = False) -> tuple[tuple[str, ...], str]:
    """干活的结果回到派活的会话：回答按气泡拆开（和助手窗口一样），后面卡片转来的正文照旧。
    回 (气泡, 剩下的正文)；正文不是以回答开头（对不上）就不拆。sticker：有表情包，留它的位置。"""
    head = answer.strip()
    if not head or not body.startswith(head):
        return ((STICKER_MARK,) if sticker else ()), body
    return tuple(bubbles.for_chat_app(head, task=True, sticker=sticker)), body[len(head):].strip()


def _without_attached(text: str) -> str:
    """去掉跟在话后面的「（附图：截图编号 …）」和写在前面的引用、前情。"""
    text = quote_chain.without_quote(text)
    at = text.find("（" + ATTACHED)
    return text[:at] if at >= 0 else text


def quoted_head(quote: str, by: str = "") -> str:
    """引用的那条 → 写在用户话前面的一段：（引用助手说的：「…」）。"""
    q = " ".join(quote.split())
    if len(q) > QUOTE_MAX:
        q = q[:QUOTE_MAX] + "…"
    who = {"bot": "助手说", "user": "我自己说"}.get(by, "")
    return f"（引用{who}的：「{q}」）"


def _quoted(text: str) -> str:
    return "\n".join("> " + line if line else ">" for line in text.split("\n"))


def asked(question: str, options: list[dict], questions: list[dict] | None = None, doing: str = "",
          lead: str = "", images: tuple[str, ...] = (), videos: tuple[str, ...] = ()) -> Notice:
    """助手问你：选项一项一个按钮（点了等于回序号），正文里也列出来；几道题的写成文字按顺序回。
    text 是没有按钮时的纯文本（回序号），body 是带排版的正文。
    lead：问之前窗口里新出现的卡片（写好的帖子、一组图、挑视频…），放在问题前面，图和视频跟着发。"""
    got = _asked(question, options, questions, doing)
    if not lead.strip():
        return got
    if not question.strip() and not options and not questions:  # 只有卡片（挑视频）：卡片自己说怎么回
        return Notice(ASK, got.title, without_images(lead), body=lead, images=images, videos=videos)
    return Notice(ASK, got.title, "\n\n".join(x for x in (without_images(lead), got.text) if x.strip()),
                  body="\n\n".join((lead, got.markdown)), images=images, videos=videos, buttons=got.buttons)


YES_NO = ("好", "不用")
_WH = re.compile(r"什么|哪|谁|几|多少|怎么|为什么|还是|要的")  # 不是答「好 / 不用」的
_LEAVE = re.compile(r"要.*吗|([^是])不\1.*|.*(?:帮你|我来|我去|我就).+|.*(?:可以|行|好)吗|.*一下"
                    r"|(?:继续|同意|点|删|发|装|下载|打开|换|关|试)[^，,]{0,6}吗")


def asks_leave(question: str) -> bool:
    """最后一句是不是在问「要不要我这么做」（「要我帮你点同意吗？」「点不点？」）：答一个「好」或「不用」就行。"""
    text = question.strip()
    if not text.endswith(("？", "?")):
        return False
    last = re.split(r"[。！!？?；;\n]", text.rstrip("？? "))[-1].strip()
    if _WH.search(last):
        return False
    return any(_LEAVE.fullmatch(x) for x in (last, re.split(r"[，,]", last)[-1].strip()))


def _asked(question: str, options: list[dict], questions: list[dict] | None, doing: str) -> Notice:
    tail = f"在做：{doing}" if doing else ""
    if questions:
        text = choice.questions_text(question, questions)
        return Notice(ASK, "助手问你", "\n".join(x for x in (text, tail) if x),
                      body="\n\n".join(x for x in (text.replace("\n", "  \n"), tail) if x))
    if not options:
        return Notice(ASK, "助手问你", "\n".join(x for x in (question, tail, "直接回复这条消息就是回答") if x),
                      body="\n\n".join(x for x in (question, tail, "直接回复就是回答") if x),
                      buttons=tuple(Button(x, x, quick=True) for x in YES_NO) if asks_leave(question) else ())
    rec = choice.recommends(options)
    lines = [f"{i}. **{o['title']}**" + ("（推荐）" if i - 1 == rec else "") + (f"：{o['detail']}" if o.get("detail") else "")
             for i, o in enumerate(options, 1)]
    buttons = tuple(Button(_label(f"{i}. {o['title']}" + (" ⭐" if i - 1 == rec else "")), str(i), str(o.get("url") or ""))
                    for i, o in enumerate(options, 1))
    body = "\n\n".join(x for x in (question, "\n".join(lines), tail, "点下面的按钮，或者直接回复") if x)
    return Notice(ASK, "助手问你", "\n".join(x for x in (choice.as_text(question, options), tail) if x),
                  body=body, buttons=buttons)


MEMO_VERBS = {"add": "记住", "update": "改了", "forget": "忘了"}  # 同窗口的「记忆更新」卡片


def memo_body(changes: list[dict]) -> str:
    """记忆更新：一条一行，同窗口卡片（记住 / 改了，旧的划掉 / 忘了）。"""
    lines = []
    for c in changes:
        op, content, before = str(c.get("op", "add")), str(c.get("content", "")), str(c.get("before") or "")
        if op == "update" and before:
            lines.append(f"- **改了**：~~{before}~~ → {content}")
        elif op == "forget":
            lines.append(f"- **忘了**：~~{content}~~")
        else:
            lines.append(f"- **{MEMO_VERBS.get(op, '记住')}**：{content}")
    return "**记忆更新**\n" + "\n".join(lines) if lines else ""


def away_notice(kind: str, payload: dict, sticker: str = "") -> Notice | None:
    """不属于哪件事的几样（记忆更新、顺口问、主动说）→ 发到聊天会话的消息；没内容回 None。"""
    if kind == MEMO:
        body = memo_body(list(payload.get("changes") or []))
        return Notice("reply", "", without_images(body).replace("**", "").replace("~~", ""), body=body) if body else None
    text = str(payload.get("text") or "")
    if kind == ASIDE:
        return asked(text, list(payload.get("options") or [])) if text else None
    parts = tuple(bubbles.for_chat_app(text, sticker=bool(sticker)))
    return Notice("reply", "", plain(without_mark(text)), body="" if parts else without_mark(text),
                  bubbles=parts, sticker=sticker) if text else None


def _label(text: str) -> str:
    return text if len(text) <= LABEL_MAX else text[:LABEL_MAX - 1] + "…"


VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v")  # 当视频发（聊天里能直接播）；别的都当文件


def attachments(paths, videos: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    """要发给用户的文件 → videos / files 两组（和卡片里本来就有的视频合在一起，去重），按名字自然排序。"""
    vids, files = list(videos), []
    for p in paths:
        p = str(p)
        if p in vids or p in files:
            continue
        (vids if p.lower().endswith(VIDEO_SUFFIXES) else files).append(p)
    return {"videos": tuple(sorted(vids, key=natural_key)), "files": tuple(sorted(files, key=natural_key))}


def natural_key(path: str) -> list:
    """按名字自然排序（数字按大小：第2集在第10集前面），一部剧的几集按集数先后发。"""
    name = path.rsplit("/", 1)[-1]
    return [(0, int(x), "") if x.isdigit() else (1, 0, x.casefold()) for x in re.split(r"(\d+)", name) if x]
