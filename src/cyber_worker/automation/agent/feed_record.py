"""读长内容时一条条记录的统一格式（谁、什么时候、说了什么、几个赞、几条回复），各平台通用。
字段照社交内容通用的数据格式（ActivityStreams 的 Note：attributedTo / published / content / likes / replies）取名，
从同一条里连着的几段字（「甲一 | LV6 | 东西用两天就坏了 | 2天前 | 26 | 回复」）认出来；认不出的那样空着。"""

from __future__ import annotations

import re
from datetime import datetime

from cyber_worker.automation.agent import feed_table
from cyber_worker.automation.agent.continuation import count_of
from cyber_worker.automation.agent.timebound import time_of
from cyber_worker.automation.feed import when

SEP = " | "  # entries 把同一条的几段字连起来用的
WHO_MAX = 24  # 名字最多这么长
_BADGE = re.compile(r"^(LV|Lv|lv)\s*\d+$|^\d+楼$|^#\d+$|^(UP主|作者|楼主|置顶|热评|精选|管理员|群主|博主)$")
# 名字旁的装扮编号（「NO. 004411」「CD.」「011745」）：不是正文、不是赞数
DECOR = re.compile(r"^[A-Z]{1,4}\.(\s*\d{3,})?$|^0\d{3,}$")
_LIKES = re.compile(r"^(赞|点赞|like[sd]?)?\s*(\d[\d,.]*\s*[万wk]?)$", re.I)
_ACTION = re.compile(r"^(?:[👍👎💬❤♡♥🤍]\ufe0f?\s*)?"  # 按钮字前面常带个图标
                     r"(回复|点赞|赞|分享|转发|举报|评论|删除|复制|更多|reply|share|like|report|past|favorite|hide|flag|"
                     r"parent|context|next|prev|root|edit|permalink|\[[-+–]\])$", re.I)


CLOCK = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")  # 光写「时:分」的多半是视频时长：不当发布时间


def dated(part: str) -> bool:
    """这段字是发布时间（「2小时前」「12-10」「3 hours ago」）。"""
    p = part.strip()
    return bool(p) and len(p) <= when.LONGEST and not CLOCK.match(p) and when.parse(p) is not None


def split_merged(line: str) -> list[str]:
    """几条被连成了一串（网页没给每条一个外框）：一条到「发布时间 → 赞数、回复按钮」这段末尾为止，从那里切开
    （后面那条被屏幕边切掉、没露出时间的也切开）。没有发布时间的不动。"""
    parts = [p for p in line.split(SEP) if p.strip()]
    if not any(dated(p) for p in parts):
        return [line]
    out: list[list[str]] = [[]]
    timed = closing = False
    for p in parts:
        meta = dated(p) or plain_meta(p)
        if closing and not meta:  # 上一条的时间、赞、按钮都过去了：下一条开始
            out.append([])
            timed = closing = False
        out[-1].append(p)
        if dated(p):
            timed = True
        elif timed and _ACTION.search(p.strip()):
            closing = True
    return [SEP.join(x) for x in out if x]


def is_item(line: str) -> bool:
    """像一条内容（评论、消息、帖子）：同一条里有好几段字，其中有一段像正文。标题、按钮、导航是一段。"""
    parts = [p for p in line.split(SEP) if p.strip()]
    return len(parts) >= 2 and any(len(p.strip()) >= 2 and not plain_meta(p) and not _only_time(p) for p in parts)


def _only_time(part: str) -> bool:
    """这一段只是个时间（「21分钟前」）：一行里只有时间、赞数、「回复」的是上一条的尾巴，不是一条。"""
    p = part.strip()
    return len(p) <= when.LONGEST and (dated(p) or bool(CLOCK.match(p)))


def plain_meta(part: str) -> bool:
    p = part.strip()
    return bool(_BADGE.search(p) or _LIKES.search(p) or _ACTION.search(p))


AVATAR = re.compile(r"^\[图片，没写名字")  # 没写说明的图（头像、表情）
SENTENCE = re.compile(r"[。！？!?，,；;…]|\s\S+\s")  # 像一句话（有标点、好几个词）：不是名字


# 评论旁的 IP 属地（「· 浙江」「上海」）：不是正文
REGION = ("北京|天津|上海|重庆|河北|山西|辽宁|吉林|黑龙江|江苏|浙江|安徽|福建|江西|山东|河南|湖北|湖南|广东|海南|"
          "四川|贵州|云南|陕西|甘肃|青海|台湾|内蒙古|广西|西藏|宁夏|新疆|香港|澳门|中国台湾|中国香港|中国澳门|"
          "美国|日本|韩国|英国|加拿大|澳大利亚|新加坡|德国|法国|俄罗斯|马来西亚|泰国|未知")
