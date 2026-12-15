"""代聊接到监控和审核上：对方来消息时先判断局面（engine/wingman），替用户发出去以后记下时间。"""

from __future__ import annotations

from collections.abc import Callable

from cyber_worker.engine import wingman
from cyber_worker.engine.ports.review import ReviewItem
from cyber_worker.engine.review import meta_of


def coach(book: wingman.WingmanBook, publish: Callable[[dict], None],
          drop_held: Callable[[str], None] = lambda who: None) -> Callable:
    """给 ReplyDrafter 的 coach：这句不是代聊的人说的就返回 None，照普通回复处理。"""

    def judge(llm, spec, piece, lines):
        person = book.match(spec.name, piece.who or "")
        if person is None:
            return None
        book.heard(person.who)
        drop_held(person.who)  # 她先来找你了：留着的开头不用了
        person = book.get(person.who) or person
        got = wingman.assess(llm, person, lines, piece.text.strip())
        if got is None:
            return None
        person = book.judged(person.who, got)
        publish({"type": "wingman"})
        return wingman.aim(got), wingman.meta(person, got)

    return judge


def still(book: wingman.WingmanBook) -> Callable[[ReviewItem], bool]:
    """留着的开头到点时：还在代聊她（没暂停、没拿掉）才拿给用户看。"""

    def check(item: ReviewItem) -> bool:
        who = meta_of(item).get("wingman")
        p = book.get(str(who)) if who else None
        return p is not None and p.on

    return check


def on_sent(book: wingman.WingmanBook) -> Callable[[ReviewItem], None]:
    """审核里代聊的那条真发出去了：记下时间，等对方回就知道她回得多快。"""

    def sent(item: ReviewItem) -> None:
        who = meta_of(item).get("wingman")
        if who:
            book.sent(str(who))

    return sent
