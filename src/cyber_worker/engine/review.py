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
from collections.abc import Callable, Collection
from dataclasses import replace
from pathlib import Path

from cyber_worker.engine import publish_road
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
AUTO_WAIT = 3.0  # 自动发的没写等几分钟：也留几分钟，来得及拦下
BACK_ONLINE = (1.0, 9.0)  # 压到在线时段才发的：上线后随机过几分钟，不整点一到就全发出去
LAST_LOOK = ("发之前先看聊天里最后一句：要是用户自己刚说过话（右边那一句不是这次要发的），就不发，"
             "直接 fail，理由写「你自己回过了」")

OPENER_LOOK = ("这次是主动开个头，最后一句是我之前发的也照发。发之前先看聊天最后一句：要是对方刚来了新消息，就不发，"
               "直接 fail，理由写「对方先来消息了」")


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


MEDIA_HOW = "（按这个顺序，从本机选这几个文件）"


def _media_line(meta: dict) -> str:
    files = [m for m in meta.get("media") or [] if isinstance(m, dict) and m.get("path")]
    if not files:
        return ""
    kinds = {m.get("kind") for m in files}
    word = "图片和视频" if len(kinds) > 1 else "视频" if "video" in kinds else "图片"
    # 写完整路径：相对路径（user_data/…）在选文件框里被当成从家目录算，找不到
    return f"，配{word}{MEDIA_HOW}：" + "、".join(full_path(str(m["path"])) for m in files)


TAG_HOW = ("（正文放好以后一个一个加：type 带 append 接着输入一个 #话题，弹出话题列表就点中同名的那条，再加下一个；"
           "没有列表、没有同名的就留着文字）")
AGAIN = "上次没发成：先看一眼那边是不是其实已经发出去了，发出去了就别再发，直接说已经发过了"
FILL_FIRST = "内容已经定好了，不用再写、不用再送审。先把文件和字都填好；真要按发布时程序会先问我，我点了才发"


KEEP_SAME = "。中途我说要改标题、正文、话题、谁可以看的，除了改页面，也用 app_do review.edit（id {id}）改成一样的"
AUDIENCE_HOW = "（发布页上照意思选，叫法不一样没关系；已经是这样就不用动。选不了就先问我，不要用别的范围发）"


def card_of(item: ReviewItem) -> dict:
    """要发的这条的样子（聊天里「等你点发布」的卡片）。"""
    meta = meta_of(item)
    return {"id": item.id, "platform": meta.get("platform", ""), "title": meta.get("title", ""),
            "text": (item.final or item.draft).strip(), "tags": list(meta.get("tags") or []),
            "audience": meta.get("audience", ""),
            "media": [{"kind": m.get("kind")} for m in meta.get("media") or []]}


def handed_over(item: ReviewItem) -> bool:
    """用户刚亲手交代去发的（点了分享、在聊天里直接下令）：不用再推送通知他。"""
    meta = meta_of(item)
    return bool(meta.get("confirm") or meta.get("direct"))


def headline(item: ReviewItem) -> str:
    """聊天里显示成你说的那句：不把整篇文案和文件位置摆出来。"""
    meta = meta_of(item)
    if meta.get("occasion") not in ("post", "moments"):  # 回消息、评论：发给谁、发的哪句
        text = (item.final or item.draft).strip()
        return f"评论「{item.to}」：{text}" if meta.get("occasion") == "comment" else f"给「{item.to}」发：{text}"
    kinds = {m.get("kind") for m in meta.get("media") or []}
    what = "这个视频" if "video" in kinds else "这张图" if kinds else "这条"
    place = str(meta.get("platform") or item.app)
    return f"把{what}分享到{platforms.SHORT.get(platforms.find(place).name, place)}"


_HANDED = re.compile(r"(?:这次要|，|^)(?:(发朋友圈)|发帖到([^，。]+))")


def headline_of(text: str) -> str:
    """从交给助手的整段交代认回聊天里显示的那句（以前的过程记录只存了整段）；不是发帖的交代 = 空。"""
    m = _HANDED.search(text)
    if m is None or not (FILL_FIRST in text or MEDIA_HOW in text):
        return ""
    what = "这个视频" if re.search("，配(?:图片和)?视频", text) else "这张图" if "，配图片" in text else "这条"
    place = "微信朋友圈" if m[1] else m[2]
    return f"把{what}分享到{platforms.SHORT.get(platforms.find(place).name, place)}"


def full_path(path: str) -> str:
    return str(Path(path).expanduser().resolve())


