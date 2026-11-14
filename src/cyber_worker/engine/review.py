"""待审队列的业务：放进去、用户点头或不发、点头的交给助手去发，发完记结果。

用户在审核页点了「确认发送」，那段字就是他亲口确认的，所以交给助手时写成「给某某发：……」：
发送前照样核对对象（不是那个人就不发），同样的内容只发一次，这些规矩都在 planner.check 里，不因为审核过就放松。
"""

from __future__ import annotations

import datetime
import logging
import random
import threading
import time
from collections.abc import Callable

from cyber_worker.engine.ports.review import ReviewItem, ReviewQueue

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


def instruction(item: ReviewItem) -> str:
    """交给助手的话：用户确认过的内容，一字不改。回复某句话时把那句写上，助手才知道是回帖、回评论还是发私信。"""
    where = f"打开{item.app}，" if item.app else ""
    to = item.to
    if item.app and to.startswith(item.app):  # 「练习朋友圈 · 王五」：应用名已经说过了
        to = to[len(item.app):].lstrip(" ·・-—:：") or to
    text = item.final or item.draft
    if item.said:
        return f"{where}回复「{to}」说的「{item.said}」：{text}"
    return f"{where}给「{to}」发：{text}"


class Review:
    """start：交给助手一句话，返回任务 id（助手正忙就抛异常，下次再试）；state：任务现在怎样（status、note）。"""

    def __init__(self, queue: ReviewQueue, start: Callable[[str], str], state: Callable[[], dict | None],
                 sleep: Callable[[float], None] | None = None, clock: Callable[[], float] | None = None,
                 rng: random.Random | None = None) -> None:
        self.queue, self._start, self._state = queue, start, state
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
            source: str = "assistant") -> int:
        return self.queue.add(ReviewItem(0, now(), source, app, to, draft, said, why, flow))

    def approve(self, item_id: int, text: str) -> ReviewItem:
        self._pending(item_id)
        text = text.strip()
        if not text:
            raise ValueError("内容是空的：写点什么，或者点「不回」")
        self.queue.update(item_id, status="approved", final=text, decided_at=now())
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
        """发完的记结果；没有在发的，就把最早通过的一条交给助手。"""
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
            self.gap(item.app)
        now_t = self._clock()
        # 最早通过的、它那个应用已经隔够了的；别的应用不用跟着等
        item = next((x for x in reversed(self.queue.items(("approved",)))
                     if self._ready.get(x.app, 0) <= now_t), None)
        if item is None:
            return
        try:
            run_id = self._start(instruction(item))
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
