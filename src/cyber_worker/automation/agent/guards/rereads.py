"""整页读完了又原样读一遍（redundant read）：页面没变，读到的还是那些，拦下来让它用手上的。

只管读到了头的：没到头的接着读、换了页面、动过手（点、滚、打字、等新内容）以后再读都照常。
"""
from __future__ import annotations

import json

from cyber_worker.automation.agent.guards.progress import SCREEN_ACTS, WAITS
from cyber_worker.automation.agent.tools.read import END_MARK

READS = frozenset({"read_all"})
WHOLE = (END_MARK, "读全了")  # 读的结果里写着这些 = 读到头了
NOTE = ("提醒：这一页刚才已经从头到尾读全了，之后没动过它，再读还是这些，这次没有读。读到的在「这件事里看过的内容」里："
        "够回答就交差；不够就说清缺什么，换个地方找（点进某一条、换个网页、上网查）")


class Rereads:
    def __init__(self) -> None:
        self.asked = ""       # 正在读的那次怎么写的
        self.whole: set[str] = set()  # 读到了头的读法；动过手就清空

    def hold(self, tool: str, args: dict, done: list[str]) -> str:
        """要拦下时返回写给模型的话。"""
        if self.asked:
            told = next((x for x in reversed(done) if not x.startswith(("提醒", "记下"))), "")
            if any(w in told for w in WHOLE):
                self.whole.add(self.asked)
            self.asked = ""
        if tool in SCREEN_ACTS or tool in WAITS:
            self.whole.clear()
        if tool not in READS or args.get("more"):
            return ""
        way = json.dumps({"direction": "down", **{k: v for k, v in args.items() if v not in ("", None)}},
                         ensure_ascii=False, sort_keys=True)
        if way in self.whole:
            return NOTE
        self.asked = way
        return ""