_REGION_PART = re.compile(rf"^(IP属地[:：]?\s*)?({REGION})$")
_REGION_TAIL = re.compile(rf"\s*[·•]\s*(IP属地[:：]?\s*)?({REGION})$|\s+(IP属地[:：]?\s*)?({REGION})$")


_TAIL_BUTTON = re.compile(r"(\s+(喜欢|赞|点赞|回复|分享|举报|like|reply))+$", re.I)


def tidy_text(text: str) -> str:
    """正文收尾：去掉零宽空格、贴在后面的 IP 属地和按钮字（「… 上海」「… 喜欢」）。"""
    t = text.replace("\u200b", " ").strip()
    for _ in range(2):
        t = _TAIL_BUTTON.sub("", _REGION_TAIL.sub("", t)).strip(" ·•")
    return t


def _pieces(line: str) -> list[str]:
    """按连接符和零宽空格（有的网站拿它隔开「属地 · 回复 · 赞」）切开，去掉 IP 属地。"""
    out = []
    for part in re.split(r"\s*\|\s*|\u200b", line):
        part = _REGION_TAIL.sub("", part.strip()).strip(" ·•")
        if part and not _REGION_PART.match(part):
            out.append(part)
    return out


def record_of(line: str, now: datetime | None = None, acted: bool = False) -> dict:
    """一条连起来的字 → {who, time, text, likes, replies}。正文 = 剩下最长的那段（再加上它后面的短句）。
    acted：这一条旁边有赞、回复这些按钮（字里没写出来的）。"""
    now = now or datetime.now()
    parts = _pieces(feed_table.without_pager(line))
    rec: dict = {"who": "", "time": "", "text": "", "likes": None, "replies": None}
    rest: list[str] = []
    buttons = 0  # 按钮字、回复数有几段：只剩一个短词时它是名字（帖子标题行：「名字 | past | favorite | 71 comments」）
    while parts and AVATAR.match(parts[0]):  # 开头没写名字的图是头像
        parts.pop(0)
    decor = [bool(DECOR.match(p)) for p in parts]
    parts = [p for i, p in enumerate(parts) if not decor[i] and not (  # 装扮编号挨着的没写名字的图是装扮本身
        AVATAR.match(p) and ((i > 0 and decor[i - 1]) or (i + 1 < len(parts) and decor[i + 1])))]
    liked = acted or any(_ACTION.search(p) for p in parts)
    for p in parts:
        if not rec["time"] and len(p) <= when.LONGEST and (time_of(p, now) is not None or when.parse(p, now)):
            rec["time"] = p
        elif rec["replies"] is None and (n := count_of(p)) is not None and len(p) <= WHO_MAX:
            rec["replies"] = n
        elif (m := _LIKES.search(p)) and rec["likes"] is None and (rest or rec["time"] or buttons):  # 正文、时间、按钮后的数：赞
            if m.group(1) or liked:  # 光一个数、旁边没有「赞」「回复」的说不清是什么（页码、序号），不当赞数
                rec["likes"] = m.group(2)
        elif _BADGE.search(p) or _ACTION.search(p):
            buttons += 1
            continue
        else:
            rest.append(p)
    if len(rest) >= 2 and len(rest[0]) <= WHO_MAX and not rest[0].startswith("@") and (
            len(rest[0]) <= max(len(x) for x in rest[1:])
            or (rec["time"] and not SENTENCE.search(rest[0]))):  # 带时间的一条：开头像名字的短字就是名字（回复只有「up」）
        rec["who"] = re.sub(r"\s+(up|UP|UP主|作者)$", "", rest.pop(0))  # 名字后面连着的作者标
    elif len(rest) == 1 and rec["time"] and buttons >= 2 and not SENTENCE.search(rest[0]) and len(rest[0]) <= WHO_MAX:
        rec["who"] = rest.pop(0)
    rec["text"] = " ".join(rest)
    return rec


HEAD = 24  # 拿正文开头这么多个字认是哪条
HEAD_MIN = 4  # 正文短于这么多字的认不准，不对


def _squash(text: str) -> str:
    """比字用：去掉空白和连接各段的竖线（同一句话在控件里可能被拆成几段）。"""
    return re.sub(r"[\s|]+", "", text).casefold()


def _known(facts: list[dict]) -> dict[str, dict]:
    """正文开头 → 认出的那条。"""
    known: dict[str, dict] = {}
    for f in facts:
        head = _squash(f.get("text", ""))[:HEAD]
        if len(head) >= HEAD_MIN:
            known.setdefault(head, f)
    return known


