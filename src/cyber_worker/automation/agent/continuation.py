"""长内容里的「接着看」控件分类（continuation controls）：聊天记录、评论区、帖子、动态、朋友圈通用。

每种平台叫法不同，作用就这几种：
- FULL_TEXT 展开一条被折叠的正文（展开全文、阅读全文、see more）：总是点，正文才完整；
- REPLIES   展开一条下面的回复（楼中楼、N 条回复、点击查看、view replies）：按回复多少决定点不点；
- MORE      再加载一批 / 下一页（加载更多、查看更多评论、load more、next page）：接着读就点；
- WALL      要登录才能往下看（登录后查看更多）：读到这里为止，先问用户要不要登录；
- END       列表到底了（没有更多了、已经到底）：读到头了。
平台的说法可以另外补（read_profile），补的词和自带的一起用。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

FULL_TEXT, REPLIES, MORE, WALL, END = "full_text", "replies", "more", "wall", "end"
KINDS = (FULL_TEXT, REPLIES, MORE, WALL, END)

CONTROL_MAX = 24  # 字比这还多的是正文（里面恰好有「展开」两个字），不是按钮

_NUM = r"(?:\d[\d,.]*\s*[万wk]?|[一二两三四五六七八九十百千万]+)"

PATTERNS: dict[str, str] = {
    WALL: r"登录(后|以后|之后)?(才能|可以|即可|可)?(查看|看|浏览|阅读)|请先登录|登录查看|登录后.{0,8}(评论|回复|内容)"
          r"|sign in to (see|view|read)|log ?in to (see|view|read)",
    END: r"^(没有更多|没有更早|已经到底|到底了|已显示全部|暂无更多|没有更多(评论|内容|回复|消息|了)|—*\s*end\s*—*$|no more)",
    REPLIES: rf"{_NUM}\s*条回复|点击查看|查看(全部)?\s*{_NUM}?\s*条?回复|更多回复|展开\s*{_NUM}?\s*条?回复"
             rf"|查看{_NUM}条评论|(view|show|see)\s+(all\s+)?{_NUM}?\s*(more\s+)?repl(y|ies)|{_NUM}\s+repl(y|ies)",
    FULL_TEXT: r"^(展开|展开全文|全文|阅读全文|显示全部|展开更多|查看全文|\.{3}\s*更多|…\s*更多)$"
               r"|^(see more|read more|show full|\.\.\. ?more)$",
    MORE: r"加载更多|加载更早|查看更早|"
          r"查看更多|更多评论|显示更多|下一页|再看\d+条|load more|show more|more comments|next page|see more comments",
}

# 收回去的、往回翻的、离开这一页的：不点；灰的点了也没用
_NOT = re.compile(r"灰的，按不了|收起|上一页|折叠|^返回|^回到|hide|collapse", re.I)
_NEXT = re.compile(r"下一页|next page|余下全文|剩余全文", re.I)  # 本来就是换一页接着读

_COUNT = re.compile(rf"({_NUM})\s*条(回复|评论)|({_NUM})\s+(repl|comment)", re.I)

_CN = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def compile_words(extra: dict[str, Iterable[str]] | None = None) -> dict[str, re.Pattern]:
    """自带的说法加上这个平台补的（extra：种类 → 几个原样出现的词），每种一个正则。"""
    out = {}
    for kind in KINDS:
        words = [re.escape(w) for w in (extra or {}).get(kind, ()) if w]
        out[kind] = re.compile("|".join([PATTERNS[kind], *words]), re.I)
    return out


DEFAULT = compile_words()


def kind_of(text: str, words: dict[str, re.Pattern] = DEFAULT) -> str | None:
    """这段字是哪种「接着看」的控件；都不是（正文、普通按钮）给 None。先认登录墙和到底，再认回复、全文、更多。"""
    t = " ".join((text or "").split())
    if not t or _NOT.search(t):
        return None
    if words[WALL].search(t) and len(t) <= CONTROL_MAX + 10:
        return WALL
    if len(t) > CONTROL_MAX:
        return None
    for kind in (END, REPLIES, FULL_TEXT, MORE):
        if words[kind].search(t):
            return kind
    return None


def leaves(text: str, link: str, page: str) -> bool:
    """这个「接着看」其实是个链接，点了会离开正在读的这一页（文章末尾的「查看更多」多半去首页）：不点。
    翻到下一页的照点，但要还在同一个网站；认不出网址的（脚本按钮、手机、普通程序）不拦。"""
    to, here = urlsplit(link or ""), urlsplit(page or "")
    if to.scheme not in ("http", "https") or not here.netloc:
        return False
    if to.netloc != here.netloc:
        return True
    return to.path.rstrip("/") != here.path.rstrip("/") and not _NEXT.search(text or "")


def count_of(text: str) -> int | None:
    """「共548条回复」「3.2万条回复」「12 replies」里的数。写的不是数字（点击查看）给 None。"""
    m = _COUNT.search(text or "")
    if not m:
        return None
    raw = (m.group(1) or m.group(3) or "").replace(",", "").strip().lower()
    scale = 10000 if raw.endswith(("万", "w")) else 1000 if raw.endswith("k") else 1
    raw = raw.rstrip("万wk").strip()
    try:
        return int(float(raw) * scale)
    except ValueError:
        pass
    if raw in _CN:
        return _CN[raw]
    if raw.startswith("十"):  # 十、十二
        return 10 + _CN.get(raw[1:], 0)
    if len(raw) == 2 and raw[1] == "十":  # 二十
        return _CN.get(raw[0], 1) * 10
    return None


# 一行字里表示「点这里」的那几个字（「共 4 条回复，点击查看」里的「点击查看」）：真点时落在它上面
_CLICK_WORDS = re.compile(r"点击查看|查看(全部|更多)?\s*\d*\s*条?(回复|评论)?|展开(全文|更多)?\s*\d*\s*条?回复|展开(全文|更多)?"
                          r"|加载更多|显示更多|阅读全文|全文|更多回复"
                          r"|read more|(view|show|see|load)(\s+all)?(\s+more)?(\s+\d+)?(\s+(repl(y|ies)|comments?))?", re.I)


def clickable_words(text: str) -> str:
    """这段控件字里真正要点的那几个字；整段就是按钮字（短）或认不出时给空（按整个控件点）。"""
    t = " ".join((text or "").split())
    m = _CLICK_WORDS.search(t)
    if m is None or len(m.group().strip()) >= len(t) - 1:
        return ""
    return m.group().strip()