def instruction(item: ReviewItem, device: str = "", installed: Collection[str] | None = None) -> str:
    """交给助手的话：用户确认过的内容，一字不改。回复某句话时把那句写上，助手才知道是回帖、回评论还是发私信。
    评论写清是谁发的哪条（发之前找到那一条核对），朋友圈、发帖写清标题、正文、话题、配的文件。
    device：电脑上接着的手机 / 平板的叫法，发帖、朋友圈按它定从哪发（publish_road）；
    installed：那台上装了哪些包。"""
    meta = meta_of(item)
    where = f"打开{item.app}，" if item.app else ""
    occasion = meta.get("occasion")
    text = (item.final or item.draft).strip()  # final 是一个空格 = 用户把字删光了（只发图）
    if occasion == "comment":
        return f"{where}在「{item.to}」发的那条（「{item.said[:60]}」）下面评论：{text}"
    if occasion in ("moments", "post"):
        place = "发朋友圈" if occasion == "moments" else f"发帖到{meta.get('platform') or item.app or '这个平台'}"
        kinds = [str(m.get("kind")) for m in meta.get("media") or []]
        page = platforms.form(str(meta.get("platform") or ""), kinds)
        files = [full_path(str(m["path"])) for m in meta.get("media") or [] if m.get("path")]
        where = publish_road.how(page, occasion == "moments", str(meta.get("via") or ""), device, files,
                                 installed) or where
        parts = [f"{where}{place}"]
        if meta.get("title"):
            parts.append(f"标题：{meta['title']}")
        parts.append(f"正文：{text}" if text else "不配字")
        if meta.get("tags"):
            parts.append("话题：" + platforms.tag_text(page, meta["tags"])
                         + TAG_HOW)
        if meta.get("audience"):  # 谁能看：发的时候在平台的可见范围里选上
            parts.append(f"谁可以看：{meta['audience']}{AUDIENCE_HOW}")
        fit = publish_road.fit_page(kinds, bool(meta.get("title")), occasion == "moments")
        covers = next((m["covers"] for m in meta.get("media") or [] if m.get("covers")), [])
        phone = publish_road.on_phone(page, str(meta.get("via") or ""), device, installed)
        if occasion == "post" and (dress := publish_road.cover_how([full_path(c) for c in covers], phone)):
            fit = f"{fit}。{dress}"
        hold = f"。{FILL_FIRST}{KEEP_SAME.format(id=item.id)}" if meta.get("confirm") else ""
        return "，".join(parts) + _media_line(meta) + f"。{fit}{hold}"
    to = item.to
    if item.app and to.startswith(item.app):  # 「练习朋友圈 · 王五」：应用名已经说过了
        to = to[len(item.app):].lstrip(" ·・-—:：") or to
    if item.said:
        return f"{where}回复「{to}」说的「{' '.join(item.said.split(chr(10)))}」：{text}"
    return f"{where}给「{to}」发：{text}"


class ObservedQueue:
    """待审队列外面包一层（observer）：放进去、改了哪一条都说一声 on_change(编号, 改之前的样子；新放进去的是 None)。"""

    def __init__(self, queue: ReviewQueue, on_change: Callable[[int, ReviewItem | None], None]) -> None:
        self._queue, self._on_change = queue, on_change
        self.get, self.items = queue.get, queue.items

    def _tell(self, item_id: int, before: ReviewItem | None) -> None:
        try:
            self._on_change(item_id, before)
        except Exception:  # 通知不到页面不影响收发
            log.exception("审核条目变了，没通知到")

    def add(self, item: ReviewItem) -> int:
        item_id = self._queue.add(item)
        self._tell(item_id, None)
        return item_id

    def update(self, item_id: int, **fields) -> None:
        before = self._queue.get(item_id)
        self._queue.update(item_id, **fields)
        self._tell(item_id, before)