def _hit(line: str, known: dict[str, dict]) -> str | None:
    flat = _squash(line)
    return max((h for h, f in known.items() if h in flat and _squash(f.get("who", "")) in flat), key=len, default=None)


TIMED = 0.6  # 认出的有这么多带时间，就只认带时间的
KNOWN_FROM = 3  # 认出这么多条以上，才拿结构认出的来去掉列表外的


def inside_list(feed: list[dict]) -> list[dict]:
    """只留列表里的：第一条认出的记录之前、最后一条之后没认出的（导航、视频标题、页脚）不算；认出的大多带时间时，
    只拿带时间的定首尾，中间不带时间的（每屏都读进来的固定导航栏）也不算。没认出但带时间的照样留（短评论认不准，
    不能丢）。上级序号跟着挪，上级被去掉了就不挂。"""
    at = [i for i, rec in enumerate(feed) if rec.get("known")]
    if len(at) < KNOWN_FROM:
        return feed
    timed = sum(1 for i in at if feed[i].get("time")) >= TIMED * len(at)
    if timed:  # 认出的大多带时间：没时间的（第一屏没评论时被当成一串的导航、标签）不是一条
        at = [i for i in at if feed[i].get("time")]
    lo, hi = at[0], at[-1] + 1
    if timed:  # 头尾没认出、但带发布时间的（最新几条常在认出的第一条前面）也是列表里的
        posted = [i for i, rec in enumerate(feed) if dated(str(rec.get("time") or ""))]
        lo, hi = min([lo, *posted[:1]]), max([hi, *(i + 1 for i in posted[-1:])])
    out: list[dict] = []
    moved: dict[int, int] = {}
    for k in range(lo, hi):
        rec = feed[k]
        if timed and not rec.get("time"):
            continue
        moved[k] = len(out)
        rec = dict(rec)
        if rec.get("parent") is not None:
            rec["parent"] = moved.get(rec["parent"])
        out.append(rec)
    return out


def with_facts(feed: list[dict], lines: list[str], facts: list[dict]) -> list[dict]:
    """按页面结构认出来的各条（automation/feed：名字、时间、回复谁、楼中楼的上级）对回拼好的一行行：
    正文开头在这行里、名字也在这行里才算同一条；对上的用认出来的名字和时间，上级是前面对上它上级正文的那条。
    对不上的照旧（从字里猜的）。"""
    known = _known(facts)
    if not known:
        return feed
    matched: list[str | None] = []
    for rec, line in zip(feed, lines, strict=True):
        hit = _hit(line, known)
        matched.append(hit)
        if hit is None:
            continue
        rec["known"] = True
        f = known[hit]
        rec["who"] = f.get("who", "")  # 按结构认出来的为准：没写名字就是没有，不再从字里猜
        rec["text"] = f.get("text") or rec["text"]
        if f.get("time"):
            rec["time"] = f["time"]
        if f.get("at"):
            rec["at"] = f["at"]
        if f.get("reply_to"):
            rec["reply_to"] = f["reply_to"]
    for i, hit in enumerate(matched):
        if hit is None:
            continue
        up = _squash(known[hit].get("parent_text", ""))[:HEAD]
        if len(up) >= HEAD_MIN:
            j = next((k for k in range(i - 1, -1, -1) if matched[k] == up), None)
            if j is not None:
                feed[i]["parent"] = j
    return feed


SAME_TEXT = 20  # 这么长的话，同一个人说的就算同一条（不再比时间）


POSTED_MIN = 5  # 至少这么多条带发布时间
POSTED_SHARE = 0.3  # 又占这么多：旁边栏（推荐视频）读进来再多，评论仍是这一串的主体


_POSTED_HEAD = re.compile(r"^(发布于|编辑于|发表于|posted|published|edited)", re.I)
_RELATIVE = re.compile(r"(秒|分钟|小时|天|周|个月|月|年)前|刚刚|昨天|前天|\b(ago|just now|yesterday)\b", re.I)
SAME_FORM = 0.7  # 这么多条是同一种时间写法：首尾写法不同、带「发布于」的不是这一列的


def _form(time: str) -> str:
    t = time.strip()
    return "posted" if _POSTED_HEAD.match(t) else "relative" if _RELATIVE.search(t) else "other"


