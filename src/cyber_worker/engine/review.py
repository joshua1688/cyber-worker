"""待审队列的业务：放进去、用户点头或不发、点头的交给助手去发，发完记结果。

用户在审核页点了「确认发送」，那段字就是他亲口确认的，所以交给助手时写成「给某某发：……」：
发送前照样核对对象（不是那个人就不发），同样的内容只发一次，这些规矩都在 planner.check 里，不因为审核过就放松。
"""

from __future__ import annotations

import datetime
import json
import logging
import random
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cyber_worker.engine.ports.review import ReviewItem, ReviewQueue
from cyber_worker.engine.voice import platforms
from cyber_worker.engine.voice.occasions import WRITTEN

log = logging.getLogger(__name__)
REASONS = ("不该回", "不像我", "跳过")
FEEDBACK = 8  # 每次给模型几条用户的处理结果
POLL = 2.0  # 多久看一次有没有要发的、发的那件做完没有
GAP_MIN, GAP_MAX = 8.0, 20.0  # 同一个应用里两次发送之间随机隔几秒：一条接一条连着发不像人
GAP_PER_RECENT = 4.0  # 最近 RECENT 秒里每多发一条，再多隔几秒
RECENT = 30 * 60
GAP_CAP = 90.0


def now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def meta_of(item: ReviewItem) -> dict:
    try:
        got = json.loads(item.meta) if item.meta else {}
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def when_of(text: str, clock: datetime.datetime | None = None) -> str:
    """「20:00」「2026-12-11 08:30」→ 什么时候发（ISO）；只写几点几分、今天已经过了的就是明天。认不出抛 ValueError。"""
    now_ = clock or datetime.datetime.now()
    raw = text.strip().replace("：", ":").replace("T", " ")
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", raw)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if h > 23 or mi > 59:
            raise ValueError(f"「{text}」不是一个时间")
        at = now_.replace(hour=h, minute=mi, second=0, microsecond=0)
        if at <= now_:
            at += datetime.timedelta(days=1)
        return at.isoformat(timespec="seconds")
    try:
        at = datetime.datetime.fromisoformat(raw)
    except ValueError as e:
        raise ValueError(f"「{text}」认不出是什么时候：写 20:00 或 2026-12-11 08:30") from e
    if at <= now_:
        raise ValueError(f"{at:%m-%d %H:%M} 已经过了")
    return at.isoformat(timespec="seconds")


def _media_line(meta: dict) -> str:
    files = [m for m in meta.get("media") or [] if isinstance(m, dict) and m.get("path")]
    if not files:
        return ""
    kinds = {m.get("kind") for m in files}
    word = "图片和视频" if len(kinds) > 1 else "视频" if "video" in kinds else "图片"
    # 写完整路径：相对路径（user_data/…）在选文件框里被当成从家目录算，找不到
    return f"，配{word}（按这个顺序，从本机选这几个文件）：" + "、".join(full_path(str(m["path"])) for m in files)


def full_path(path: str) -> str:
    return str(Path(path).expanduser().resolve())


def instruction(item: ReviewItem) -> str:
    """交给助手的话：用户确认过的内容，一字不改。回复某句话时把那句写上，助手才知道是回帖、回评论还是发私信。
    评论写清是谁发的哪条（发之前找到那一条核对），朋友圈、发帖写清标题、正文、话题、配的文件。"""
    where = f"打开{item.app}，" if item.app else ""
    meta = meta_of(item)
    occasion = meta.get("occasion")
    text = (item.final or item.draft).strip()  # final 是一个空格 = 用户把字删光了（只发图）
    if occasion == "comment":
        return f"{where}在「{item.to}」发的那条（「{item.said[:60]}」）下面评论：{text}"
    if occasion in ("moments", "post"):
        place = "发朋友圈" if occasion == "moments" else f"发帖到{meta.get('platform') or item.app or '这个平台'}"
        parts = [f"{where}{place}"]
        if meta.get("title"):
            parts.append(f"标题：{meta['title']}")
        parts.append(f"正文：{text}" if text else "不配字")
        if meta.get("tags"):
            parts.append("话题：" + platforms.tag_text(platforms.find(str(meta.get("platform") or "")), meta["tags"]))
        if meta.get("audience"):  # 谁能看：发的时候在平台的可见范围里选上
            parts.append(f"谁可以看：{meta['audience']}")
        return "，".join(parts) + _media_line(meta)
    to = item.to
    if item.app and to.startswith(item.app):  # 「练习朋友圈 · 王五」：应用名已经说过了
        to = to[len(item.app):].lstrip(" ·・-—:：") or to
    if item.said:
        return f"{where}回复「{to}」说的「{item.said}」：{text}"
    return f"{where}给「{to}」发：{text}"


