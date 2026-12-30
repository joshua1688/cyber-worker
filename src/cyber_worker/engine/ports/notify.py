"""通知渠道端口（notification channel）：把事件推到聊天软件，双向渠道还能收用户回复（inbound message）。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

# 事件类型（event kind）
ASK, REVIEW, DONE, FAILED, LIVE, RECORDING = "ask", "review", "done", "failed", "live", "recording"
KINDS = (ASK, REVIEW, DONE, FAILED, LIVE, RECORDING)


@dataclass(frozen=True)
class Button:
    """消息下面的一个按钮（quick reply）：点了等于用户回了 reply 这句话。渠道画不了按钮时写成文字让人回。
    url：点了打开这个网址（链接按钮）；渠道画不了链接按钮时当普通按钮，回 reply。"""
    label: str
    reply: str
    url: str = ""
    ask: str = ""  # 属于哪一问（open_asks）：渠道点按钮时能带数据的，原样带回来
    quick: bool = False  # 只是省得打字（「好」「不用」）：画不了按钮的渠道不提它


@dataclass(frozen=True)
class Notice:
    """一条推送。text 是纯文本兜底（fallback text），每个渠道都认；body 是带排版的正文（Markdown，CommonMark / GFM 子集），
    各渠道的渲染器（renderer）按自己支持的格式转换，转不了的退回 text。"""
    kind: str
    title: str
    text: str = ""
    link: str = ""
    image: str = ""  # 本地图片路径（录像缩略图）；渠道不支持图片时忽略
    body: str = ""   # Markdown 正文；空 = 只有 text
    images: tuple[str, ...] = ()  # 本地图片路径，按顺序
    videos: tuple[str, ...] = ()  # 本地视频路径；渠道放不下（超过大小上限）就发封面 + 一句说明
    files: tuple[str, ...] = ()   # 本地文件路径（当文件 / 附件发，document）；放不下或渠道发不了就一句说明
    buttons: tuple[Button, ...] = ()
    # 回答拆成的几条消息（Markdown，engine/voice/bubbles）：像真人连着发几条，一条一个气泡，先发这些、再发 body
    bubbles: tuple[str, ...] = ()
    sticker: str = ""  # 表情包（本地图片路径）：发在 bubbles 里 STICKER_MARK 那条的位置，不套气泡
    run_id: str = ""   # 提问（ask）属于哪件事：答过了，能收回通知的渠道（手机 App）就收掉

    @property
    def markdown(self) -> str:
        """正文（Markdown）：没有排版正文时就是纯文本。"""
        return self.body or ("" if self.bubbles else self.text)  # 有 bubbles 时 text 只是它们的纯文本兜底

    @property
    def whole(self) -> str:
        """气泡 + 正文，一整段（只能发一条的渠道用）。"""
        return "\n\n".join(x for x in (*self.bubbles, self.markdown) if x.strip())

    @property
    def pictures(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(([self.image] if self.image else []) + list(self.images)))


@dataclass(frozen=True)
class Inbound:
    """用户在聊天软件里发来的一句话。target：回复要发到哪（会话 / 用户 id），由渠道自己解释。
    images：一起发来的图，已经存进图片库（截图编号，相对图片库的路径）；引用的那条里的图也放在这里。"""
    text: str
    target: str = ""
    images: tuple[str, ...] = ()
    quote: str = ""      # 用户引用回复的那条（只选了一段时就是那一段）；图、视频、文件写成「[图片]」「[视频：名字]」
    quote_by: str = ""   # 引用的是谁的：bot（助手发的）、user（用户自己的）、空（渠道没说）
    msg_id: str = ""     # 这条消息在平台上的编号（记进消息账，以后被引用时认得出）
    reply_to: str = ""   # 引用的那条的编号：顺着消息账往上找到源头
    chain: tuple[tuple[str, str], ...] = ()  # 平台自己给的更早几层（谁的, 说了什么），从最早的起；消息账里没有时用
    ask: str = ""        # 点的是哪一问的按钮（Button.ask）；自己打的字是空的


@dataclass(frozen=True)
class Logged:
    """消息账里的一条：聊天软件里收到的、助手发出去的消息。"""
    bot: str
    chat: str
    msg_id: str
    by: str              # user / bot
    text: str
    reply_to: str = ""   # 它引用的那条的编号
    run_id: str = ""     # 属于助手的哪件事（收到的话派出的那件、发出去的结果来自的那件）
    at: float = 0.0


class MessageLog(Protocol):
    """消息账（message ledger）：平台只给一层引用，自己记下才能顺着找到源头。"""

    def add(self, item: Logged) -> None: ...

    def get(self, bot: str, chat: str, msg_id: str) -> Logged | None: ...


class NotifyError(Exception):
    """推送失败；消息是给用户看的一句话（怎么修）。"""

    partial = False  # 这条消息已经发出去了一部分：不能整条重发


class Unreached(NotifyError):
    """没连上平台，肯定没送到：可以放心再发。"""


class RateLimited(NotifyError):
    """平台说发 / 改得太勤了（HTTP 429）：retry_after 秒以后再来。"""

    def __init__(self, message: str, retry_after: float = 0.0):
        super().__init__(message)
        self.retry_after = retry_after


class Channel(Protocol):
    two_way: bool

    def send(self, notice: Notice) -> None: ...  # 失败抛 NotifyError

    def start(self, on_message: Callable[[Inbound], None]) -> None: ...  # 双向渠道开始收消息；仅推送的渠道什么都不做

    def stop(self) -> None: ...

    @property
    def state(self) -> tuple[str, str]: ...  # (connected | binding | error | off, 说明)
