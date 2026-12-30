"""长任务的上下文管理（context management）：分层压缩，先无损、后有损。

第 1 层，工具结果存储（tool result storage）：一条结果太长（读了一整页、一长串评论），模型这一问只看开头和结尾，
全文存在这件事的结果库里，编号给它，要哪段用 read_result 翻。同一条每次折出来一模一样，消息前缀不变，缓存照样命中。

第 2 层，结构化小结（structured compaction）：对话超过预算要从头再来时，如果「已做」那一长串本身也放不下，
就把较早的几十步交给模型写成一份固定几节的小结（要做什么、做成了什么、试过不行的、记下的数据、还剩什么），
最近几步原样保留；小结往后追加着更新（增量），不每次重写全部。
模型写小结连着失败就熔断（circuit breaker），改成按程序把每条截短，绝不卡住任务。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from cyber_worker.engine.ports.llm import LLM, LLMError, LLMTooLong, LLMUnavailable, Message

RESULT_MAX = 16000  # 一条结果超过这么多字就存起来，只给开头和结尾；多读几千字比多问一次模型快得多
HEAD, TAIL = 2400, 800  # 存起来的那条给模型看开头、结尾各多少字
PAGE = 6000  # read_result 一次给多少字

KEEP_RECENT = 12  # 压缩时最近这么多条「已做」原样留着
FOLD_SHARE = 0.5  # 从头再来时「已做」占预算超过这么多，就把较早的写成小结
SUMMARY_MAX = 3000  # 小结最多多少字
BRIEF_LINE = 160  # 熔断以后按程序截短：每条留多少字
BREAKER = 2  # 小结连着写坏几次就不再找模型写

log = logging.getLogger(__name__)

PROMPT = Path(__file__).parent.parent / "prompts" / "compact.md"


@dataclass
class ResultStore:
    """一件事里存起来的长结果。编号从 1 起，同一段文字只存一次。"""

    texts: list[str] = field(default_factory=list)
    _ids: dict[str, int] = field(default_factory=dict)

    def keep(self, text: str) -> int:
        if (n := self._ids.get(text)) is None:
            self.texts.append(text)
            n = self._ids[text] = len(self.texts)
            log.info("长结果存为 #%d（%d 字）", n, len(text))
        return n

    def folded(self, line: str) -> str:
        """一条结果：不长原样给；太长存起来，给开头 + 结尾 + 怎么翻。"""
        if len(line) <= RESULT_MAX:
            return line
        n = self.keep(line)
        return (f"{line[:HEAD]}\n……（这条结果太长：全文 {len(line)} 字存为结果 #{n}，中间省略了 "
                f"{len(line) - HEAD - TAIL} 字；要看中间哪段用 read_result，args `id`: {n}、`from`: 从第几个字起）……\n"
                f"{line[-TAIL:]}")

    def fold(self, done) -> tuple[str, ...]:
        return tuple(self.folded(x) for x in done)

    def page(self, n: int, start: int = 0) -> str:
        """read_result：第 n 条从第 start 个字起的一页。"""
        if not 1 <= n <= len(self.texts):
            have = f"现有 #1–#{len(self.texts)}" if self.texts else "这件事还没有存起来的结果"
            return f"没有结果 #{n}（{have}）"
        text = self.texts[n - 1]
        start = max(0, min(int(start), len(text)))
        end = min(len(text), start + PAGE)
        more = f"；后面还有 {len(text) - end} 字，接着看用 `from`: {end}" if end < len(text) else "；到结尾了"
        return f"结果 #{n} 第 {start}–{end} 字（共 {len(text)} 字{more}）：\n{text[start:end]}"


@dataclass
class Summary:
    """较早几步的小结：text 概括了「已做」的前 upto 条。"""

    text: str = ""
    upto: int = 0
    failures: int = 0  # 模型写小结连着失败几次（到 BREAKER 就熔断）


def brief(lines) -> str:
    """不找模型：每条截短（熔断、没接模型时用）。"""
    return "\n".join(f"- {x[:BRIEF_LINE]}{'…' if len(x) > BRIEF_LINE else ''}" for x in lines)


def summarize(llm: LLM, task: str, before: str, lines) -> str | None:
    """请模型把较早的几步写成固定几节的小结；before 是上一次的小结（增量往上补）。写不出返回 None。"""
    shown = "\n".join(f"- {x}" for x in lines)
    ask = (f"用户要做的事：{task}\n\n"
           + (f"上一次的小结（在它基础上补，别丢里面的数据）：\n{before}\n\n" if before else "")
           + f"这之后又做了的（按先后）：\n{shown}")
    try:
        text = llm.chat([Message("system", PROMPT.read_text(encoding="utf-8")), Message("user", ask)],
                        think=False, max_tokens=1500, max_seconds=90)
    except (LLMUnavailable, LLMError, LLMTooLong):
        return None
    text = text.strip()
    return text[:SUMMARY_MAX] if text else None


def compacted(summary: Summary, task: str, done: tuple[str, ...], budget: int,
              write: Callable[[str, str, tuple[str, ...]], str | None] | None) -> Summary:
    """从头再来前：「已做」太长就把较早的（最近 KEEP_RECENT 条之外）并进小结。写不了小结按程序截短。"""
    rest = done[summary.upto:]
    if sum(len(x) for x in rest) <= budget * FOLD_SHARE or len(rest) <= KEEP_RECENT:
        return summary
    cut = len(done) - KEEP_RECENT
    older = done[summary.upto:cut]
    text = write(task, summary.text, older) if write is not None and summary.failures < BREAKER else None
    log.info("「已做」%d 条放不下：前 %d 条并进小结（%s）", len(done), cut, "模型写的" if text else "截短")
    if text is None:
        failures = summary.failures + (write is not None and summary.failures < BREAKER)
        text = _last_lines("\n".join(x for x in (summary.text, brief(older)) if x), SUMMARY_MAX)
        return Summary(text, cut, failures)
    return Summary(text, cut, 0)


def _last_lines(text: str, limit: int) -> str:
    """太长时从前面整行整行地去掉，留最近的。"""
    lines = text.split("\n")
    while len(lines) > 1 and sum(len(x) + 1 for x in lines) > limit:
        lines.pop(0)
    return "\n".join(lines)


def summary_block(summary: Summary) -> str:
    return (f"## 前情提要（前 {summary.upto} 步做过的事的小结；下面「这句话已做」只列这之后的）\n{summary.text}"
            if summary.text else "")
