"""交差前核对：画面上还写着没做完、说「在下面」却什么都没给、数字没读过。"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from datetime import date
from difflib import SequenceMatcher

from cyber_worker.automation.agent import list_table
from cyber_worker.automation.agent.clock_seek import asked_span
from cyber_worker.automation.agent.clock_span import minutes_of
from cyber_worker.automation.agent.guards import conflicts, lookups
from cyber_worker.automation.agent.guards.progress import SCREEN_ACTS
from cyber_worker.automation.agent.guards.skim import UNKNOWN, claims_beyond, left_unfinished, not_scrolled, skimmed, unseen_above
from cyber_worker.automation.agent.paging import counts_pages
from cyber_worker.automation.agent.shown_cards import cards_text
from cyber_worker.automation.agent.tools.scroll_shot import SHOT_SHORT
from cyber_worker.engine import (
    bands,
    cite,
    days_off,
    growth,
    item_links,
    planner,
    price_check,
    ranking,
    row_facts,
    stale_claims,
    todays,
)
from cyber_worker.engine.chat import LIVE_HINT
from cyber_worker.engine.planner import login_gate
from cyber_worker.engine.voice import (
    arithmetic,
    article_numbers,
    calc_match,
    entitlement,
    given_terms,
    guessed,
    health_figures,
    limits,
    list_check,
    quotations,
    thinking_aloud,
    urgent,
)
from cyber_worker.engine.voice.budget import over_budget
from cyber_worker.engine.voice.deliverable import (
    INVENTED,
    OVER_BUDGET,
    OVER_UNSAID,
    invented_experience,
    unread_sources,
)
from cyber_worker.engine.voice.figures import added_up, column_total, derived, estimated, gaps, percents

_NUMBER = re.compile(r"\d[\d,.]*\d|\d{2,}")


# 列表的序号（行首「14.」「14、」「14）」、「第 14 条」）是回答自己编的号，不是从页面上读来的数
_ORDINAL = re.compile(r"(?m)^[ \t>*\-]*\d+\s*[.、)）:：](?!\d)|第\s*\d+\s*[条项点个]")


# 回答指着别处：「都在下面」「如下」「往上翻」「👇」
_POINTS = re.compile(r"(?:在|见|列在|放在|写在|附在|往)(?:下面|下方|下边|上面|上方|上边|上翻)|如下[:：]?\s*$|👇|⬇️")


_CLICK_HINT = re.compile(r"点(?:一下|开)?(?:标题|链接|网址|卡片|这里|上面|下面)"
                         r"(?:就|即可|就能|就可以)?(?:能|可以)?(?:打开|看到?|跳过去)")


_CLAUSE = re.compile(r"[^，,。！？!?；;\n]+[，,。！？!?；;]?|\n")


def drop_pointers(answer: str) -> str:
    """回答后面跟着卡片时，去掉指位置的小句（「列在上面了」「点标题就能打开」）：卡片放在哪、怎么点是页面的事，
    模型常说错（卡片其实在回答下面，标题也不能点）。去完什么都不剩就原样返回。"""
    kept = [c for c in _CLAUSE.findall(answer) if c == "\n" or not (_POINTS.search(c) or _CLICK_HINT.search(c))]
    out = "".join(kept).strip()
    if not out:
        return answer
    return re.sub(r"[，,；;]$", "。", out)


def gives_nothing(answer: str) -> bool:
    """回答说内容在上面 / 下面，自己又只有一两行：东西没给出来。"""
    lines = [x for x in answer.splitlines() if x.strip()]
    return bool(_POINTS.search(answer)) and len(lines) < 3


_IN_UNITS = re.compile(r"(\d+(?:\.\d+)?)\s*(万|亿|[kK](?![A-Za-z]))")
_UNIT = {"万": 10 ** 4, "亿": 10 ** 8, "k": 10 ** 3}


def rounded(answer: str, material: str) -> set[str]:
    """回答里按「万、亿」约过的数（546527 写成 54.6 万），读到的内容里有约成它的原数：不算没读到。"""
    said = _IN_UNITS.findall(answer.replace(",", ""))
    if not said:
        return set()
    seen = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", material)}
    out = set()
    for n, unit in said:
        size, places = _UNIT[unit.lower()], len(n.partition(".")[2])
        if any(x >= size / 10 and abs(x / size - float(n)) < 10 ** -places for x in seen):  # 四舍五入、直接截掉都算
            out.add(n)
    return out


# 概数：「都在 2,600 以上」「1,500–3,100 之间」「约 300」，本来就不会原样写在材料里。只认末尾是 0 的
_ABOUT = re.compile(r"(?:约|大概|将近|接近|近|不到|超过|至少|最多)\s*(\d[\d,]*0)(?![\d.])"
                    r"|(\d[\d,]*0)\s*(?:元|块|度|公里)?\s*(?:以上|以下|以内|左右|上下|出头|多(?=[元块个度公，。]))"
                    r"|(\d[\d,]*0)\s*[-–—~～至到]\s*(\d[\d,]*0)\s*(?:元|块|度|公里)?\s*(?:之间|左右)")


def unseen_numbers(answer: str, read: list[str]) -> list[str]:
    """回答里的数（两位以上）在读到的内容里有没有。算出来的结果要显示在屏幕上才算。列表序号不算。"""
    material = "".join(read).replace(",", "").replace(" ", "")
    missing = [n for n in dict.fromkeys(_NUMBER.findall(_ORDINAL.sub(" ", answer))) if n.replace(",", "") not in material]
    if not missing:
        return []
    text = "\n".join(read).replace(",", "")
    near = rounded(answer, text) | {x.replace(",", "") for found in _ABOUT.findall(answer) for x in found if x}
    values = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)}  # 466.3 写成 466.30、39.00 写成 39 是同一个数

    def same(n: str) -> bool:
        if not re.fullmatch(r"\d+(?:\.\d+)?", n):
            return False
        places = len(n.partition(".")[2])
        if not places and float(n) < 100:  # 小的整数碰巧对上的太多，要原样有
            return False
        # 24684.9 写成 24,685、36.57 写成 36.6：四舍五入过的也是它
        return float(n) in values or any(x >= 10 and abs(x - float(n)) <= 0.5 * 10 ** -places + 1e-9 for x in values if x % 1)

    return [n for n in missing if (plain := n.replace(",", "")) not in near and not same(plain)]


# 说做完了：画面上却还写着「还空着 10 格」「剩余 3 个」—— 没做完就交差，比做不成还糟
_DONE_CLAIM = re.compile(r"(?:都|全|已经?|已)(?:部|都)?(?:完成|做完|填完|填好|拼好|走完|处理完|搞定)"
                         r"|全部正确|全对|通关|完成了|做完了|填完了|拼好了")


# 「还剩 3 条命」「还有 2 次机会」是剩下的本钱（游戏的命、机会、血），不是没做完的活
_RESOURCE = r"(?!\s*(?:命|生命|条命|机会|血|滴血|颗心|心|金币|钱|名额|空位|座位|座|位|库存|现货|优惠|券|房|车位))"
_AMOUNT = r"(?![\d.]|\s*(?:[KMGT]B?\b|元|块|%|％|天|分|秒|小时|公里|km))"  # 剩多少流量、钱、时间：不是没做完的活
_LEFT = re.compile(r"(?:还|仍|尚)(?:有|剩|空着|差|没\S{0,2}|未\S{0,2})?\s*(\d+)\s*(?:格|个|步|处|项|题|条|张|关|块|次)"
                   + _RESOURCE
                   + r"|(?:剩余|剩下|未完成|待完成)[：:\s]*(\d+)" + _AMOUNT + r"(?!\s*(?:条|次|颗|滴)?\s*(?:命|生命|机会|血|心))")


_FINISHED = re.compile(r"你赢了|完成[！!了]|已完成|通关|全部正确|胜利|大功告成")


def left_on_screen(answer: str, screen: list[str]) -> str:
    """要交差了，画面上却还写着没做完的数（大于 0）：返回那段字，好告诉模型。
    说了「做完了」的一定要核对；没说也核对（回答只有几个字、像「占位」这样的也算交差）。"""
    told = re.sub(r"\s", "", answer)  # 回答里已经写了这句（「还剩 2 个名额」）：用户知道了，不用再退
    if any(_FINISHED.search(text) for text in screen):  # 画面上已经写着做成了（「你赢了！」）：「还剩 5 张」是对手的，不是没做完
        return ""
    for text in screen:
        for m in _LEFT.finditer(text):
            if int(m.group(1) or m.group(2)) > 0 and re.sub(r"\s", "", m.group(0)) not in told:
                return m.group(0).strip()
    return ""


# 把剩下的交给用户自己做：「你接着玩吧」「轮到你了」
_HAND_OVER = re.compile(r"你(?:就|可以|再)?(?:接着|继续|自己|来)(?:玩|打|用|操作|下|出牌|弄)|交给你|轮到你")
HANDED_OVER = ("借来的窗口这件事做完还留在直播窗里，用户的屏幕上没有它，没法照你说的接着玩 / 用。"
               "要交给用户自己来，就告诉他：说「还给我」或者点直播窗上的「我来操作」，窗口就回到他的屏幕上")
_COUNTED = re.compile(r"一共读到 (\d+) 段")


_TOTAL = re.compile(r"(?:一共|总共|共计|共有|全部|所有|共)\s*(\d+)\s*(?:条|个|篇|则|楼)")


_YOUR_SCREEN = re.compile(r"\b(?:your|you're|you)\b|你的|您的", re.I)  # 画面上对操作的人说的话
_OFF_THE_SCREEN = (planner.ZOOMED, "读画面上的字")  # 做过的事里从画面上认字的记录开头
_YOUR_ANSWER = re.compile(r"(?:你|您)的\s*[^，。,.；;\s]{1,8}")  # 「你的 IQ」中间常带空格


def borrowed_you(answer: str, screen: list[str]) -> str:
    """交差的话里有「你的……」，而这次画面上有对操作的人说的「你 / Your」：多半是照搬了画面上的话（人称没换），
    返回那几个字；没有返回空。真的是说用户自己的东西时模型可以坚持，只退回一次。"""
    hit = _YOUR_ANSWER.search(re.sub(r"「[^」]*」|“[^”]*”", "", answer))  # 引号里是画面上的原话：本来就该照抄
    if not hit or not any(_YOUR_SCREEN.search(x or "") for x in screen):
        return ""
    return hit.group(0)


SAME_ANSWER = 0.85  # 和以前某次回答像到这个程度：多半是照抄了历史里的旧回答


def repeated_answer(answer: str, earlier: list[str]) -> bool:
    """这次的回答和以前某次回答几乎一样（够长才算，「好了」「做完了」不算）。"""
    a = " ".join(answer.split())
    if len(a) < 30:
        return False
    # 历史里的回答后面接着「（给用户看了一张卡片…）」：只拿开头同样长的一段比
    return any(SequenceMatcher(None, a, " ".join(e.split())[:len(a) + 10], autojunk=False).ratio() >= SAME_ANSWER
               for e in earlier if e and len(e) >= 30)


GROUNDED = 0.5  # 回答里这么多的字这次都读到过：是照这次写的，和以前像是因为事情本来就一样


def grounded(answer: str, material: list[str]) -> bool:
    """回答是照这次读到的写的：数都读到过，三个字三个字地看，多数也在这次的内容里。"""
    if unseen_numbers(answer, material):
        return False
    said, seen = (re.sub(r"[\W_]+", "", x) for x in (answer, "".join(material)))
    grams = {said[i:i + 3] for i in range(len(said) - 2)}
    return bool(grams) and sum(g in seen for g in grams) / len(grams) >= GROUNDED


_API_TOTAL = re.compile(r"接口说一共 (\d+) 条")
LOGIN_MARK = "要登录才能看更多"  # tools/network.LOGIN_ASK 的开头
LOGIN_CLAIM = re.compile(r"(要|需要|得|必须)(先)?登录|登录(后|以后|了)?才(能|可以)|不登录(只能|看不到|就)|没登录(只能|看不到)")


LOGIN_WALL = re.compile(r"登录后|登录(查看|看|才|即可|以|继续|解锁)|请(先)?登录|(需要|要|须|必须)(先)?登录|未登录|没登录|"
                        r"log ?in to|sign ?in to|please (log|sign) ?in|login required|" + LOGIN_MARK, re.I)


def unfounded_login(answer: str, evidence: list[str]) -> bool:
    """回答说要登录才能看，可这件事里画面、工具结果、问过的话都没有挡人的说法（页面角上的「登录」按钮不算）：
    是模型自己猜的原因。"""
    return bool(LOGIN_CLAIM.search(answer)) and not any(LOGIN_WALL.search(x) for x in evidence)


NOT_WHOLE = "不能说全部看完了"  # 读长内容的工具没读全时写在结果里的话
_WHOLE_CLAIM = re.compile(r"(全部|全都|都|所有)\S{0,4}(看|读)(完|过)|(看|读)完了?(全部|所有)|一条不[落漏]")
_NO_MORE = re.compile(r"(?:就|只有|仅有)这\S{0,3}(?:条|个|篇)|"
                      r"没有(?:新|别的|其他|其它|更多|再)\S{0,3}(?:消息|内容|评论|记录|回复|帖子)")
_SHORT_READ = re.compile(r"没读全：[^\n]*")  # 按范围读的结果里：哪一头没看到边界、哪里没接上


_ADMITS_SHORT = re.compile(r"没(?:能|有)?(?:截|滚|拍)(?:全|完|到)|(?:只|才)(?:能)?截(?:到|了)"
                          r"|截不[全到完]|不完整|不全|滚不动|没到底|没看到")


def long_shot_short(done: list[str]) -> str:
    """最近一张长图没截全的原因；截全了、没截过长图是空的。"""
    last = next((x for x in reversed(done) if x.startswith("截好了「") and "」失败：" not in x
                 and (SHOT_SHORT in x or "长图" in x.partition("」")[0])), "")
    return last.partition(SHOT_SHORT)[2].partition("。")[0]


def add_long_shot_gap(answer: str, done: list[str]) -> str:
    """长图没截全、退回过还是没说的：程序在回答后面补一句。"""
    gap = long_shot_short(done)
    return f"{answer.rstrip()}\n\n长图没截全：{gap}。" if gap and not _ADMITS_SHORT.search(answer) else answer


_READ_RESULT = ("滚动读", "按范围读", "截长图读", "读列表")  # 读长内容的几种结果各以什么开头
_READ_TIMED_OUT = re.compile(r"读了 \d+ 秒还没到头|时间到了，后面还有没读的")
_READ_UPTO = re.compile(r"只读到「[^」]*」")
_OVER_ALL = re.compile(r"最(?!近|后|好(?:先|是|别|不要))\S|一共|总共|全部|所有|唯一|第[一二三]名|排名|平均|合计")
_ADMITS_PART = re.compile(r"可能漏|没(?:有|能)?(?:读|看|显示|接)(?:到|全|完|上)"
                         r"|(?:只|才)(?:读|看)(?:了|到|完)|读到的(?:这些|部分)")


REST_IS_FINE = "rest_is_fine"


def read_short(done: list[str]) -> str:
    """最近一次读长内容没读全的原因（给用户看的话）；读全了、没读过是空的。"""
    last = next((x for x in reversed(done) if x.startswith(_READ_RESULT)), "")
    if upto := _READ_UPTO.search(last):
        return f"{upto.group(0)}，后面的没看到"
    if NOT_WHOLE in last:
        return "有的地方没读到"
    return "没读到底，后面可能还有" if "只看了这些" in last else ""


def read_long_enough(done: list[str]) -> bool:
    """最近一次已经整整读了一段时间、到点才停：不退回去接着读（多花几分钟，前几名很少变），程序在答案后面写明没读到底。"""
    last = next((x for x in reversed(done) if x.startswith(_READ_RESULT)), "")
    return bool(_READ_TIMED_OUT.search(last)) and not unseen_above(done)


def over_claims(answer: str, done: list[str], note: str = "") -> str:
    """没读全，回答却下了要看完全部才能下的结论（最大、一共、排名），又没说只读了一部分：返回没读全的原因。
    note：画面自己报的滚动位置。"""
    if _ADMITS_PART.search(answer):
        return ""
    if gap := read_short(done):
        return gap if _OVER_ALL.search(answer) else ""
    if not claims_beyond(answer):
        return ""
    return unseen_above(done) or skimmed(done) or left_unfinished(done) or not_scrolled(done, note)


def add_read_gap(answer: str, done: list[str], note: str = "") -> str:
    """退回过还是没说的：程序在回答后面补一句。"""
    gap = over_claims(answer, done, note)
    return f"{answer.rstrip()}\n\n内容没读全：{gap}，上面的结论只算读到的部分。" if gap else answer


def place_note(driver) -> str:
    """画面自己报的滚动位置（手机、平板才有）；电脑上的窗口是空的。"""
    if driver is None:
        return ""
    return getattr(driver, "place_note", str)() or (UNKNOWN if getattr(driver, "touch", bool)() is True else "")


def rest_matters(rt, run, st, answer: str) -> bool:
    """没看到尽头的：没看的那部分会不会让结论变。不会的记下来，交差时也不补「没读全」。"""
    if REST_IS_FINE in st.once:
        return False
    ask = getattr(rt, "unseen_rest", None)
    if ask is None:
        return True
    steps = "\n".join(s.name for s in run.steps if s.name)
    left = bool(left_unfinished(st.done)) and not read_short(st.done)  # 说的是前面离开了的那个列表，不是最后停在的页面
    if ask("；".join([run.text, *st.steers]), answer, steps, *([True] if left else [])):
        return True
    st.once.add(REST_IS_FINE)
    return False


def claims_whole(answer: str, done: list[str]) -> bool:
    """最后一次读长内容没读全（有没接上、没点开的），回答却说全部看完了。"""
    last = next((x for x in reversed(done) if NOT_WHOLE in x or "每一屏都接上了" in x), "")
    owned = re.search(r"可能漏|没读到|没看到|没接上|没看全|没读全", answer)
    return NOT_WHOLE in last and bool(_WHOLE_CLAIM.search(answer)) and not owned


def no_more_unproved(answer: str, done: list[str]) -> str:
    """回答说「就这几条」「没有别的消息了」，可最近一次按范围读没看到边界：返回读的结果里写的那句，没有这回事是空的。"""
    last = next((x for x in reversed(done) if "按范围读" in x), "")
    short = _SHORT_READ.search(last)
    if not short or not _NO_MORE.search(answer) or re.search(r"可能|没读到|没看到|没看全|没读全", answer):
        return ""
    return short.group(0)[:80]


def _worked_on_screen(run) -> bool:
    """这件事里在画面上真做成过动作（划动、手势这类不记进工作流，也算）。"""
    return growth.difficulty(growth.Work(asks=[a for a in run.asks if a.get("tool") in SCREEN_ACTS])) > 0


_MIXED_IN = ("直播间", "广告")  # 一条条刷内容时夹在里面的
_HOW_MANY = re.compile(r"一共|总共|几个|几条|多少[个条]")


def unreported_kinds(task: str, answer: str, thoughts: list[str]) -> list[str]:
    """用户问刷了几个，过程里自己说过碰到直播间、广告，回答里却没提：返回当时说的那几句（去重，按先后）。"""
    if not (_HOW_MANY.search(task) and counts_pages(task)) or all(k in answer for k in _MIXED_IN):
        return []
    said = [t for t in dict.fromkeys(thoughts)
            if any(k not in answer and re.search(rf"(?<!不是)(?<!不是个)(?<!没有){k}", t) for k in _MIXED_IN)]
    return [t[:60] for t in said]


_POSTED = re.compile(r"发布成功|发表成功|投稿成功|发送成功|已发布|已发表|发布完成|审核中"
                     r"|^(?:posted|published|uploaded)\W*$"
                     r"|\byour \w+ (?:was|has been|is) (?:sent|posted|published|uploaded|live)\b|successfully", re.I)
# 还停在编辑页：上面的字是填进去的，不是发出来的
_EDITING = re.compile(r"\s*(发表|发布|立即发布|发布笔记|投稿|post|publish)\s*", re.I)
_SAW = re.compile(r"看到|刷出来|刷出|显示|列表里|出现在|都在")
POST_HEAD = 12  # 正文开头这么多字在画面上，就认得出是这一条


def _flat(text) -> str:
    return re.sub(r"\s", "", str(text or ""))


def posted_on_screen(post: dict, texts: list[str]) -> bool:
    """画面上有没有这条发出去了的样子：写着发布成功，或者离开了编辑页、列表里有它。"""
    if any(_POSTED.search(t) and len(t) <= 40 for t in texts):
        return True
    heads = [h for h in (_flat(post.get("title"))[:POST_HEAD], _flat(post.get("text"))[:POST_HEAD]) if len(h) >= 2]
    return not any(_EDITING.fullmatch(t) for t in texts) and any(h in _flat(t) for h in heads for t in texts)


def not_seen_posted(run, st, answer: str, texts: list[str]) -> str:
    """替用户发了内容、要交差：画面上看不到它，就去核对一次；核对了还看不到，不许说看到了。"""
    post = getattr(run, "ordered", None) or (run.post if getattr(run, "publish", "") == "ok" else None)
    if not post or not texts or posted_on_screen(post, texts):
        return ""
    if st.first("posted"):
        return ("画面上还没看到刚发的这条。去能看到它的地方核对一眼（刷新列表、自己的主页或作品管理），"
                "看到了再说发出去了；看不到就照实说「点了发布，还没看到它出来」。不要再发一遍")
    if _SAW.search(answer) and st.first("posted_claim"):
        return "画面上没有这条，回答里别说看到了、刷出来了：照实说点了发布，还没核对到"
    return ""


OWN_FROM = 200  # 分析、计划、信这类写出来的东西至少这么长；短短一句里的数多半是在报结果
SHRUNK_FROM = 300  # 退回的那份至少这么长，才看重交的是不是只剩几句
SHRUNK = 0.5  # 重交的不到原来的这么多，算正文丢了


def lost_body(answer: str, returned: str) -> bool:
    """重交的回答比退回的那份短了一大截：多半只解释了退回的原因，正文没写。
    原来那份夹着边写边改主意的话，本来就该删短，不算。"""
    return not thinking_aloud.slips(returned) and len(returned) >= SHRUNK_FROM and len(answer) < len(returned) * SHRUNK


def nothing_looked_up(run, done: list[str]) -> bool:
    """要凭据的事一次都没去查。画面上本来就开着的东西（上一件事留下的网页，seen、viewed 里都有）不算。"""
    return not (run.steps or run.sources.items or any(planner.DATA_OPEN in x for x in done))


def nothing_read(run, seen, viewed, done: list[str]) -> bool:
    """这件事没看过画面、没查过资料、一步也没动手：回答是照用户的话想出来、写出来的。"""
    return not (seen or viewed or run.steps or any(planner.DATA_OPEN in x for x in done))


LOOKED_IN_APP = "查 "  # app_query 的结果：视频的分析、记忆、设置，也是读来的
PHONE_LEN = 7  # 这么长的一串数字当电话、编号


def unread_numbers(rt, c, answer: str) -> list[str]:
    """回答里这件事没读到过的数。"""
    run, st, seen = c.run, c.task, c.seen
    # 照用户的话写的（分析聊天、排计划）：打的分、算的数本来就不是读来的；问实时情况的照样核对
    own = len(answer) >= OWN_FROM and nothing_read(run, seen, st.viewed, st.done) and not LIVE_HINT.search(run.text)
    read = [run.text, *st.steers, *st.done, *(t for _, t in seen), *st.viewed, *(x for p in rt._history for x in p)]
    unseen = [] if own else unseen_numbers(answer, read)
    if unseen:  # 读屏念的「13点9分」，回答写 13:09：换成同一种写法再对
        unseen = unseen_numbers(answer, [*read, *map(row_facts.plain, read)])
    if unseen:  # 分析过的视频的名字和总结也给模型看过（视频清单）：从那里答的数不算编的
        unseen = unseen_numbers(answer, [*read, *rt._video_facts()])
    if unseen:  # 合计是程序核对过、确实由各行加出来的：不算没读到
        summed = added_up(answer) | column_total(answer, unseen) | gaps(answer, unseen) | percents(answer, unseen)
        summed |= arithmetic.right_results(answer)
        summed |= derived(unseen, [run.text, *st.steers, *st.done, *st.viewed])
        unseen = [n for n in unseen if n not in summed]
    if unseen:  # 照直说了是估的，不是冒充读来的
        guessed = set(_NUMBER.findall(estimated(answer)))
        unseen = [n for n in unseen if n not in guessed]
    if run.sources.items:  # 查过网的事：电话这类长号码只认这次读到的，以前聊别的事留下的会安错人家
        here = [run.text, *st.steers, *st.done, *(t for _, t in seen), *st.viewed]
        unseen += [n for n in unseen_numbers(answer, here) if n.isdigit() and len(n) >= PHONE_LEN and n not in unseen]
    return unseen


def content_problems(run, marked: str, done: Sequence[str] = (),
                     first: Callable[[str], bool] = lambda _: True) -> list[tuple[str, str]]:
    """改几个字救不了、要模型重做内容的：超了预算、只有标题没有经过、查过网却一个出处都没标。
    （要模型改的话，没改成时告诉用户的话）"""
    out = []
    if over := over_budget(run.text, marked):
        out.append((OVER_BUDGET.format(over), "加起来超了你给的上限"))
    if silent := limits.silent_over(run.text, marked):
        out.append((OVER_UNSAID.format("；".join(f"「{x}」" for x in silent)), "有一样超了你给的上限"))
    if skipped := given_terms.unused(run.text, marked, " ".join(done)):
        out.append((f"用户给的「{'」「'.join(skipped[:4])}」没算进去：{given_terms.WEIGH_ALL}，结论照重新算的写",
                    f"「{'」「'.join(skipped[:4])}」没算进去"))
    if listed := list_check.flaw(run.text, marked):
        out.append(listed)
    if guessed.after_not_found(marked, ()):  # 用户说的、算出来的不算猜；长网页里什么数都有，碰巧对上不算依据
        given = "\n".join([run.text, *(x for x in done if planner.DATA_OPEN not in x)])
        if guess := guessed.flaw(marked, guessed.digits(given)):
            out.append(guess)
    if by_name := guessed.by_name(run.text, marked):
        out.append(by_name)
    if aloud := thinking_aloud.flaw(marked):
        out.append(aloud)
    if misplaced := bands.flaw(marked, done):
        out.append(misplaced)
    if baseless := bands.groundless(run.text, marked, done):
        out.append(baseless)
    if copied := calc_match.flaw(cite.strip(marked), done):
        out.append(copied)
    if lacking := item_links.lacking(run.text, cite.strip(marked), {s.url.rstrip("/"): s.title for s in run.sources.items}):
        out.append((f"用户每一样都要，这几条不行：{'；'.join(lacking)}。先从查到的里找，没有就把它们的型号加「价格」「购买」"
                    "写进同一次 web_search 的 queries 补搜，搜不到的打开卖它的网站在站内搜；链接要是它自己的商品页，"
                    "首页、列表、品牌页、文章都不算。补不到的在那一条里写「没查到商品链接」「没查到价格」，不要拿别的网址顶上",
                    f"{'；'.join(lacking[:4])}"))
    # 只把用户自己的单据加起来：没有外面的条件
    own_papers = not run.sources.items and any(map(health_figures.OWN_FILE.search, done))
    if not own_papers and (unqualified := entitlement.flaw(run.text, marked)):
        out.append(unqualified)
    if run.sources.items and (misquoted := quotations.flaw(cite.strip(marked), [
            run.text, *done, *(f"{s.title}\n{s.text}" for s in run.sources.items)])):
        out.append(misquoted)
    if run.sources.items and (misnumbered := article_numbers.flaw(cite.strip(marked), [
            run.text, *done, *(f"{s.title}\n{s.text}" for s in run.sources.items)])):
        out.append(misnumbered)
    holidays = [h for s in run.sources.items for h in days_off.read(s.text)] if days_off.ASKS.search(run.text) else []
    if off := days_off.wrong(marked, holidays):
        out.append((f"日子算错了：{'；'.join(off[:4])}。照这份改，别的假期也对一遍：\n{days_off.table(holidays, date.today())}",
                    "请几天能连休几天没算准，请假前对着日历再数一遍"))
    if extra := invented_experience(run.text, marked):
        out.append((INVENTED.format("」「".join(extra)), f"「{'」「'.join(extra)}」你没说过，不是真的就删掉"))
    if stale := stale_claims.flaw(marked, run.sources, date.today(), sum(x.startswith(planner.SEARCHED) for x in done) > 1):
        out.append(stale)
    if late := todays.flaw(run.text, marked, run.sources, done, date.today()):
        out.append(late)
    if (thin := cite.headlines_only(run.text, marked, run.sources)) and first("headlines"):  # 再退多半还是搜不到
        out.append((f"用户要讲清楚是怎么回事，可这 {len(thin)} 条标的来源里只有标题，没有经过：{'；'.join(thin)}。"
                   "把这几条的关键词写进一次 web_search 的 queries 一起搜，再把每条讲得最清楚的那个网址"
                   "写进一次 web_fetch 的 urls 一起读，"
                   "照读到的写；搜不到的那条写「只看到标题」，不要照标题猜经过；别的条不动",
                    f"「{'」「'.join(thin)}」只看到标题，经过没查到"))
    if early := lookups.gave_up_early(marked, done):
        out.append(early)
    if bare := cite.uncited(marked, run.sources):
        out.append((bare, "没标出处，里面的数字和说法请再核实一下"))
    elif priced := price_check.unsourced(run.text, marked, run.sources):
        out.append((f"用户要的是现在的价，这几样的价没有依据：{'；'.join(priced)}。把它们的型号加「价格」写进同一次 web_search 的"
                    " queries 一次搜完，照搜到的改、标上出处；"
                    "还搜不到的在价格后面写「（估）」，总价跟着重算；给了预算的，超了就换便宜些的那几样",
                    f"这几样的价没查到依据，下单前看一眼现价：{'；'.join(priced)}"))
    return out


def best_claims(run, answer: str, viewed: Iterable[str] = ()) -> list[str]:
    """「最快、最便宜」说得不对的：和这次读到的一条条比（engine/ranking）。没整段读、一屏屏划着看的，用看过的字（viewed）比。"""
    feed = row_facts.listed(str(x.get("text") or "") for x in getattr(run, "feed", None) or ()) or row_facts.coded(viewed)
    if not feed:
        return []
    asked = asked_span(run.text)
    a, b = (minutes_of(asked[1]), minutes_of(asked[2])) if asked else (None, None)
    span = (a, b) if a is not None and b is not None else None
    return ranking.wrong(row_facts.plain(answer), ranking.rows_of(feed, run.text, span), run.text)


def _mixed(run, c, answer: str) -> list[row_facts.Mixed]:
    read = [*c.task.viewed, *(t for _, t in c.seen), *(str(x.get("text") or "") for x in getattr(run, "feed", None) or ())]
    return row_facts.mixed(answer, read)


def add_mixed_note(run, c, answer: str) -> str:
    """退回过还是没改对的：在回答后面照实提醒一句。"""
    if not (found := _mixed(run, c, answer)):
        return answer
    return f"{answer.rstrip()}\n\n「{'」「'.join(m.row for m in found)}」写的时间、价格和读到的原文对不上，用之前再核对一眼。"


def mixed_rows(run, c, answer: str) -> list[tuple[str, str]]:
    """把原文里的两条拼成了一条的（engine/row_facts）：车次是这趟的、时间却是那趟的。"""
    if not (found := _mixed(run, c, answer)):
        return []
    return [(f"抄串行了：{'；'.join(m.told() for m in found)}。照原文逐条改对：名字、编号、时间、价格都要是同一条的",
             f"「{'」「'.join(m.row for m in found)}」那几条的数和原文对不上，用之前再看一眼")]


def beaten_claims(run, c, answer: str) -> list[tuple[str, str]]:
    """「最快、最便宜」说错了的：每次交都比，退回后又读到更快的也查得出。"""
    if not (beaten := best_claims(run, answer, [*c.task.viewed, *(t for _, t in c.seen)])):
        return []
    return [(f"{'。'.join(beaten)}。照程序排的改：换成真正最快、最便宜的，或者改掉这个说法；"
             "你说的是有别的条件的，就把条件写出来", "「最快、最便宜」是在读到的部分里比的，订之前再看一眼")]


def not_eligible(rt, run, whole: str) -> tuple[str, str] | None:
    """有的做法条件不够、拿不到（engine/eligibility）。"""
    check = getattr(rt, "eligibility", None)
    return check(run.text, whole) if check is not None else None


SUMS = "数算错了：{}。用到它的地方一起改，别的数也用 calc 再算一遍；用户给了预算、上限的，照算对的数重看超没超，超了就换便宜的"


def add_sum_note(answer: str) -> str:
    """退回过还是算错的：把对的数写在最后，不让错的合计就这么交出去。"""
    sums = arithmetic.certain(answer)
    return f"{answer.rstrip()}\n\n更正：{'；'.join(sums)}。" if sums else answer


TALKED = 3  # 交差核对时，最近几轮对话里说过的也算有依据


def review_problems(rt, c, answer: str) -> list[tuple[str, str]]:
    """交差前核对一次：写明白的算式、合计由程序重算；漏了哪样、前后矛盾、没查就写死的问一次模型（engine/final_check）。"""
    run, st = c.run, c.task
    whole = f"{answer}\n\n{cards_text(run.cards)}".strip()
    out = []
    if sums := arithmetic.wrong(whole):
        out.append((SUMS.format("；".join(sums)), "有的数没算准，用之前再算一遍"))
    if same := item_links.shared("；".join([run.text, *st.steers]), whole):
        out.append((f"{'；'.join(same)}。至少有一条的链接不是它的：从查到的里换成它自己的，没有就写「没查到链接」，"
                    "或者换一样有链接的", "有两条用了同一个链接，点开前看一眼对不对"))
    if short := not_eligible(rt, run, whole):
        st.first("ineligible")
        out.append(short)
    if (check := getattr(rt, "final_review", None)) is not None:
        opened = any(planner.DATA_OPEN in x or x.startswith(LOOKED_IN_APP) for x in st.done)
        idle = nothing_looked_up(run, st.done) and not opened  # 上一件事留在画面上的网页不算这次查过
        looked = bool(run.sources.items or opened or ((c.seen or st.viewed) and not idle))
        # 接着上一句改的：他刚说过的不用再查
        talked = [x for pair in list(getattr(rt, "_history", ()))[-TALKED:] for x in pair if x]
        on_screen = "\n".join(dict.fromkeys([*(t for _, t in c.seen), *st.viewed, *talked])) if idle else ""
        read = tuple(f"{s.title}\n{s.text}" for s in run.sources.items)
        if found := check("；".join([run.text, *st.steers]), whole, looked, idle, on_screen, read):
            out.append((found.told(), ""))
    return out


def before_finish(rt, c, marked: str, answer: str) -> str | None:
    """交差前核对（output guardrail）：哪里不对就返回一句交回模型，没问题返回 None。
    除了「还没操作过」，每样只退回一次（TaskState.first），模型坚持就放行。顺序和以前一样。"""
    run, st, seen = c.run, c.task, c.seen
    done, viewed = st.done, st.viewed
    called_off = getattr(run, "turned_down", False)  # 问过用户、他说不做：没做成不用退回
    if st.building and st.ready and not st.rec.steps and not st.acted \
            and not called_off and not _worked_on_screen(run):  # 程序可能还留着上次的内容（计算器留着上次的结果）
        st.acted = True
        return ("这次还没有操作过，画面上的内容可能是上次留下的，不算这次的结果。"
                "用户要算、要查的要真的操作；只是让你打开程序就再 finish 一次")
    turned = getattr(getattr(run, "pages", None), "most", 0)  # 一屏一页地翻过几个
    missed = unreported_kinds(run.text, answer, [s.think or "" for s in run.steps]) if turned else []
    if missed and st.first("page_kinds"):
        return ("翻过的里面有直播间、广告，回答里没提全：分开说各有几个（总数照程序数的），别的不用改。你当时说的是：\n"
                + "\n".join(f"- {t}" for t in missed))
    if list_table.claims_all(answer, done) and st.first("list_part"):
        return ("回答说是全部，可抓列表时程序说了后面还有页没抓。用户要全部就 web_list 同一个网址、pages 写 -1、"
                "save 写 true 重抓；不重抓就照实说只抓了几页、后面还有")
    if claims_whole(answer, done) and st.first("whole"):
        return ("回答里说全部看完了，可读的时候程序说了没读全（有的地方没接上、没点开）。"
                "能补就再读一次；补不了就照实说读到了几条、哪里可能漏了")
    if (gap := over_claims(answer, done, place_note(st.driver))) and not read_long_enough(done) \
            and rest_matters(rt, run, st, answer) and st.first("over_all"):
        return (f"内容没读全（{gap}），回答里却下了要看完全部才能下的结论。"
                "页面上能排序、能筛选的，先按要比的那样排好，看最前面几条就够；"
                "不能排的把剩下的读完再答（长列表用 read_all：它从现在这屏往下读，上面还有没看的，先滚到最上面，或者写 from）；"
                "补不了就写明只读到哪里、结论只算读到的部分")
    if (gap := long_shot_short(done)) and not _ADMITS_SHORT.search(answer) and st.first("long_shot"):
        return (f"长图没截全（{gap}），回答里却没说。能补就滚到缺的那段、换个 end 重截一张换上；"
                "补不了就在回答里写明这张长图截到了哪里、缺什么，不要说截好了")
    if (short := no_more_unproved(answer, done)) and st.first("no_more"):
        return (f"回答里说只有这些、没有别的了，可最近一次读的结果写着「{short}」。先往没看到边界的那头再读；"
                "还读不到就照实说读到了哪几条、哪一段没看到，不要说没有")
    words = (run.text, *(x.get("you", "") for x in getattr(run, "talk", ())))
    asked_proof = getattr(run, "hunch", "") or planner.look_first(run.text, done) or unread_sources(answer, words)
    unlooked = nothing_looked_up(run, done) if planner.look_first(run.text, done) else nothing_read(run, seen, viewed, done)
    if asked_proof and unlooked and st.first("looked_up"):
        return ("这件事说好了要去查、要有凭据的，可你什么都没查。先用 web_search 查（要紧的再 web_fetch 读原文），"
                "照查到的写、标上出处；这次没读到的研究、机构、年份、法条一个都不要写，查不到就照实说没查到")
    if getattr(run, "urgent", "") and (first := urgent.missing(answer)) and st.first("urgent"):
        return first
    if back := st.ignored_pick(st.worked(run)):  # 用户选了推荐的做法，一步没做就交差
        return back
    if note := not_seen_posted(run, st, answer, [t for _, t in seen]):
        return note
    evidence = [*done, *(t for _, t in seen), *viewed, *(str(t.get("q") or "") for t in getattr(run, "talk", []))]
    if unfounded_login(answer, evidence) and st.first("login_claim"):
        return ("回答里说要登录才能看，可这件事里画面上没写、网站接口也没说要登录。"
                "照实说读到了多少；为什么只有这些不知道就别猜原因")
    asked = any("登录" in str(t.get("q") or "") for t in getattr(run, "talk", []))
    # 读的时候发现要登录才能看全（工具报的，或画面上写着、回答里说了），还没问用户就交差：退回一次
    walled = LOGIN_CLAIM.search(answer) and not unfounded_login(answer, evidence)  # 有依据的才算
    if (any(LOGIN_MARK in x for x in done) or walled or login_gate.gave_up(answer, done)) and not asked \
            and not getattr(run, "unattended", False) and (st.first("login") or st.first("login_again")):
        return ("要登录才能看全，还没问用户。先 ask_user 问要不要登录（扫码登录 / 短信验证码 / 账号密码 / 不用了），"
                "登录好以后 read_all 写 more: true 接着读；用户说不用了再照实交差，不要只在回答里说「你说一声我就去登」")
    failed_replay = any(x.startswith("回放工作流") and "失败" in x for x in done)
    tried = not called_off and (failed_replay or any(x.failed for x in run.steps))
    # 按下去了不等于做成：画面没变的几下不算（和修为的难度一个算法）
    if run.task and tried and not growth.difficulty(growth.Work(asks=run.asks)) and st.first("nothing_done"):
        return ("提醒：这件事里动手的每一步都没成功，你还什么都没做成。画面上看到的结果可能是上一次留下的，"
                "不能当成这次的：自己动手做一遍，看到这次做出来的结果再交差；做不了、或者用户说不用做了 / 他自己来，"
                "就用 fail 照实说")
    if (getattr(run, "feed", None) or any(planner.DATA_OPEN in x for x in done)) and repeated_answer(
            answer, [said for _you, said in rt._history]) and not grounded(answer, evidence) \
            and st.first("repeated"):  # 这次读了新内容，回答却和以前的一样
        return ("这个回答和以前某次的回答几乎一字不差，可这次读到的内容是新的。"
                "照这次读到的内容重新写（名字、说了什么都从这次读到的里面来），不要沿用以前的回答")
    left = left_on_screen(answer, [t for _, t in seen])
    if left and st.first("unfinished"):  # 要交差了，画面上还写着没做完：退回一次
        claimed = "你说做完了，可" if _DONE_CLAIM.search(answer) else ""
        return (f"{claimed}画面上还写着「{left}」，说明还没做完。"
                "用户要你做完就接着做，做不完就用 fail 照实说做到哪了；用户只是让你看一看，就照实回答再 finish")
    attached = c.args.get("attach") == "found" and run.found  # 找到的原文由程序接在回答后面
    if not run.cards and not attached and gives_nothing(answer) and st.first("pointed"):  # 说「都在下面」，可什么都没给
        return ("回答里说东西在上面 / 下面，可这件事里还没给用户看任何东西（用户只看得到你的回答和卡片，"
                "看不到工具交给你的内容）。一条条的、分组的、东西多的用 show 给他看"
                "（抓到的清单用 list + links），只有几句话就直接写进回答")
    # 内容要重做的几样一次说全；程序自己查得准的（超预算、重样、缺出处）没改好再退一次，模型挑的只退一次。
    # 数字、出处对不上的在交的时候定点修补（engine/touch_up）
    sent = getattr(run, "sent_back", "")
    stands_by = bool(sent) and str(c.args.get("result", "")) == sent  # 核对过、一字没改又交来
    redo = sure = [*content_problems(run, marked, done, st.first), *mixed_rows(run, c, answer), *beaten_claims(run, c, answer)]
    if st.first("review"):
        redo = [*sure, *review_problems(rt, c, answer)]
    elif "ineligible" in st.once and st.first("ineligible_again"):  # 条件不够的常常只改了表、没改结论：改完再核一次
        whole = f"{answer}\n\n{cards_text(run.cards)}".strip()
        if still := not_eligible(rt, run, whole):
            redo = sure = [*sure, still]
    if redo and (st.first("content") or (sure and not stands_by and st.first("content_again"))):
        st.unsettled = tuple(told for _, told in redo if told)
        return "；".join(ask for ask, _ in redo)
    # 每一稿都重算：为别的事退回、改出来的新稿一样会算错
    sums = arithmetic.wrong(f"{answer}\n\n{cards_text(run.cards)}".strip())
    if sums and not stands_by and (st.first("sums") or st.first("sums_again")):
        st.unsettled = ("有的数没算准，用之前再算一遍",)
        return SUMS.format("；".join(sums))
    if back := conflicts.sent_back(rt, run, st, answer):
        return back
    unseen = [] if run.sources.items else unread_numbers(rt, c, answer)
    if unseen and st.first("checked"):  # 交出之前核对一次：数字要是真读到的
        st.unsettled = (f"{'、'.join(unseen)} 没核对到",)
        return f"回答里的 {'、'.join(unseen)} 在这次读到的内容里没有。再看一眼；还确认不了就照实说确认不了"
    # 只看从操作的画面上认出来的字：文件、录音、聊天记录、网上查到的文章里的「你」不是对操作的人说的，
    # 程序写给你的提示也常说「你的」，都不算
    read_in = [x for x in done if planner.DATA_OPEN in x and x.startswith(_OFF_THE_SCREEN)]
    if (copied := borrowed_you(answer, [*(t for _, t in seen), *viewed, *read_in])) and st.first("pov"):
        return (f"回答里的「{copied}」像是照搬了画面上的话。画面上（网页、程序、游戏）写的「你 / Your」是对正在操作的人说的，"
                "也就是你自己：是你做的、你得的，就改成「我」再交；说的本来就是用户自己的东西，就照原样交")
    kept = bool(getattr(rt, "keep_display", False)) and bool(getattr(st.driver, "borrowed", lambda: [])())
    if kept and _HAND_OVER.search(answer) and st.first("handed_over"):  # 借来的窗口留在直播窗里：用户接不了手
        return HANDED_OVER
    counted = [int(m) for x in done for m in _COUNTED.findall(x)]
    stated = {int(m) for x in done for m in _API_TOTAL.findall(x)}  # 网站接口自己说的总数也是读到的
    said = [int(m) for m in _TOTAL.findall(answer) if int(m) not in stated]
    if (counted and said and any(abs(n - max(counted)) > max(3, max(counted) // 5) for n in said)
            and st.first("totaled")):  # 总数要照读到的数：差得多就再核对一次
        return (f"回答里说一共 {'、'.join(map(str, said))}，读全部时一共读到 {max(counted)} 段。"
                "总数要照真读到的数；数不准就别说总数，只说找到的那几条")
    if lost_body(answer, st.returned) and st.first("shrunk"):
        return "这次交的比退回的那份少了一大半，用户要的正文没了"
    return None