class Review:
    """start：交给助手一句话，返回任务 id（助手正忙就抛异常，下次再试）；state：任务现在怎样（status、note）。"""

    def __init__(self, queue: ReviewQueue, start: Callable[..., str], state: Callable[[], dict | None],
                 sleep: Callable[[float], None] | None = None, clock: Callable[[], float] | None = None,
                 rng: random.Random | None = None, on_sent: Callable[[ReviewItem], None] | None = None,
                 still: Callable[[ReviewItem], bool] | None = None,
                 auto: Callable[[ReviewItem], bool] | None = None,
                 status_of: Callable[[str], dict | None] | None = None,
                 device: Callable[[], str] | None = None,
                 installed: Callable[[], Collection[str] | None] | None = None,
                 online: Callable[[datetime.datetime], datetime.datetime | None] | None = None) -> None:
        """online：自动发的最早什么时候能发（作息里在线就是原来那一刻，不在线是下次上线，None = 从不在线）。
        auto：这一条用不用等用户确认（那个人开了自动发）。status_of：按任务编号问做得怎样（不给就看正在做的那件）。"""
        self._status_of = status_of
        self._device = device or (lambda: "")  # 电脑上现在接着的手机 / 平板
        self._installed = installed or (lambda: None)  # 那台上装了哪些包
        self.queue, self._start, self._state = queue, start, state
        self._on_sent = on_sent or (lambda item: None)
        self._still = still or (lambda item: True)
        self._auto = auto or (lambda item: False)
        self._online = online or (lambda at: at)
        self._lock = threading.RLock()  # 交出去发和撤回、作废不同时做：撤回成功的就一定没发
        self._sleep = sleep or (lambda s: threading.Event().wait(s))
        self._stop = threading.Event()
        self._clock, self._rng = clock or time.monotonic, rng or random.Random()
        self._sent: dict[str, list[float]] = {}  # 应用 → 最近几次发完的时刻
        self._ready: dict[str, float] = {}  # 应用 → 最早什么时候能发下一条

    def gap(self, app: str, lively: bool = False) -> float:
        """这个应用刚发完一条：下一条要等多久。最近发得越多，隔得越久；和同一个人正一来一回聊着的（lively）不加。"""
        t = self._clock()
        recent = [x for x in self._sent.get(app, []) if t - x < RECENT] + [t]
        self._sent[app] = recent
        wait = min(GAP_CAP, self._rng.uniform(GAP_MIN, GAP_MAX) + (0 if lively else GAP_PER_RECENT * (len(recent) - 1)))
        self._ready[app] = t + wait
        return wait

    def add(self, *, app: str, to: str, draft: str, said: str = "", why: str = "", workflow: str = "",
            source: str = "assistant", meta: dict | None = None) -> int:
        held = bool(meta and meta.get("show_at"))
        item = ReviewItem(0, now(), source, app, to, draft, said, why, workflow, status="held" if held else "pending",
                          meta=json.dumps(meta, ensure_ascii=False) if meta else "")
        return self.queue.add(item if held else replace(item, **self._opening(item)))

    def _opening(self, item: ReviewItem) -> dict:
        """拿出来时是什么状态：平时等用户确认；开了自动发的直接排上，到点就发（等的这几分钟里能拦下）。"""
        meta = meta_of(item)
        if meta.get("direct"):  # 用户在聊天里直接让发的：正在发的就是写它的那件事；说了几点就排到那时
            return ({"status": "approved", "decided_at": now(), "send_after": meta["at"]} if meta.get("at")
                    else {"status": "sending", "decided_at": now(), "run_id": str(meta["direct"])})
        if meta.get("confirm"):  # 分享窗口里点的：马上去填，发布那一下再等用户点
            return {"status": "approved", "decided_at": now()}
        if not self._auto(item):
            return {"status": "pending"}
        after = self._auto_at(float(meta.get("wait_min") or AUTO_WAIT))
        if not after:
            return {"status": "pending"}
        return {"status": "approved", "decided_at": now(), "send_after": after,
                "meta": json.dumps({**meta, "auto": True}, ensure_ascii=False)}

    def _auto_at(self, wait_min: float) -> str:
        """自动发的几点发：等 wait_min 分钟；那时不在线（免打扰）就推到下次上线。整周都不在线返回空，改成等用户确认。"""
        at = datetime.datetime.now() + datetime.timedelta(minutes=wait_min)
        online = self._online(at)
        if online is None:
            return ""
        if online > at:
            at = online + datetime.timedelta(minutes=self._rng.uniform(*BACK_ONLINE))
        return at.isoformat(timespec="seconds")

    def _off_hours(self, item: ReviewItem) -> bool:
        """自动排上的到点了、现在却不在线（作息改过、前面的耽搁了）：往后推。用户点了「现在就发」的不拦。"""
        meta = meta_of(item)
        t = datetime.datetime.now()
        if not meta.get("auto") or meta.get("hurried") or self._online(t) == t:
            return False
        after = self._auto_at(0)
        if after:
            self.queue.update(item.id, send_after=after)
        else:
            self.withdraw(item.id)
        return True

    def lines_to(self, who: str) -> list[str]:
        """替用户发给这个人的话（发出去的、正在发的）：聊天里看到「我」说的，对一下是不是这些。"""
        return [(x.final or x.draft).strip() for x in self.queue.items(("sent", "sending", "failed"), limit=60)
                if meta_of(x).get("wingman") == who or x.to == who]

    def release(self) -> None:
        """留着的开头到点了：对方还在代聊（still）就放进待审，不然作废。"""
        wall = now()
        for item in self.queue.items(("held",)):
            if str(meta_of(item).get("show_at") or "") > wall:
                continue
            if self._still(item):
                self.queue.update(item.id, created_at=wall, **self._opening(item))
            else:
                self.queue.update(item.id, status="rejected", reason="跳过", result="不再代聊了，这句开头没用上")

    def supersede(self, who: str) -> None:
        """聊天往下走了（她又说了新的，或者用户自己回了）：给她写的、还没点的旧草稿不用了。"""
        with self._lock:
            for item in self.queue.items(("pending", "approved")):
                meta = meta_of(item)  # 用户亲口确认过的照发；自动排上的还没发就不发了
                if meta.get("wingman") == who and (item.status == "pending" or meta.get("auto")):
                    self.queue.update(item.id, status="rejected", reason="跳过", result="聊天往下走了，这句没用上")

    def resend(self, item_id: int) -> ReviewItem:
        """没发成的再发一次。上次可能在最后一步才断：先看是不是已经发出去了；帖子、朋友圈填好后再等用户点发布。"""
        with self._lock:
            item = self.queue.get(item_id)
            if item is None:
                raise KeyError(item_id)
            if item.status != "failed":
                raise ValueError("只有没发成的才能再发一次")
            meta = {**meta_of(item), "again": True}
            if meta.get("occasion") in ("post", "moments"):
                meta["confirm"] = True
            self.queue.update(item_id, status="approved", result="", run_id="", send_after="", decided_at=now(),
                              meta=json.dumps(meta, ensure_ascii=False))
            return self.queue.get(item_id)

    def withdraw(self, item_id: int) -> ReviewItem:
        """排上了、还没交出去发的：先不发，放回待处理，等用户自己确认。"""
        with self._lock:
            item = self.queue.get(item_id)
            if item is None:
                raise KeyError(item_id)
            if item.status != "approved":
                raise ValueError("这条已经发出去了" if item.status in ("sending", "sent") else "这条不在等着发")
            meta = {k: v for k, v in meta_of(item).items() if k != "auto"}
            self.queue.update(item_id, status="pending", send_after="", decided_at="",
                              meta=json.dumps(meta, ensure_ascii=False) if meta else "")
            return self.queue.get(item_id)

    def withdraw_auto(self, who: str) -> None:
        """这个人不再自动发（关了、暂停了、不代聊了）：已经自动排上的放回待处理。"""
        with self._lock:
            for item in self.queue.items(("approved",)):
                meta = meta_of(item)
                if meta.get("auto") and meta.get("wingman") == who:
                    self.withdraw(item.id)

    def drop_held(self, who: str) -> None:
        """对方先来找你了：给她留着的开头不用了。"""
        for item in self.queue.items(("held",)):
            if meta_of(item).get("wingman") == who:
                self.queue.update(item.id, status="rejected", reason="跳过", result="对方先来找你了，这句开头没用上")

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
             media: list | None = None, audience: str | None = None) -> ReviewItem:
        """还没发的那条改一下（聊天卡片、审核页上改的字、标题、话题、配的图和视频）：存成 final，原稿留着学用户怎么改。
        media 只能是原来配的里面挑剩的，或者用户刚传上来的（allowed 那几样，路由先核对过）。"""
        with self._lock:  # 正文、标题几乎同时存：一个一个来，后存的不拿旧的盖掉前一个
            item = self._editable(item_id)
            meta = meta_of(item)
            if title is not None:
                meta["title"] = title.strip()
            if tags is not None:
                meta["tags"] = [str(t).strip().lstrip("#＃") for t in tags if str(t).strip().lstrip("#＃")]
            if audience is not None:
                meta["audience"] = audience.strip()
            if media is not None:
                meta["media"] = [m for m in media
                                 if isinstance(m, dict) and m.get("path") and m.get("kind") in ("image", "video")]
            fields: dict = {"meta": json.dumps(meta, ensure_ascii=False)}
            if text is not None:
                fields["final"] = text.strip() or " "  # 删光了也算改过：不退回原稿
            self.queue.update(item_id, **fields)
        return self.queue.get(item_id)

    def hurry(self, item_id: int) -> ReviewItem:
        """确认过、还在等几分钟再发的：不等了。"""
        with self._lock:
            item = self.queue.get(item_id)
            if item is None:
                raise KeyError(item_id)
            if item.status != "approved":
                raise ValueError("这条不在等着发")
            self.queue.update(item_id, send_after="",
                              meta=json.dumps({**meta_of(item), "hurried": True}, ensure_ascii=False))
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

    def _editable(self, item_id: int) -> ReviewItem:
        """能改的：待处理的；正往平台上填、还等用户点发布的也能（用户在聊天里说了要改）。"""
        item = self.queue.get(item_id)
        if item is not None and item.status == "sending" and meta_of(item).get("confirm"):
            return item
        return self._pending(item_id)

    def tick(self) -> None:
        """留着的开头到点放出来；发完的记结果；没有在发的，就把最早通过的一条交给助手。"""
        self.release()
        sending = self.queue.items(("sending",))
        for item in sending:
            st = self._status(item.run_id)
            if not st:
                self.queue.update(item.id, status="failed", result="去发的那次任务没了（可能被新任务顶掉了）")
                continue
            if st["status"] in ("running", "waiting", "starting", "queued"):
                return
            ok = st["status"] == "done"
            if st.get("publish") in ("hold", "no", "late"):  # 填好了、用户没点发布：放回待处理，之后在审核里确认就直接发
                self._put_back(item, declined=st["publish"] == "no")
                continue
            sent = {"meta": json.dumps({**meta_of(item), "sent_at": now()}, ensure_ascii=False)} if ok else {}
            self.queue.update(item.id, status="sent" if ok else "failed", **sent,
                              result=str(st.get("result") or st.get("note") or st.get("error") or "")[:300])
            if ok:
                self._on_sent(item)
            self.gap(item.app, bool(meta_of(item).get("lively")))
        with self._lock:
            self._hand_over()

    def _status(self, run_id: str) -> dict | None:
        if self._status_of is not None:
            return self._status_of(run_id)
        st = self._state()
        return st if st and st.get("id") == run_id else None

    @staticmethod
    def _no_road(item: ReviewItem, device: str) -> str:
        """定好从手机发，到点手机却没接着：不改从别处发，说清楚。"""
        meta = meta_of(item)
        if meta.get("occasion") not in ("post", "moments"):
            return ""
        return publish_road.blocked(platforms.find(str(meta.get("platform") or "")), 0, str(meta.get("via") or ""), device)

    def put_off(self, item_id: int) -> None:
        """用户在聊天里选了「先不发」：还留在待处理，记下什么时候选的（审核页上写出来）。"""
        item = self.queue.get(item_id)
        if item is not None and item.status == "pending":
            self.queue.update(item_id, meta=json.dumps({**meta_of(item), "put_off": now()}, ensure_ascii=False))

    def _put_back(self, item: ReviewItem, declined: bool = False) -> None:
        """declined：用户亲口选的先不发（没等到回答、半路没做成的不算）。"""
        meta = {k: v for k, v in meta_of(item).items() if k not in ("confirm", "put_off")}
        if declined:
            meta["put_off"] = now()
        self.queue.update(item.id, status="pending", decided_at="", send_after="", run_id="",
                          meta=json.dumps(meta, ensure_ascii=False))

    def _hand_over(self) -> None:
        now_t = self._clock()
        # 最早通过的、它那个应用已经隔够了的；别的应用不用跟着等
        wall = now()
        item = next((x for x in reversed(self.queue.items(("approved",)))
                     if self._ready.get(x.app, 0) <= now_t and (not x.send_after or x.send_after <= wall)), None)
        if item is None or self._off_hours(item):
            return
        try:
            device = self._device() if meta_of(item).get("occasion") in ("post", "moments") else ""
            if why := self._no_road(item, device):
                self.queue.update(item.id, status="failed", result=why)
                return
            installed = self._installed() if device else None
            text = instruction(item, device, installed) + (f"。{AGAIN}" if meta_of(item).get("again") else "")
            # 评论、发帖、朋友圈每次内容都不同：告诉助手这是一次性的，别存成工作流（存下来会把这次的正文重放出去）
            meta = meta_of(item)
            if meta.get("auto"):
                text += f"。{OPENER_LOOK if meta.get('opener') else LAST_LOOK}"
            extra: dict = {"one_off": True} if meta.get("occasion") in WRITTEN else {}
            if meta.get("confirm"):
                extra["post"] = card_of(item)
            run_id = self._start(text, review_item=item.id, shown=headline(item), **extra)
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
