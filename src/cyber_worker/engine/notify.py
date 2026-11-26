"""通知分发（notification dispatcher）：工作室的事件 → 各渠道（按每个渠道订阅的事件类型过滤）；
双向渠道收到的消息（inbound）→ 助手（等同在助手小窗里说话）或审核（「发 N」/「不发 N」）。
发送规则不变：从聊天软件派的活照样走助手的检查，模型自己写的、要发给别人的话照样先进审核。"""
from __future__ import annotations

import queue
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from cyber_worker.engine import choice
from cyber_worker.engine.ports.notify import ASK, DONE, FAILED, REVIEW, Channel, Inbound, Notice, NotifyError

REVIEW_CMD = re.compile(r"^\s*(不发|发)\s*#?(\d+)\s*$")
ORIGIN_KEEP = 200  # 记住多少个「从聊天软件派来的任务」，做完把结果回到那个会话

# say() 的第二个返回值 → 回给用户的一句
ACK = {False: "收到，开始做。", True: "收到。", "queued": "收到，手上这句回完就接着做。",
       "dispatched": "收到，另派了一个帮手去做。", "stopped": "好，停了。"}


@dataclass
class Bot:
    id: str
    name: str
    channel: Channel
    events: set[str] = field(default_factory=set)
    inbound: bool = True


class Notifier:
    """say(text) → (run_id, 结果)，同 LiveRunner.say；spoken() → 助手刚直接回的那句；
    approve(item_id) / reject(item_id)：审核（出错抛 KeyError / ValueError）。"""

    def __init__(self, say: Callable[[str], tuple[str, object]], spoken: Callable[[], str] = lambda: "",
                 approve: Callable[[int], object] | None = None, reject: Callable[[int], object] | None = None,
                 on_error: Callable[[str, str], None] | None = None):
        self.say, self.spoken, self.approve, self.reject, self.on_error = say, spoken, approve, reject, on_error
        self.bots: dict[str, Bot] = {}
        self._origin: dict[str, tuple[str, str]] = {}  # run_id → (bot id, 会话)
        self._lock = threading.Lock()
        self._out: queue.Queue = queue.Queue()
        threading.Thread(target=self._drain, daemon=True, name="notify-send").start()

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
        for bid in list(self.bots):
            self.remove(bid)

    # ---------- 推出去 ----------
    def publish(self, notice: Notice, only: str = "", skip: str = "") -> None:
        """异步发给订阅了这类事件的渠道（only：只发这一个；skip：跳过这一个）。"""
        with self._lock:
            bots = [b for b in self.bots.values() if (b.id == only if only else notice.kind in b.events and b.id != skip)]
        for b in bots:
            self._out.put((b, notice, ""))

    def _drain(self) -> None:
        while True:
            bot, notice, target = self._out.get()
            try:
                if target and hasattr(bot.channel, "reply"):
                    bot.channel.reply(target, notice.title)
                else:
                    bot.channel.send(notice)
            except NotifyError as e:
                if self.on_error is not None:
                    self.on_error(bot.id, str(e))
            except Exception as e:  # noqa: BLE001 —— 一个渠道出错不影响别的
                if self.on_error is not None:
                    self.on_error(bot.id, f"{type(e).__name__}: {e}")

    def _reply(self, bot_id: str, target: str, text: str) -> None:
        bot = self.bots.get(bot_id)
        if bot is not None and text:
            self._out.put((bot, Notice("reply", text), target))

    def event(self, kind: str, payload: dict) -> None:
        """助手的事件：ask（提问）、end（一件事结束）、recording（一局录像）等。"""
        run_id = str(payload.get("run_id", ""))
        origin = self._origin.get(run_id)
        if kind == "end":
            if origin is not None:  # 从聊天软件派来的：结果回到那个会话
                self._origin.pop(run_id, None)
                self._reply(*origin, payload.get("text") or "做完了。")
            if payload.get("task") and payload.get("status") in (DONE, FAILED):
                status = payload["status"]
                sec = payload.get("seconds")
                title = ("做完了：" if status == DONE else "没做成：") + str(payload.get("title", ""))
                text = str(payload.get("text", "")) + (f"\n用时 {sec} 秒" if sec and status == DONE else "")
                self.publish(Notice(status, title, text.strip()), skip=origin[0] if origin else "")
            return
        if kind == ASK:
            options, questions = list(payload.get("options") or []), list(payload.get("questions") or [])
            body = (choice.questions_text("", questions) if questions else
                    choice.as_text("", options).strip() if options else "")
            notice = Notice(ASK, f"助手问你：{payload.get('text', '')}",
                            (body + "\n" if body else "")
                            + f"在做：{payload.get('title', '')}\n直接回复这条消息就是回答")
            if origin is not None:
                self._reply(origin[0], origin[1], f"{notice.title}\n{notice.text}")
            self.publish(notice, skip=origin[0] if origin else "")
            return
        self.publish(Notice(kind, str(payload.get("title", "")), str(payload.get("text", "")),
                            str(payload.get("link", "")), str(payload.get("image", ""))))

    def review_added(self, item_id: int, to: str, draft: str) -> None:
        self.publish(Notice(REVIEW, f"待审核 #{item_id}：发给「{to}」",
                            f"{draft}\n回复「发 {item_id}」照这样发，「不发 {item_id}」就不发"))

    # ---------- 回过来 ----------
    def heard(self, bot_id: str, msg: Inbound) -> None:
        bot = self.bots.get(bot_id)
        if bot is None:
            return
        if not bot.inbound:
            self._reply(bot_id, msg.target, "这个机器人现在只推送：在 设置 › 推送 里打开「回过来」，就能在这里派活")
            return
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
        try:
            run_id, result = self.say(msg.text)
        except Exception as e:  # noqa: BLE001 —— 助手没接上
            return self._reply(bot_id, msg.target, f"没派成：{e}")
        if result in ("answered", "asked"):
            return self._reply(bot_id, msg.target, self.spoken())
        if run_id and result is not True:
            with self._lock:
                self._origin[str(run_id)] = (bot_id, msg.target)
                while len(self._origin) > ORIGIN_KEEP:
                    self._origin.pop(next(iter(self._origin)))
        self._reply(bot_id, msg.target, ACK.get(result, "收到。"))
