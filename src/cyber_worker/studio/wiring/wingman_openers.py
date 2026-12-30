"""代聊时主动开口（proactive opener）：对方说过的日子到了问一句；对方一直没回，换个话题补一句，最多一次。

开口以后对方没说话之前不再开口（Person.nudged）；写好的走审核，跟回复一样等用户点头，开了自动发的才自己发。
"""
from __future__ import annotations

import datetime
import logging
import re
from collections.abc import Callable
from dataclasses import replace

from cyber_worker.engine import wingman, wingman_facts
from cyber_worker.engine.ports.llm import LLMError, LLMUnavailable
from cyber_worker.engine.ports.monitor import MonitorSpec
from cyber_worker.engine.review import meta_of
from cyber_worker.engine.tone import generator

log = logging.getLogger(__name__)
QUIET = 24 * 60.0    # 我们说完这么多分钟她还没回：可以补一句
CALM = 60.0          # 两边有这么多分钟没说话才主动开口，不打断正在聊的
FRESH = 60.0         # 这么多分钟内读过，才算知道她回没回
RETRY = 60.0         # 没写成的隔这么多分钟再试
NAGGING = re.compile(r"不理我|没回|不回(我|消息|信息)|怎么不说话|在吗|在不在|还在(吗|么)|是不是(忙|生气)|打扰")
NO_NAG = "别提对方没回消息，别问「在吗」，别问对方是不是忙、是不是生气"



def fresh_of(monitor, now: Callable[[], datetime.datetime] = datetime.datetime.now) -> Callable[[str], bool]:
    """这段聊天最近读成过没有：手机没接着、监控停着，就不知道她到底回没回，不开口。"""

    def check(name: str) -> bool:
        spec = next((m for m in monitor.watch.monitors() if m.name == name), None)
        if spec is None or spec.paused or monitor.paused:
            return False
        last = monitor.store.last(spec.key)
        return bool(last and last.ok and wingman.minutes_since(last.at, now()) <= max(FRESH, 2 * spec.every_minutes))

    return check


def waiting_in(service) -> Callable[[str], bool]:
    """给这个人写的还有没处理、没发完的。"""
    return lambda who: any(meta_of(x).get("wingman") == who
                           for x in service.queue.items(("held", "pending", "approved", "sending")))


