"""替用户拟好的回复在聊天里的卡片：看她说了什么、改那句话、确认发送；发没发、几点发跟着待审队列变。

聊天记录里只存条目编号，样子每次按队列里现在的状态画：在审核页、聊天软件里处理的，这里也跟着变。
"""

from __future__ import annotations

from collections.abc import Callable

from cyber_worker.engine.ports.review import ReviewItem, ReviewQueue
from cyber_worker.engine.review import meta_of
from cyber_worker.engine.wingman import WingmanBook

KIND = "draft"


class DraftCards:
    def __init__(self, live, queue: ReviewQueue, publish: Callable[[dict], None], book: WingmanBook | None = None) -> None:
        self._live, self._queue, self._publish, self._book = live, queue, publish, book

    def view(self, item: ReviewItem) -> dict:
        meta = meta_of(item)
        who = str(meta.get("wingman") or item.to.split(" · ")[-1])
        person = self._book.get(who) if self._book is not None and meta.get("wingman") else None
        return {"id": item.id, "who": who, "app": (person.app if person else "") or item.app, "said": item.said,
                "draft": item.draft, "text": (item.final or item.draft).strip(), "status": item.status,
                "auto": bool(meta.get("auto")), "check": str(meta.get("check") or ""),
                "wait_min": 0 if meta.get("hold") else meta.get("wait_min") or 0, "send_after": item.send_after,
                "sent_at": str(meta.get("sent_at") or ""), "result": item.result}

    def changed(self, item: ReviewItem, fresh: bool) -> None:
        """队列里的一条变了。fresh：刚拿出来（新写好的、留着的开头到点了），聊天里加一张卡片。"""
        if item.source != "automation" or item.status == "held":
            return
        fresh = fresh and item.status in ("pending", "approved")
        card = self.view(item)
        text = opening(card, meta_of(item)) if fresh and not card["auto"] else ""
        entry = ""
        if fresh:
            entry = self._live.drafted(item.id, text, card["text"])
        self._publish({"type": "draft_card", "card": card, "fresh": fresh, "text": text, "entry": entry})

    def fill(self, entries: list[dict]) -> list[dict]:
        """聊天记录里的卡片配上现在的样子；条目没了的不给。"""
        out = []
        for e in entries:
            if e.get("kind") == KIND:
                item = self._queue.get(int(e["item"]))
                if item is None:
                    continue
                e = {**e, "card": self.view(item)}
            out.append(e)
        return out


def opening(card: dict, meta: dict) -> str:
    """卡片上面那句话。hold：先没回、留到现在她还没来找的那句开头。"""
    if meta.get("need"):
        return f"{card['who']}这条要你自己拿主意，我先写了一句，你看着改"
    if meta.get("opener"):
        return f"{meta['signals']}，我想了句开头，给{card['who']}发吗"
    if meta.get("hold"):
        return f"{card['who']}还没来找你，我想了句开头"
    return f"{card['who']}{'回你了' if meta.get('wingman') else '发来消息'}，我写了一句"
