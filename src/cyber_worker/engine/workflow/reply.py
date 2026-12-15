"""自动回复的草稿（auto-reply drafting）：监控读到新消息 → 模型判断值不值得回 → 值得就按用户的风格写一句 → 放进审核。

这里从不发任何东西：草稿只进待审队列，用户在审核页点了「确认发送」才交给助手去发。
跳过的：读失败的、第一次读（只记下现在的内容）、用户自己说的、图片表情这类没字的、已经拟过的同一句。
一次读到很多条时只看最新的 MAX_PER_READ 条：一下子涌进来几十条，挨个回不像人。
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable

from cyber_worker.engine.ports.llm import LLMUnavailable
from cyber_worker.engine.ports.monitor import MonitorRun, MonitorSpec, Piece
from cyber_worker.engine.tone import generator
from cyber_worker.engine.tone.generator import Edit, Item, Persona

log = logging.getLogger(__name__)
MAX_PER_READ = 3
BEFORE = 3  # 每条带前面几句，模型才看得懂在聊什么
COACH_BEFORE = 8  # 代聊的人：多带几句，写的话才接得上
SEEN_MAX = 500
ME = ("我",)  # 读到的「我」说的：是用户自己
NO_TEXT = ("[图片]", "[表情]")


def worth_a_look(p: Piece) -> bool:
    text = p.text.strip()
    return bool(p.who) and p.who not in ME and p.kind == "text" and bool(text) and text not in NO_TEXT


class ReplyDrafter:
    """llm() → 现在接的模型（没接是 None）；persona() → 写草稿用的人格；edits() → 用户最近怎么改草稿的；
    add(**kw) → 放进审核（kw 同 Review.add）；program(spec) → 这个监控读的是哪个程序（发的时候要打开它）。"""

    def __init__(self, llm: Callable, persona: Callable[[], Persona], add: Callable[..., int],
                 edits: Callable[[], tuple[Edit, ...]] = tuple, program: Callable[[MonitorSpec], str] | None = None,
                 draft: Callable = generator.draft, coach: Callable | None = None) -> None:
        """coach(llm, spec, piece, before) → (这一条要做什么, 给审核页的判断) 或 None：代聊的人来消息时先判断局面。"""
        self._llm, self._persona, self._add, self._edits = llm, persona, add, edits
        self._coach = coach
        self._program = program or (lambda spec: spec.app)
        self._draft = draft
        self._seen: deque[tuple[str, str, str]] = deque(maxlen=SEEN_MAX)
        self._lock = threading.Lock()

    def handle(self, spec: MonitorSpec, run: MonitorRun) -> list[int]:
        """看这次读到的新消息，值得回的拟好放进审核。返回放进去的条目编号。"""
        if not run.ok or run.first or not run.new:
            return []
        llm = self._llm()
        if llm is None or not getattr(llm, "model", ""):
            return []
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
                coached = None
                if self._coach and not group:
                    try:
                        coached = self._coach(llm, spec, p, tuple(x.line() for x in new[:i]))
                    except LLMUnavailable as e:
                        log.warning("代聊判断：%s", e)
                        continue
                    except Exception:  # 判断出错：这条照普通回复处理
                        log.exception("代聊判断出错")
                before = tuple(x.line() for x in new[max(0, i - (COACH_BEFORE if coached else BEFORE)):i])
                item = Item(platform=spec.app, where=spec.name, who=p.who or "", said=p.text.strip(), before=before,
                            occasion="group" if group else "chat", aim=coached[0] if coached else "")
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
                extra = {"meta": coached[1]} if coached else {}
                added.append(self._add(app=self._program(spec), to=f"{spec.name} · {p.who}", draft=d.text,
                                       said=p.text.strip(), why=why, source="automation", **extra))
            return added
