"""自动回复的草稿（auto-reply drafting）：监控读到新消息 → 模型判断值不值得回 → 值得就按用户的风格写一句 → 放进审核。

这里从不发任何东西：草稿只进待审队列，用户点了「确认发送」（或者给代聊的这个人开了自动发）才交给助手去发。
跳过的：读失败的、第一次读（只记下现在的内容）、用户自己说的、图片表情这类没字的、已经拟过的同一句。
一次读到很多条时只看最新的 MAX_PER_READ 条：一下子涌进来几十条，挨个回不像人。
代聊的人：她连着说的几句合起来写一条；画面上最后一句是用户自己说的就不写。开始代聊时她那句还没回的，第一次读就写。
她发的语音先听完转成文字再写；没听成的照实写进去，不猜。只有代聊的人才听：别人的语音不点。
她发的表情包、照片让模型看一眼画的是什么再写。
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from cyber_worker.engine.ports.llm import LLMUnavailable
from cyber_worker.engine.ports.monitor import VOICE_NOTE, MonitorRun, MonitorSpec, Piece, VoiceUnheard
from cyber_worker.engine.tone import generator
from cyber_worker.engine.tone.generator import Edit, Item, Persona
from cyber_worker.engine.workflow.voice_log import NO_WORDS, VoiceLog

log = logging.getLogger(__name__)
MAX_PER_READ = 3
BEFORE = 3  # 每条带前面几句，模型才看得懂在聊什么
COACH_BEFORE = 8  # 代聊的人：多带几句，写的话才接得上
SEEN_MAX = 500
ME = ("我",)  # 读到的「我」说的：是用户自己
NO_TEXT = ("[图片]", "[表情]")


def worth_a_look(p: Piece) -> bool:
    text = VOICE_NOTE.sub("", p.text).strip() if p.unheard else p.said  # 没听过的语音只有几秒，没有内容
    return bool(p.who) and p.who not in ME and (p.kind == "text" or bool(p.seen)) and bool(text) and text not in NO_TEXT


class ReplyDrafter:
    """llm() → 现在接的模型（没接是 None）；persona() → 写草稿用的人格；edits() → 用户最近怎么改草稿的；
    add(**kw) → 放进审核（kw 同 Review.add）；program(spec) → 这个监控读的是哪个程序（发的时候要打开它）。"""

    def __init__(self, llm: Callable, persona: Callable[[], Persona], add: Callable[..., int],
                 edits: Callable[[], tuple[Edit, ...]] = tuple, program: Callable[[MonitorSpec], str] | None = None,
                 draft: Callable = generator.draft, coach: Any = None,
                 hear: Callable[[MonitorSpec, tuple[int, ...], str], list[str]] | None = None,
                 eyes: Any = None) -> None:
        """coach：代聊（studio/wiring/wingman.Coach）。covers(spec, 画面上的) 这段是在和哪个代聊的人聊（不是就空）；
        coach(llm, spec, piece, before) → (这一条要做什么, 给审核页的判断) 或 None；moved_on(名字) 旧草稿不用了；
        taken_over(名字, run) 用户自己在聊；keep(名字, 画面上的, run) 攒着写小结；call_user(名字, 什么事, 她说的) 叫用户来拿主意。
        hear(spec, 几条各几秒, 代聊的谁) → 每条语音说了什么；听不成抛 VoiceUnheard。"""
        self._llm, self._persona, self._add, self._edits = llm, persona, add, edits
        self._coach, self._hear, self._voices = coach, hear, VoiceLog()
        self._eyes = eyes  # 代聊的人发来的图：look(图) 看一眼说的是什么，known(图) 只给看过的（studio/wiring/pictures）
        self._program = program or (lambda spec: spec.app)
        self._draft = draft
        self._seen: deque[tuple[str, str, str]] = deque(maxlen=SEEN_MAX)
        self._lock = threading.Lock()

    def forget(self, key: str) -> None:
        """这个监控写过哪些草稿不记了：同样的话可以再写一次。"""
        for k in [k for k in list(self._seen) if k[0] == key]:  # 不拿锁：写草稿要拿着锁等模型好几秒
            self._seen.remove(k)

    def _coached(self, llm, spec: MonitorSpec, run: MonitorRun, who: str) -> list[int]:
        """代聊的人（who）：从用户最后一句往后，她说的合成一条来回；上文带画面上前面的聊天。"""
        talk = self._voices.fill(spec.key, [p for p in run.screen if p.who])
        start = next((i + 1 for i in range(len(talk) - 1, -1, -1) if talk[i].who in ME), 0)
        if not run.first and not run.new:
            return []
        assert self._coach is not None
        if self._coach.taken_over(who, run):  # 用户自己在聊：旧草稿作废，也不写新的
            self._coach.moved_on(who)
            self._coach.keep(who, talk, run)
            return []
        if not talk[start:]:  # 最后一句是我们这边说的
            self._coach.moved_on(who)
            self._coach.keep(who, talk, run)
            return []
        if any(p.unheard for p in talk[start:]):
            talk = self._listen(spec, talk, start, who)
        talk = self._look(talk, start)
        self._coach.keep(who, talk, run)
        if not any(worth_a_look(p) for p in talk[start:]):
            return []
        hers = [p for p in talk[start:] if worth_a_look(p) or p.voices][-MAX_PER_READ:]  # 没听成的语音也写上，不当没发过
        said = "\n".join(p.said for p in hers)
        # 图每次看说法会变，不拿说法认；都写成「[图片]」的两张，靠用户上一句是什么分开
        asked = talk[start - 1].said if start and any(p.pics for p in hers) else ""
        key = (spec.key, asked, "\n".join(replace(p, seen=()).said for p in hers))
        if key in self._seen:
            return []
        first = talk.index(hers[0], start)
        before = tuple(x.line() for x in talk[max(0, first - COACH_BEFORE):first])
        try:
            judged = self._coach(llm, spec, Piece("text", said, hers[-1].who), before)
            aim, meta = judged or ("", {"wingman": who})
            item = Item(platform=spec.app, where=spec.name, who=who, said=said, before=before, aim=aim)
            d = self._draft(llm, self._persona(), item, self._edits())
        except LLMUnavailable as e:  # 连不上：下次读到新的再写
            log.warning("代聊：%s", e)
            return []
        except Exception:
            log.exception("代聊出错")
            return []
        self._seen.append(key)
        self._coach.moved_on(who)  # 她又说了新的：上一条还没点的草稿对不上了
        if d is None or not d.reply or not d.text:
            if meta.get("need"):  # 没写出话来，要他拿主意的事也得告诉他
                self._coach.call_user(who, meta["need"], said)
            return []
        why = d.why + (f"（发之前核对：{d.check}）" if d.check else "")
        if meta.get("need"):
            d = replace(d, check="")  # 要他定的那件事已经写在卡片上
        return [self._add(app=self._program(spec), to=who, draft=d.text, said=said, why=why,
                          source="automation", meta={**meta, **({"check": d.check} if d.check else {})})]

    def _look(self, talk: list[Piece], start: int) -> list[Piece]:
        """她还没得到回复的那几句里的图：看一眼画的是什么；前面聊过的只填看过的，不再问。"""
        if self._eyes is None:
            return talk
        fresh = [i for i, p in enumerate(talk) if i >= start and p.pics][-MAX_PER_READ:]

        def noted(p: Piece, ask: Callable[[bytes], str]) -> Piece:
            seen = tuple(ask(x) if x else "" for x in p.pics)
            return replace(p, seen=seen if any(seen) else ())
        return [noted(p, self._eyes.look if i in fresh else self._eyes.known) if p.pics else p for i, p in enumerate(talk)]

    def _listen(self, spec: MonitorSpec, talk: list[Piece], start: int, who: str) -> list[Piece]:
        """用户最后一句往后、她发的还没听过的语音：一起听完，记住说了什么。没听成的原样留着。"""
        lengths = tuple(n for p in talk[start:] if p.unheard for n in p.voices)
        if self._hear is None:
            return talk
        try:
            heard = self._hear(spec, lengths, who)
        except VoiceUnheard as e:
            log.warning("代聊：「%s」的语音没听成：%s", who, e)
            return talk
        said = iter(t or NO_WORDS for t in heard)
        done = [replace(p, heard=tuple(next(said, NO_WORDS) for _ in p.voices)) if i >= start and p.unheard else p
                for i, p in enumerate(talk)]
        self._voices.keep(spec.key, done)
        return done

    def handle(self, spec: MonitorSpec, run: MonitorRun) -> list[int]:
        """看这次读到的新消息，值得回的拟好放进审核。返回放进去的条目编号。"""
        if not run.ok:
            return []
        covers = getattr(self._coach, "covers", None)
        coached = covers(spec, run.screen) if covers is not None else ""
        if not coached and (run.first or not run.new):
            return []
        llm = self._llm()
        if llm is None or not getattr(llm, "model", ""):
            return []
        if coached:
            with self._lock:
                return self._coached(llm, spec, run, coached)
        with self._lock:
            persona, edits, added = self._persona(), self._edits(), []
            new = list(run.new)
            picked = [i for i, p in enumerate(new) if worth_a_look(p)][-MAX_PER_READ:]
            # 这块画面里说话的不止一个人（我除外）：是群，按群聊的写法回
            group = len({p.who for p in new if p.who and p.who not in ME}) > 1
            for i in picked:
                p = new[i]
                key = (spec.key, p.who or "", p.text.strip())
                if key in self._seen:
                    continue
                self._seen.append(key)
                before = tuple(x.line() for x in new[max(0, i - BEFORE):i])
                item = Item(platform=spec.app, where=spec.name, who=p.who or "", said=p.text.strip(), before=before,
                            occasion="group" if group else "chat")
                try:
                    d = self._draft(llm, persona, item, edits)
                except LLMUnavailable as e:  # 连不上：一句话，不打调用栈
                    log.warning("拟回复：%s", e)
                    continue
                except Exception:  # 模型出错：这条当没结论，不回
                    log.exception("拟回复出错")
                    continue
                if d is None or not d.reply or not d.text:
                    continue
                why = d.why + (f"（发之前核对：{d.check}）" if d.check else "")
                added.append(self._add(app=self._program(spec), to=f"{spec.name} · {p.who}", draft=d.text,
                                       said=p.text.strip(), why=why, source="automation",
                                       meta={"check": d.check} if d.check else None))
            return added