class Review:
    """start：交给助手一句话，返回任务 id（助手正忙就抛异常，下次再试）；state：任务现在怎样（status、note）。"""

    def __init__(self, queue: ReviewQueue, start: Callable[..., str], state: Callable[[], dict | None],
                 sleep: Callable[[float], None] | None = None, clock: Callable[[], float] | None = None,
                 rng: random.Random | None = None, on_sent: Callable[[ReviewItem], None] | None = None,
                 still: Callable[[ReviewItem], bool] | None = None) -> None:
        self.queue, self._start, self._state = queue, start, state
        self._on_sent = on_sent or (lambda item: None)
        self._still = still or (lambda item: True)
        self._sleep = sleep or (lambda s: threading.Event().wait(s))
        self._stop = threading.Event()
        self._clock, self._rng = clock or time.monotonic, rng or random.Random()
        self._sent: dict[str, list[float]] = {}  # 应用 → 最近几次发完的时刻
        self._ready: dict[str, float] = {}  # 应用 → 最早什么时候能发下一条

    def gap(self, app: str) -> float:
        """这个应用刚发完一条：下一条要等多久。最近发得越多，隔得越久。"""
        t = self._clock()
        recent = [x for x in self._sent.get(app, []) if t - x < RECENT] + [t]
        self._sent[app] = recent
        wait = min(GAP_CAP, self._rng.uniform(GAP_MIN, GAP_MAX) + GAP_PER_RECENT * (len(recent) - 1))
        self._ready[app] = t + wait
        return wait

    def add(self, *, app: str, to: str, draft: str, said: str = "", why: str = "", flow: str = "",
            source: str = "assistant", meta: dict | None = None) -> int:
        held = bool(meta and meta.get("show_at"))
        return self.queue.add(ReviewItem(0, now(), source, app, to, draft, said, why, flow,
                                         status="held" if held else "pending",
                                         meta=json.dumps(meta, ensure_ascii=False) if meta else ""))

    def release(self) -> None:
        """留着的开头到点了：对方还在代聊（still）就放进待审，不然作废。"""
        wall = now()
        for item in self.queue.items(("held",)):
            if str(meta_of(item).get("show_at") or "") > wall:
                continue
            if self._still(item):
                self.queue.update(item.id, status="pending", created_at=wall)
            else:
                self.queue.update(item.id, status="rejected", reason="跳过", result="不再代聊了，这句开头没用上")

    def drop_held(self, who: str) -> None:
        """对方先来找你了：给她留着的开头不用了。"""
        for item in self.queue.items(("held",)):
            if meta_of(item).get("wingman") == who:
                self.queue.update(item.id, status="rejected", reason="跳过", result="她先来找你了，这句开头没用上")

    def approve(self, item_id: int, text: str | None = None, at_once: bool = False, at: str = "",
                edits: dict | None = None) -> ReviewItem:
        """代聊的条目带着「等几分钟再发」（跟对方回你的速度差不多，不秒回）；at_once = 用户点了「现在就发」；
        at = 定时发（when_of 认的写法）。text 不给就用卡片上改过的（final）或原稿；edits = 标题、话题、配的图和视频。"""
        item = self._pending(item_id)
        if edits:
            self.edit(item_id, **edits)
            item = self._pending(item_id)
        text = (item.final or item.draft if text is None else text).strip()
        meta = meta_of(item)
        if not text and not (meta.get("occasion") in ("moments", "post") and (meta.get("media") or meta.get("title"))):
            raise ValueError("内容是空的：写点什么，或者点「不发」")
        if at:
            after = when_of(at)
        else:
            wait = 0.0 if at_once else float(meta.get("wait_min") or 0)
            after = (datetime.datetime.now() + datetime.timedelta(minutes=wait)).isoformat(timespec="seconds") if wait else ""
        self.queue.update(item_id, status="approved", final=text or " ", decided_at=now(), send_after=after)
        return self.queue.get(item_id)

    def edit(self, item_id: int, text: str | None = None, title: str | None = None, tags: list | None = None,
             media: list | None = None) -> ReviewItem:
        """还没发的那条改一下（聊天卡片、审核页上改的字、标题、话题、配的图和视频）：存成 final，原稿留着学用户怎么改。
        media 只能是原来配的里面挑剩的，或者用户刚传上来的（allowed 那几样，路由先核对过）。"""
        item = self._pending(item_id)
        meta = meta_of(item)
        if title is not None:
            meta["title"] = title.strip()
        if tags is not None:
            meta["tags"] = [str(t).strip().lstrip("#＃") for t in tags if str(t).strip().lstrip("#＃")]
        if media is not None:
            meta["media"] = [m for m in media if isinstance(m, dict) and m.get("path") and m.get("kind") in ("image", "video")]
        fields: dict = {"meta": json.dumps(meta, ensure_ascii=False)}
        if text is not None:
            fields["final"] = text.strip() or " "  # 删光了也算改过：不退回原稿
        self.queue.update(item_id, **fields)
        return self.queue.get(item_id)

    def hurry(self, item_id: int) -> ReviewItem:
        """确认过、还在等几分钟再发的：不等了。"""
        item = self.queue.get(item_id)
        if item is None:
            raise KeyError(item_id)
        if item.status != "approved":
            raise ValueError("这条不在等着发")
        self.queue.update(item_id, send_after="")
        return self.queue.get(item_id)

    def reject(self, item_id: int, reason: str) -> ReviewItem:
        self._pending(item_id)
        if reason not in REASONS:
            raise ValueError(f"不发的理由只能是：{'、'.join(REASONS)}")
        self.queue.update(item_id, status="rejected", reason=reason, decided_at=now())
        return self.queue.get(item_id)

    def feedback(self, limit: int = FEEDBACK) -> str:
        """用户怎么处理你拟的回复：改过的（原稿 → 他改成的）、「不像我」的、「不该回」的。下次写回复照着学。"""
        lines = []
        for item in self.queue.items(("sent", "failed", "rejected", "approved", "sending"), limit=60):
            if item.edited:
                lines.append(f"- 你写「{item.draft}」，用户改成「{item.final}」")
            elif item.reason == "不像我":
                lines.append(f"- 你写「{item.draft}」，用户说不像自己说的话，这种说法别再用")
            elif item.reason == "不该回":
                lines.append(f"- 「{item.said or item.to}」这类用户觉得不该回")
            elif item.status == "sent":
                lines.append(f"- 你写「{item.draft}」，用户没改就发了")
            if len(lines) >= limit:
                break
        return "\n".join(lines)

    def _pending(self, item_id: int) -> ReviewItem:
        item = self.queue.get(item_id)
        if item is None:
            raise KeyError(item_id)
        if item.status != "pending":
            raise ValueError("这条已经处理过了")
        return item

    def tick(self) -> None:
        """留着的开头到点放出来；发完的记结果；没有在发的，就把最早通过的一条交给助手。"""
        self.release()
        sending = self.queue.items(("sending",))
        for item in sending:
            st = self._state()
            if not st or st.get("id") != item.run_id:
                self.queue.update(item.id, status="failed", result="去发的那次任务没了（可能被新任务顶掉了）")
                continue
            if st["status"] in ("running", "waiting", "starting", "queued"):
                return
            ok = st["status"] == "done"
            self.queue.update(item.id, status="sent" if ok else "failed",
                              result=str(st.get("result") or st.get("note") or st.get("error") or "")[:300])
            if ok:
                self._on_sent(item)
            self.gap(item.app)
        now_t = self._clock()
        # 最早通过的、它那个应用已经隔够了的；别的应用不用跟着等
        wall = now()
        item = next((x for x in reversed(self.queue.items(("approved",)))
                     if self._ready.get(x.app, 0) <= now_t and (not x.send_after or x.send_after <= wall)), None)
        if item is None:
            return
        try:
            text = instruction(item)
            # 评论、发帖、朋友圈每次内容都不同：告诉助手这是一次性的，别存成流程（存下来会把这次的正文重放出去）
            run_id = self._start(text, one_off=True) if meta_of(item).get("occasion") in WRITTEN else self._start(text)
        except Exception:  # noqa: BLE001 —— 助手正忙：过一会儿再交
            return
        self.queue.update(item.id, status="sending", run_id=run_id)

    def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("待审队列这一轮出错了")
            self._sleep(POLL)

    def stop(self) -> None:
        self._stop.set()
