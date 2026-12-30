"""用户要把内容读到什么程度：从他的话里看是不是「全部、读到底」，还是说了看多少就够。

「把评论全部看完」要读到底；「把字全部删掉」是操作，「一共刷了几个」是问数量，「往下滚两三屏」说好了看多少，都不用。"""

from __future__ import annotations

import re

# 用户口述要发、要写的内容（「说今天好累」「发：……」、引号里的）：里面的「今天」「看」是内容，不是要它去读
DICTATED = re.compile(r"「[^」]*」|“[^”]*”|\"[^\"]*\"|(?<!说)说(?!说)[:：]?[^，。！？,!?\n]*|[:：][^，。！？,!?\n]*")

READING = re.compile(r"看|读|翻|浏览|评论|回复|消息|聊天|记录|内容|帖|动态|文章|列表|结果")

SPAN = re.compile(r"今天|昨天|前天|最近\s*[0-9一二两三四五六七八九十几]*\s*(?:天|周|个月|小时)?|这几天|这周|本周|这个月|本月"
                  r"|[0-9一二两三四五六七八九十]+\s*(?:天|周|个月|小时)(?:内|以内|里|来)|以来")

_CLAUSE = re.compile(r"[，。；！？,;!?\n]|然后|接着|再(?=[^，。]{0,3}(?:把|删|关|退|发|点))|并且")
_EVERY = re.compile(r"全部|所有|都看|都读")
_TO_END = re.compile(r"看完|读完|从头到尾|最后一[条个页]|(?:滚|翻|划|滑|拉|看|读)到底"
                     r"|(?:一共|总共)\s*有?\s*(?:多少|几)\s*[条个楼]?\s*(?:评论|回复|消息|留言|帖)")
_LOOK = re.compile(r"看|读|浏览|翻|总结|整理|列(?:出|给)|告诉|数一?数")
_OPERATE = re.compile(r"删|清空|清除|清掉|去掉|擦|撤|取消|关掉|关闭|退出|点赞|标(?:为|记|成)|选中"
                      r"|全选|勾|移|复制|粘贴|填|替换|改成|剪|下载|发送")

_N = r"(?:[2-9]|[1-9]\d+|[二两三四五六七八九十几][二两三四五六七八九十]?)"
# 说好了看多少：滚几屏、翻几次、刷几个、看几条。「看一下」「最后一条」不是数量
_AMOUNT = re.compile(rf"(?:滚|翻|划|滑|刷|拉)[^，。；,;]{{0,6}}?(?:{_N}\s*(?:屏|次|下|页|条|个)|一\s*(?:屏|页|次))"
                     rf"|(?:看|读|前|最新|最近|最热)[^，。；,;]{{0,4}}?{_N}\s*(?:屏|页|条)")


def span_of(task: str) -> str:
    """说了一段时间（「最近三天的」「今天的」）：也要读到那段的头。没说是空。"""
    said = DICTATED.sub(" ", task)
    m = SPAN.search(said)
    return m.group(0) if m and READING.search(said) and not _AMOUNT.search(said) else ""


def wants_all(task: str) -> bool:
    """要把内容读到底。"""
    said = DICTATED.sub(" ", task)
    if not READING.search(said):
        return False
    said = said.replace("已读", "")  # 「全部标为已读」是操作
    clauses = [c for c in _CLAUSE.split(said) if c]
    if any(_EVERY.search(c) and READING.search(c) and (_LOOK.search(c) or not _OPERATE.search(c)) for c in clauses):
        return True  # 「全部」管着要看的内容：就算前面说了滚几屏，也以「全部」为准
    return any(_TO_END.search(c) for c in clauses) and not _AMOUNT.search(said)
