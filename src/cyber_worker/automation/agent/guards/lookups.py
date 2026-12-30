"""查东西屡屡扑空（bounded retrieval）：换了几处都没有，再换下去只是让用户干等。提醒一次：先给查到的，写明没查到的。"""
from __future__ import annotations

import re

from cyber_worker.engine import planner
from cyber_worker.engine.planner import login_gate

MISSES = 3  # 扑空这么多次就提醒
_EMPTY = re.compile(r"」(?: 失败：|：一条结果都没有)")
NOTE = ("提醒：要查的东西已经有 {n} 处没查到（没有结果、读不了、要登录），别再一处处换着找了。"
        "把已经查到的整理好；没查到的是哪几样，照实写明，不用记忆里的数填上。"
        "要是登录以后才看得到，就用 ask_user：question 先写查到了什么、还差什么，再问要不要登录，选项里留一个「不用了」")


class LookupMisses:
    """数一件事里查东西扑空几次：搜索没结果、网页读不了、打开的页面跳成登录页。"""

    def __init__(self) -> None:
        self.read = 0        # done 里数到第几条了
        self.misses = 0
        self.walled = False  # 现在停在登录页上：同一页只数一次
        self.told = False

    def note(self, done: list[str], texts: list[str]) -> str:
        """看完画面叫一次：要提醒的话，没有是空的。"""
        for line in done[self.read:]:
            searched = line.startswith(planner.SEARCHED) and _EMPTY.search(line[:600])
            unread = line.startswith(planner.FETCHED) and " 失败：" in line[:600]
            self.misses += bool(searched or unread)
        self.read = len(done)
        walled = any(len(t) <= login_gate.FORM_MAX and login_gate.FORM.search(t) for t in texts)
        self.misses += walled and not self.walled
        self.walled = walled
        if self.told or self.misses < MISSES:
            return ""
        self.told = True
        return NOTE.format(n=self.misses)