def same_list_edges(feed: list[dict]) -> list[dict]:
    """评论区读到底会带进下面的回答 / 正文（「发布于 2026-12-13 12:09」），评论都写「N 分钟前」：
    大多数是同一种写法时，首尾连着的、写成「发布于…」的去掉。上级序号跟着挪。"""
    forms = [_form(str(rec.get("time") or "")) for rec in feed]
    timed = [f for f in forms if f != "other"]
    if len(timed) < KNOWN_FROM or forms.count("relative") < SAME_FORM * len(timed):
        return feed
    lo, hi = 0, len(feed)
    while lo < hi and forms[lo] == "posted":
        lo += 1
    while hi > lo and forms[hi - 1] in ("posted", "other") and any(f == "posted" for f in forms[hi - 1:]):
        hi -= 1
    if (lo, hi) == (0, len(feed)):
        return feed
    out: list[dict] = []
    moved: dict[int, int] = {}
    for k in range(lo, hi):
        moved[k] = len(out)
        out.append(dict(feed[k]))
    for rec in out:
        if rec.get("parent") is not None:
            rec["parent"] = moved.get(rec["parent"])
    return out


def dated_only(feed: list[dict]) -> list[dict]:
    """不少条带发布时间（评论、帖子）时，不带的不是一条（导航栏、推荐视频卡片：卡片上的「08:44」是时长）。
    带时间的不够多（聊天记录只写「时:分」、商品列表没时间）就原样返回。上级序号跟着挪，上级被去掉了就不挂。"""
    said = [rec for rec in feed if str(rec.get("text") or "").strip()]
    posted = [rec for rec in said if dated(str(rec.get("time") or ""))]
    if len(posted) < POSTED_MIN or len(posted) < POSTED_SHARE * len(said):
        return feed
    out: list[dict] = []
    moved: dict[int, int] = {}
    for k, rec in enumerate(feed):
        if dated(str(rec.get("time") or "")):
            moved[k] = len(out)
            out.append(dict(rec))
    for rec in out:
        if rec.get("parent") is not None:
            rec["parent"] = moved.get(rec["parent"])
    return out


def _unsure_who(who) -> bool:
    """名字没认出，或者认成了 @ 某人（正文开头 @ 的人）。"""
    w = str(who or "").strip()
    return not w or w.startswith("@")


def without_who(who: object, text: str) -> str:
    """正文开头又写了一遍自己的名字（有的页面把名字和正文放在同一个块里）：去掉。"""
    w, t = str(who or "").strip(), text.lstrip()
    if len(w) >= 2 and t.startswith(w) and len(t) > len(w) and not t[len(w)].isalnum():
        return t[len(w):].lstrip(" :：|")
    return text


TIME_SLACK = 180  # 秒：同一个人同一句短话，读到的时间差这么点是同一条（读的时候时间往前走了）


def _near_time(out: list[dict], rec: dict, text: str) -> int | None:
    at = when.parse(str(rec.get("time") or ""))
    if at is None:
        return None
    for j, old in enumerate(out):
        if old.get("who") == rec.get("who") and " ".join(str(old.get("text") or "").split()) == text:
            seen = when.parse(str(old.get("time") or ""))
            if seen is not None and abs((seen - at).total_seconds()) <= TIME_SLACK:
                return j
    return None


def distinct(feed: list[dict]) -> list[dict]:
    """同一个人、同样的话、同样的时间只留第一次（两屏拼接没对上时同一条会读进来两回）。上级序号跟着挪。"""
    out: list[dict] = []
    first: dict[tuple, int] = {}
    said: dict[object, int] = {}
    moved: dict[int, int] = {}
    for k, rec in enumerate(feed):
        rec["text"] = tidy_text(without_who(rec.get("who"), str(rec.get("text") or "")))
        text = " ".join(rec["text"].split())
        # 一段话够长时同一个人说的就是同一条：两屏拼接时时间会读成别的（视频时长、「刚刚」变「1分钟前」）
        key = (rec.get("who"), text) if len(text) >= SAME_TEXT else (rec.get("who"), text, rec.get("time"))
        if key[1] and key in first:
            moved[k] = first[key]
            continue
        if key[1] and len(text) < SAME_TEXT and (j := _near_time(out, rec, text)) is not None:  # 「16 分钟前」又读成「17 分钟前」
            moved[k] = j
            continue
        same = text if len(text) >= SAME_TEXT else (text, rec.get("time")) if rec.get("time") else None
        if same is not None and same in said:  # 同一段话，有一边名字没认出 / 认成了正文里 @ 的人：是同一条（短的还要时间一样）
            j = said[same]
            if _unsure_who(rec.get("who")) or _unsure_who(out[j].get("who")):
                if _unsure_who(out[j].get("who")) and not _unsure_who(rec.get("who")):
                    out[j]["who"] = rec.get("who")
                moved[k] = j
                continue
        moved[k] = len(out)
        if key[1]:
            first[key] = len(out)
            if same is not None:
                said.setdefault(same, len(out))
        out.append(dict(rec))
    for rec in out:
        if rec.get("parent") is not None:
            rec["parent"] = moved.get(rec["parent"])
    return out
