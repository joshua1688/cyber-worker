"""查东西屡屡扑空（bounded retrieval）：换了几处都没有，再换下去只是让用户干等。提醒一次：先给查到的，写明没查到的。"""
from __future__ import annotations

import re
from collections.abc import Iterable

from cyber_worker.engine import planner
from cyber_worker.engine.planner import login_gate

MISSES = 3  # 扑空这么多次就提醒
AGAIN = 3   # 提醒过以后又扑空这么多次：不让再换地方了
_EMPTY = re.compile(r"」(?: 失败：|：一条结果都没有)")
# 挡在外面的页面：要过验证、不让进、那一页没了
BLOCKED = re.compile(r"(?:安全|人机|身份)验证"
                     r"|请?完成.{0,8}验证|验证(?:你|您)是"
                     r"|按.{0,6}顺序.{0,6}(?:点|选)|拖动.{0,8}滑块"
                     r"|访问(?:受限|被拒|异常|过于频繁|太频繁)|(?:请求|访问).{0,4}拦截"
                     r"|block ?id|access denied|too many requests"
                     r"|verify (?:that )?you|are you (?:a )?(?:human|robot)"
                     r"|^\W*404\b|页面(?:不存在|找不到|走丢|不见)|page not found", re.I)
_WENT = ("打开", "输入 http", "输入 www", "重新打开")
_NOT_OPENED = re.compile(r"失败|没成|没出来|打不开")
_PLACES = frozenset({"open", "web_search", "web_fetch", "web_list"})  # 换个地方找
_URL = re.compile(r"^\s*(?:https?://|www\.|[\w-]+(?:\.[\w-]+)+/)", re.I)
NOTE = ("提醒：要查的东西已经有 {n} 处没查到（没有结果、读不了、要登录、要过验证），别再一处处换着找了。"
        "把已经查到的整理好；没查到的是哪几样，照实写明，不用记忆里的数填上。"
        "要是登录以后才看得到，就用 ask_user：question 先写查到了什么、还差什么，再问要不要登录，选项里留一个「不用了」")
ENOUGH = ("提醒：前后有 {n} 处都没查到，再换地方也一样，用户在干等。现在就用 finish 交差：先写查到的，"
          "没查到的写明是哪几样、被什么挡住了、他自己去哪一页一眼能看到；不要拿估的数顶上")


def _blocked(texts: list[str]) -> bool:
    """整页都是拦人的话：正文多的页面里提到「验证」「404」不算。"""
    return any(len(t) <= login_gate.FORM_MAX * 2 and BLOCKED.search(t) for t in texts) \
        and sum(len(t) >= login_gate.SENTENCE * 2 for t in texts) <= login_gate.SENTENCES_MAX


class LookupMisses:
    """数一件事里查东西扑空几次：搜索没结果、网页读不了、打开的页面跳成登录页、要过验证、已经没了。"""

    def __init__(self) -> None:
        self.read = 0        # done 里数到第几条了
        self.misses = 0
        self.walled = False  # 现在停在挡人的页面上：同一页只数一次
        self.told = 0        # 提醒到第几次了
        self.told_at = 0

    def note(self, done: list[str], texts: list[str]) -> str:
        """看完画面叫一次：要提醒的话，没有是空的。"""
        for line in done[self.read:]:
            head = line[:600]
            searched = line.startswith(planner.SEARCHED) and _EMPTY.search(head)
            unread = line.startswith(planner.FETCHED) and " 失败：" in head
            went = line.startswith(_WENT)
            if went:
                self.walled = False  # 换了一页：再挡住就是另一处
            shut = went and bool(_URL.search(head.split(" ", 1)[-1])) and bool(_NOT_OPENED.search(head))
            self.misses += bool(searched or unread or shut)
            self.walled = self.walled or shut
            if self.told and line.startswith(("用户刚补充", login_gate.ASKED)):  # 用户又说了话：照他说的再试，重新数
                self.told, self.told_at = 1, self.misses
        self.read = len(done)
        walled = any(len(t) <= login_gate.FORM_MAX and login_gate.FORM.search(t) for t in texts) or _blocked(texts)
        self.misses += walled and not self.walled
        self.walled = walled or (self.walled and not texts)
        if not self.told and self.misses >= MISSES:
            self.told, self.told_at = 1, self.misses
            return NOTE.format(n=self.misses)
        if self.told == 1 and self.misses - self.told_at >= AGAIN:
            self.told = 2
            return ENOUGH.format(n=self.misses)
        return ""

    def hold(self, tool: str, args: dict) -> str:
        """说过「现在就交差」还要换个地方找：拦下。在现在这一页上接着做的不拦。"""
        moves = tool in _PLACES or (tool == "type" and bool(_URL.match(str(args.get("text") or "")))) \
            or (tool == "steps" and any(isinstance(x, dict) and self.hold(str(x.get("tool")), x.get("args") or {})
                                        for x in args.get("list") or []))
        return ENOUGH.format(n=self.misses) if self.told == 2 and moves else ""


_NONE = re.compile(r"没查到|查不到|没有?找到|没有查到|搜不到")
MISSING_FROM, MISSING_SHOWN = 2, 5


def gave_up_early(answer: str, done: Iterable[str]) -> tuple[str, str] | None:
    """只搜过一轮，回答里就有好几样写着没查到：针对这几样再搜一轮。返回（给模型的话, 没改时给用户的提醒）。"""
    if sum(x.startswith(planner.SEARCHED) for x in done) != 1:
        return None
    missing = [x.strip(" -*#>|")[:40] for x in answer.splitlines() if _NONE.search(x)]
    if len(missing) < MISSING_FROM:
        return None
    named = "；".join(missing[:MISSING_SHOWN])
    return (f"只搜过一轮，这几样就写了没查到：{named}。把用户要的这几样换个说法（别的叫法、真有人会怎么写、加上具体的名字），"
            "写进同一次 web_search 的 queries 再搜一轮，查到的照写、标上出处；还是没有才写没查到", "有几样只搜了一轮，没找到")