class Openers:
    def __init__(self, book: wingman.WingmanBook, llm: Callable, add: Callable[..., int], *,
                 spec: Callable[[str], MonitorSpec | None], fresh: Callable[[str], bool], waiting: Callable[[str], bool],
                 persona: Callable[[], generator.Persona], program: Callable[[MonitorSpec], str],
                 tell: Callable[[str, str], None], online: Callable, publish: Callable[[dict], None] = lambda ev: None,
                 draft: Callable = generator.draft) -> None:
        """fresh(监控名)：刚读过这段聊天，知道她真没回；waiting(谁)：给她写的还有没发完、没处理的。"""
        self.book, self._llm, self._add, self._draft = book, llm, add, draft
        self._spec, self._fresh, self._waiting = spec, fresh, waiting
        self._persona, self._program, self._tell, self._online = persona, program, tell, online
        self._publish = publish
        self._retry: dict[str, datetime.datetime] = {}

    def tick(self, now: datetime.datetime) -> None:
        if self._online(now) not in (now, None):  # 免打扰时段不开口
            return
        for p in self.book.people():
            if not p.on or p.refused or p.stepped_aside(now) or self._retry.get(p.who, now) > now:
                continue
            if p.talk_at and wingman.minutes_since(p.talk_at, now) < CALM:
                continue
            silent = self._silent(p, now)
            fact = None if p.nudged else wingman_facts.due(p.facts, now)
            if silent and not fact and not p.nudged and wingman_facts.coming(p.facts, now):
                continue  # 过几天就有正经由头开口，这会儿不为了补一句把机会用掉
            if not (fact or silent) or self._waiting(p.who) or not self._fresh(p.monitor):
                continue
            if not p.nudged:
                self._open(p, fact, now)
            elif p.last_sent >= p.nudged and not p.gave_up:  # 补的那句发出去了，还是没回
                self.book.update(p.who, gave_up=now.isoformat(timespec="seconds"))
                self._publish({"type": "wingman"})
                self._tell("", f"「{p.who}」那边补过一句，还是没回，我先停下，不再找对方。对方来消息了我再接着")

    @staticmethod
    def _silent(p: wingman.Person, now: datetime.datetime) -> bool:
        """最后一句是我们说的，两边都一天没动静了。"""
        return bool(p.last_sent) and min(wingman.minutes_since(x, now) for x in (p.last_sent, p.talk_at) if x) >= QUIET

    def _open(self, p: wingman.Person, fact: dict | None, now: datetime.datetime) -> None:
        llm, spec = self._llm(), self._spec(p.monitor)
        if llm is None or not getattr(llm, "model", "") or spec is None:
            return
        try:
            d = self._write(llm, p, spec, fact, now)
        except (LLMUnavailable, LLMError) as e:
            log.warning("代聊开头：%s", e)
            d = None
        if d is None or not d.text:
            self._retry[p.who] = now + datetime.timedelta(minutes=RETRY)
            return
        at = now.isoformat(timespec="seconds")
        latest = self.book.get(p.who)
        if latest is None or latest.last_heard != p.last_heard or not latest.on:  # 写的时候她正好来消息了，或者用户暂停了
            return
        self.book.update(p.who, nudged=at, gave_up="", facts=[
            {**f, "asked": at} if fact and (f["text"], f["day"]) == (fact["text"], fact["day"]) else f for f in latest.facts])
        signals = (f"对方说过：{wingman_facts.shown(fact, now.date())}" if fact else
                   f"{max(1, round(wingman.minutes_since(p.last_sent, now) / 1440))} 天没说话了")
        self._add(app=self._program(spec), to=p.who, draft=d.text, why=d.why, source="automation",
                  meta={"wingman": p.who, "stage": p.stage, "stages": list(wingman.STAGES), "signals": signals, "trend": 0,
                        "move": "开个头", "plan": "到日子了，主动问一句" if fact else "换个话题轻轻开个头，只补这一次",
                        "hold": False, "opener": True, "days": wingman.days_since(p, now),
                        **({"check": d.check} if d.check else {})})

    def _write(self, llm, p: wingman.Person, spec: MonitorSpec, fact: dict | None, now: datetime.datetime):
        item = generator.Item(platform=spec.app, where=spec.name, who=p.who, said="", aim=aim(p, fact, now))
        d = self._draft(llm, self._persona(), item)
        if d is not None and NAGGING.search(d.text):
            d = self._draft(llm, self._persona(), replace(item, aim=f"{item.aim}。上次写的「{d.text}」不能用：{NO_NAG}"))
        return None if d is None or NAGGING.search(d.text) else d


def aim(p: wingman.Person, fact: dict | None, now: datetime.datetime) -> str:
    """交给写回复那一步的话：这次是我们先开口，拿什么开头。"""
    head = f"现在 {now:%H:%M}，你们聊到「{wingman.STAGES[p.stage]}」这一步。"
    if fact:
        do = "说一句应景的（祝福、打气）" if fact["ask"] == wingman_facts.SAME_DAY else "问问怎么样了"
        return (f"{head}对方以前说过：{wingman_facts.shown(fact, now.date())}。主动给对方发一句，{do}。"
                "只说这一件，像忽然想起来一样自然，不说「我记得你说过」")
    known = [wingman_facts.shown(f, now.date()) for f in p.facts if not f.get("day")][-8:]
    past = [n["talked"] for n in p.notes[-3:]]
    return (f"{head}对方有一阵没说话了，主动发一句换个新话题，好接、轻松、不用费劲回。{NO_NAG}，不催、不道歉、不说想对方，"
            "也不编用户没有的经历。"
            + (f"以前聊过：{'；'.join(past)}。别把聊完的事再说一遍。" if past else "")
            + (f"对方说过关于自己的：{'；'.join(known)}。可以挑一件接着聊。" if known else ""))
