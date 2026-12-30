"""渠道基类：仅推送（push-only）与双向（two-way）。双向渠道第一次收到用户消息时绑定会话（target），之后主动推送发到这里。"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import suppress

from cyber_worker.engine.notify import job_lines, progress_line
from cyber_worker.engine.ports.notify import Inbound, Notice, NotifyError, RateLimited
from cyber_worker.engine.units import file_size, spoken_time

UPLOADING = "📤 正在上传"
CUT_TEXT = "⚠️ 上传被打断了（工作室重启了），回「重发」再试"
CUTTING = "✂️ 正在分段"  # 视频太大，切成几段发
UPLOAD_GAP = 1.2  # 渠道没说自己的间隔时，上传进度多久改一次
BIND_HINT = "给机器人发一句话就连好了"
WELCOME = "连好了。以后有事在这里找你，也可以直接在这里给我派活。"


class PushOnly:
    two_way = False

    def __init__(self):
        self._state = ("connected", "")

    @property
    def state(self) -> tuple[str, str]:
        return self._state

    def send(self, notice: Notice) -> None:
        try:
            self._send(notice)
        except NotifyError as e:
            self._state = ("error", str(e))
            raise
        self._state = ("connected", "")

    def _send(self, notice: Notice) -> None:
        raise NotImplementedError

    def start(self, on_message: Callable[[Inbound], None]) -> None:
        pass

    def stop(self) -> None:
        pass


class TwoWay:
    """target：已绑定的会话；on_bind(target)：第一次绑定时回调（工作室把它存进配置）。"""
    two_way = True

    def __init__(self, target: str = "", on_bind: Callable[[str], None] | None = None):
        self.target, self.on_bind = target, on_bind
        self._state = ("connected", "") if target else ("binding", BIND_HINT)
        self._stop = threading.Event()
        self._on_message: Callable[[Inbound], None] | None = None
        # 收到的图存进图片库：(内容, 扩展名) → 截图编号；工作室接上，没接就收不了图
        self.keep_image: Callable[[bytes, str], str] | None = None
        self._sent: list[tuple[str, str]] = []  # 这一次发出去的消息：(平台给的编号, 内容摘要)，记进消息账
        self._up: Uploading | None = None  # 正在传的视频 / 文件的进度（Uploading 自己挂上、传完摘掉）
        # 大视频切成几段：(视频, 每段上限字节[, progress=]) → 几段的路径（同一个临时文件夹）；没接就照旧说太大
        self.split_video: Callable[..., list[str]] | None = None
        self._captions: dict[str, tuple[str, str]] = {}  # 切出来的一段 → (片名, 「第 1 段（共 3 段）· 0分0秒 – 4分54秒」)
        self._piece_dirs: set[str] = set()

    @property
    def state(self) -> tuple[str, str]:
        return self._state

    def _set(self, state: str, text: str = "") -> None:
        self._state = (state, text)

    def send(self, notice: Notice) -> list[tuple[str, str]]:
        if not self.target:
            raise NotifyError(f"还没绑定：{BIND_HINT}")
        try:
            self._send_all(self.target, notice)
        except NotifyError as e:
            self._set("error", str(e))
            raise
        self._set("connected")
        return self._sent

    def reply(self, target: str, notice: Notice | str) -> list[tuple[str, str]]:
        """回复一条消息（发到这条消息来的会话）。回发出去的 (编号, 内容摘要)。"""
        self._send_all(target or self.target, notice if isinstance(notice, Notice) else Notice("reply", notice))
        return self._sent

    def _send_all(self, target: str, notice: Notice, into: str = "") -> None:
        """发一整条；半路出错的说明已经发出去了一部分（NotifyError.partial）。"""
        self._sent = []
        try:
            self._send_to(target, notice, **({"into": into} if into else {}))
        except NotifyError as e:
            e.partial = bool(self._sent)
            raise

    def _mark(self, r: dict | None, label: str) -> None:
        """平台回的消息（一条或一组）记下编号；拿不到编号就不记。"""
        result = (r or {}).get("result", r) if isinstance(r, dict) else r
        for item in result if isinstance(result, list) else [result]:
            mid = str((item or {}).get("message_id") or (item or {}).get("id") or "") if isinstance(item, dict) else ""
            if mid:
                self._sent.append((mid, label))

    def _upload_progress(self, sent: int, total: int) -> None:
        """multipart(progress=) 用：传大文件时把进度交给正在显示的 Uploading。"""
        if self._up is not None:
            self._up.progress(sent, total)

    # ---------- 状态消息（status message）：一条消息跟着进度改字，做完换成结果；EDITS 为真的渠道才有 ----------
    EDITS = False  # 能不能改已经发出去的消息

    def post_status(self, target: str, text: str) -> str:
        """发一条状态消息，回它的编号（之后改它用）。"""
        return self._post_text(target or self.target, text)

    def edit_status(self, target: str, handle: str, text: str) -> None:
        self._edit_text(target or self.target, handle, text)

    def finish_status(self, target: str, handle: str, notice: Notice) -> list[tuple[str, str]]:
        """做完了：状态消息换成结果（结果的第一段字改进去，后面的图、字照常发）。回发出去的 (编号, 内容摘要)。"""
        self._send_all(target or self.target, notice, into=handle)
        return self._sent

    def _split(self, paths, limit: int, up: Uploading | None = None, most: int | None = None) -> list[str]:
        """超过 limit 的视频换成切好的几段（每段接近上限、不超过）；切不了的原样留着（照旧说太大）。
        most：这个平台这次最多还能发几条；切开放不下的不切。"""
        import shutil
        from pathlib import Path
        out: list[str] = []
        for i, p in enumerate(paths):
            try:
                big = Path(p).stat().st_size > limit
            except OSError:
                big = False
            spare = None if most is None else most - len(out) - (len(paths) - i - 1)  # 给后面的视频各留一条
            if big and spare is not None and Path(p).stat().st_size > limit * spare:
                big = False
            if not big or self.split_video is None:
                out.append(p)
                continue
            if up is not None:
                up.cutting(p)
            try:
                pieces = (self.split_video(p, limit, progress=up.cut_progress) if up is not None
                          else self.split_video(p, limit))
            except Exception:  # noqa: BLE001 —— 切不了就照旧：封面 + 太大的说明
                pieces = []
            if pieces and spare is not None and len(pieces) > spare:
                shutil.rmtree(Path(pieces[0]).parent, ignore_errors=True)
                pieces = []
            if not pieces:
                out.append(p)
                continue
            self._captions.update(piece_captions(Path(p).stem, pieces))
            self._piece_dirs.add(str(Path(pieces[0]).parent))
            out += pieces
        if up is not None:
            up.total += len(out) - len(list(paths))
        return out

    def _done_pieces(self) -> None:
        """切出来的几段发完就删（只用来发，不留在视频库里）。"""
        import shutil
        for d in self._piece_dirs:
            shutil.rmtree(d, ignore_errors=True)
        self._piece_dirs.clear()
        self._captions.clear()

    def _post_text(self, target: str, text: str) -> str:
        raise NotImplementedError

    def _delete_text(self, target: str, handle: str) -> None:
        raise NotImplementedError

    def _edit_text(self, target: str, handle: str, text: str) -> None:
        raise NotImplementedError

    def _send_to(self, target: str, notice: Notice, into: str = "") -> None:
        raise NotImplementedError

    def _keep(self, data: bytes, ext: str) -> str:
        """存一张收到的图，回截图编号；存不了回空。"""
        if self.keep_image is None or not data:
            return ""
        try:
            return self.keep_image(data, ext)
        except (OSError, ValueError):
            return ""

    def _heard(self, text: str, target: str, images: tuple[str, ...] = (), quote: str = "", quote_by: str = "",
               msg_id: str = "", reply_to: str = "", chain: tuple[tuple[str, str], ...] = (), ask: str = "") -> None:
        """收到用户消息：没绑定就先绑定并发欢迎语，再交给分发器。"""
        if not self.target and target:
            self.target = target
            self._set("connected")
            if self.on_bind is not None:
                self.on_bind(target)
            if not text.strip().startswith("/"):  # /start 这类命令由分发器回说明，不再多发一句欢迎
                try:
                    self._send_to(target, Notice("reply", WELCOME))
                except NotifyError:
                    pass
        if self._on_message is not None and (text.strip() or images):
            self._on_message(Inbound(text.strip(), target, tuple(images), quote.strip(), quote_by,
                                     str(msg_id or ""), str(reply_to or ""), tuple(chain), ask))

    def start(self, on_message: Callable[[Inbound], None]) -> None:
        self._on_message = on_message
        self._stop.clear()
        threading.Thread(target=self._listen, daemon=True, name=f"notify-{type(self).__name__}").start()

    def _listen(self) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        self._stop.set()
        if self._up is not None:  # 工作室关了、还有没传完的：那条「上传中」改成说清楚，不让它一直卡着
            self._up.interrupt()


def uploads_first(seq: list) -> list:
    """有状态消息时先传视频 / 文件（进度写在状态消息里），字和图照原来的先后跟在后面；
    状态消息最后换成回答的第一段，所以回答还在视频上面。"""
    up = [x for x in seq if x[0] in ("videos", "files")]
    return up + [x for x in seq if x[0] not in ("videos", "files")] if up else seq


def eta_words(seconds: float) -> str:
    if seconds < 60:
        return f"还要 {max(1, round(seconds))} 秒"
    return f"还要 {round(seconds / 60)} 分钟"


def sizes_words(sent: int, total: int) -> str:
    """「7.2 / 11 MB」：单位一样只写一次。"""
    a, b = file_size(sent), file_size(total)
    return f"{a.rsplit(' ', 1)[0]} / {b}" if a.rsplit(" ", 1)[-1] == b.rsplit(" ", 1)[-1] else f"{a} / {b}"


class Uploading:
    """传视频 / 文件时的进度：「📤 上传中：第 2 个，共 3 个：「名字」」+ 进度条，一个个跟着改字。
    into：状态消息的编号，就写在它里面（之后它换成回答）；没有就另发一条，传完删掉。
    改不了已发消息的渠道、或者没什么要传的：什么都不做。发不出、改不了、删不掉都不影响传文件本身。"""

    def __init__(self, channel: TwoWay, target: str, total: int, into: str = ""):
        self.channel, self.target, self.total = channel, target, total
        self.n, self.handle, self.own = 0, into, not into
        self.head, self.began, self.shown_at, self.rest = "", 0.0, 0.0, 0.0
        gap_of = getattr(channel, "status_gap", None)
        self.gap = float(gap_of(target)) if callable(gap_of) else UPLOAD_GAP
        channel._up = self if total else None

    def __call__(self, path: str) -> None:
        from pathlib import Path
        self.n += 1
        # 「第几个 / 共几个」写成字：名字里常有「第02集」，光写「3/4」会被当成集数
        self.head = job_lines(UPLOADING, Path(path).stem, (self.n, self.total))
        self.began = time.monotonic()
        self.say(self.head)

    def cutting(self, path: str) -> None:
        """大视频要先切成几段：「✂️ 太大了，正在切成几段：「名字」」，之后 cut_progress 跟着改进度条。"""
        from pathlib import Path
        self.cut_name, self.began, self.shown_at = Path(path).stem, time.monotonic(), 0.0
        self.head = job_lines(CUTTING, self.cut_name)
        self.say(self.head)

    def cut_progress(self, pct: object, words: str = "", eta: object = None, count: object = None) -> None:
        """切视频的子进程报的进度：「✂️ 正在分段 2/3」/ 名字 / 进度条 / 还要几秒（先听一遍时小字写在找切点）。"""
        now = time.monotonic()
        if now - self.shown_at < self.gap or now < self.rest:
            return
        left = eta_words(float(eta)) if isinstance(eta, int | float) else ""
        self.say(job_lines(CUTTING, self.cut_name, count, pct, " · ".join(x for x in (words, left) if x)))

    def progress(self, sent: int, total: int) -> None:
        """边传边报：隔一个间隔（和状态消息一样，照平台的频率限制）改一次进度条。"""
        now = time.monotonic()
        if not total or now - self.shown_at < self.gap or now < self.rest or sent >= total:
            return
        spent = now - self.began
        left = spent / sent * (total - sent) if sent and spent > 1 else None
        words = " · ".join(x for x in (sizes_words(sent, total),
                                       eta_words(left) if left is not None else "") if x)
        self.say(f"{self.head}\n{progress_line(sent * 100 // total, words)}")  # head 已经是「正在上传 2/4」+ 名字

    def say(self, text: str) -> None:
        if not self.total or not getattr(self.channel, "EDITS", False):
            return
        self.shown_at = time.monotonic()
        try:
            if self.handle:
                self.channel._edit_text(self.target, self.handle, text)
            else:
                self.handle = self.channel._post_text(self.target, text)
        except RateLimited as e:
            self.rest = time.monotonic() + (e.retry_after or self.gap) + self.gap
        except (NotifyError, NotImplementedError, ValueError):
            pass

    def interrupt(self) -> None:
        """传到一半工作室关了：进度那条改成一句说明（之后没人再改它）。"""
        if self.handle:
            with suppress(NotifyError, NotImplementedError, ValueError):
                self.channel._edit_text(self.target, self.handle, CUT_TEXT)
        self.channel._up, self.handle = None, ""

    def close(self) -> None:
        self.channel._up = None
        if self.handle and self.own:
            try:
                self.channel._delete_text(self.target, self.handle)
            except (NotifyError, NotImplementedError, ValueError):
                pass
            self.handle = ""


def piece_captions(title: str, pieces: list[str]) -> dict[str, tuple[str, str]]:
    """切开的几段各配两行说明：片名，「第 1 段（共 3 段）· 0分0秒 – 4分54秒」（这段在整集里从几分到几分）。
    不写「1/3」：名字里常有「第02集」，会看成集数。时间用切的时候记下的 pieces.json（后一段开头可能重复几秒，
    不能拿时长累加）；没有就按各段时长累加，读不出时长的不写时间。"""
    import json
    from pathlib import Path

    from . import video_meta
    out, at, known = {}, 0.0, True
    try:
        spans = json.loads(Path(pieces[0]).with_name("pieces.json").read_text(encoding="utf-8")) if pieces else {}
    except (OSError, ValueError):
        spans = {}
    for i, q in enumerate(pieces, 1):
        line = f"第 {i} 段（共 {len(pieces)} 段）"
        if span := spans.get(Path(q).name):
            out[q] = (title, f"{line}· {spoken_time(span[0])} – {spoken_time(span[1])}")
            continue
        sec = (video_meta.seconds(q) or video_meta.meta(q).get("duration")) if known else None  # 带小数累加，不攒误差
        if sec:
            # 全角括号后不空格；不写「4:54」：Telegram 会把它变成这一段里的时间链接，和整集的时间对不上
            line += f"· {spoken_time(at)} – {spoken_time(at + sec)}"
            at += sec
        else:
            known = False  # 前面一段没时长，后面的起点也算不准
        out[q] = (title, line)
    return out
