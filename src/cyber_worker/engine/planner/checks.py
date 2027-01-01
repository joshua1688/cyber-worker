"""硬规矩：模型的每个决定先过这里，不合规的退回去说明怎么改（发送前核对、不重复、付款、选项……）。"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable
from dataclasses import replace

from cyber_worker.engine.chat import unescape_breaks
from cyber_worker.engine.links import complete_links
from cyber_worker.engine.planner import app_first
from cyber_worker.engine.planner.app_actions import PREFIX, deferred, groups, to_open
from cyber_worker.engine.planner.prompt import only_input
from cyber_worker.engine.planner.situation import (
    BadShape,
    Decision,
    NoReply,
    Rejected,
    Situation,
    strategy,
)
from cyber_worker.engine.planner.tools import (
    JOB_TOOLS,
    PARAMS,
    SKILL_TOOLS,
    TOOLS,
    merged,
)
from cyber_worker.engine.quote_marks import closed, unquoted

NOTE_MAX = 300  # 一次最多记多少字


REPLY_MAX = 40  # 干活时回用户的一句话：冒在头顶的气泡里，只放一句


GOAL_MAX = 28  # 任务目标（录像、直播左上角的卡片）一句话最多几个字
TITLE_MAX = 8  # 任务短标题（聊天软件状态消息「规划中：」后面）最多几个字


PARTS_MAX = 8  # 用户一句话里给了几件事：卡片上最多列几件


ZOOM_MAX = 8  # 连着放大看、一直没进展最多几次（有进展重新数：长任务一关关做下去不会用完）


ZOOMED = "放大看「"  # 做过的事里放大看的记录开头：数次数


SEARCH_MAX, FETCH_MAX = 5, 10  # 一件事里最多搜几次、读几个网页（业界上网工具的 max_uses）


SEARCHED, FETCHED = "搜索「", "看网页 "  # 做过的事里这两种记录的开头：数次数、核对网址用


LIST_ALL = 2000  # 页数多的转成后台任务（抓完存成表格），最多这么多页；pages 写 -1 = 抓到最后一页


LISTED = "抓列表 "  # 做过的事里抓列表的记录开头


SHOW_NAMES = {"blocks": "卡片", "grid": "拼图", "list": "列表", "table": "表格", "image": "大图"}


SHOWN = "已经给用户看了："  # show 做完记进「已做」的开头（后面接哪一种）：同一种不给第二遍


# 定时规则：工具参数名 → 调度器（engine/schedule.check）的名字
SCHEDULE_RULE = {"every_minutes": "every", "at": "at", "weekday": "weekday", "days": "days", "monthday": "monthday",
                 "once": "once", "between": "between"}


VAR = re.compile(r"\{([^{}]+)\}")


SECRET_NAME = re.compile(r"\{((?:账号|密码|验证码)\d+)\}")  # 代号 {密码1}：真值只在打字那一下换进去


WEB = re.compile(r"https?://", re.I)  # 网址


SEND_WORD = re.compile(r"发送|发布|发表|send", re.I)


CLAIMED = re.compile(r"(?:删除?|删掉|发送?|发出去|改|存|下载|挪进)(?:好|掉|完)?了")  # 回答里说「删了 / 改好了 / 发了」


# 用户的话里要做的就是这类事（「发疯」「发火」不算）
CHANGE_WORD = re.compile(r"删|撤回|发给|发送|发布|发到|发一|发条|发个|发了|改|保存|存到|存下|存成|存了|下载|挪")
SHORT_CLAIM = 200  # 说「删了」「发了」的多半是短短一句；更长的是写给用户的东西，里面的「删了」是正文


def claims_change(result: str, words: str) -> bool:
    """回答是在说自己删了 / 改了 / 发了什么，不是一篇东西的正文里碰巧有这几个字。"""
    return bool(CLAIMED.search(both_ends(result))) and (len(result) <= SHORT_CLAIM or bool(CHANGE_WORD.search(words)))


SAVE_WORD = re.compile(r"存(?:成|到|进|在|为|一份|下来|个|张)|保存|导出"
                       r"|(?:做|生成|写|整理|合)成?一?[张份个]?\s*(?:Word|Excel|文档|表格|PDF)"
                       r"|放(?:到|在|进)[^，。\n]*(?:文件夹|桌面|下载|/)", re.I)  # 用户要的是一个文件
SAVED = re.compile(r"(?:存|保存|导出|放)(?:到|在|进|成)了?[^。！\n]{0,60}了"
                   r"|(?:存|保存|导出|生成)好了|已经?(?:存|保存|导出|生成)")
# 这件事里只看过、读过、查过：这样开头的几种结果都存不出文件
READ_ONLY = re.compile(r"读了|看了|看网页|看文件|读不了|搜|「[^」]*」里(?:有|是空的|没有|符合)|算|提醒|找「|滚动|打开"
                       r"|read_file 失败|save_file 失败")
NOT_SAVED = ("回答里说存好了，可这件事里还没有存过文件："
             "先用 save_file 存（文字写 text，表格写 rows；图片、PDF 用 convert_files），成了再说")


def claims_saved(answer: str, s: Situation) -> bool:
    """用户要存成文件，回答说存好了，可做过的只有看和查。"""
    return bool(SAVED.search(both_ends(answer))) and bool(SAVE_WORD.search(" ".join([s.task, *s.steers]))) \
        and all(READ_ONLY.match(x) for x in s.done)


def both_ends(answer: str) -> str:
    """说自己做没做的，在回答的头一句和末一句；长回答中间是写给用户的正文，里面的「删了」「接下来再」不是在说自己。"""
    if len(answer) <= SHORT_CLAIM:
        return answer
    said = [x.strip() for x in re.split(r"[。！？!?\n]", answer) if x.strip()]
    return f"{said[0]}\n{said[-1]}"


RECORD_WORD = re.compile(r"记(?:成|下|住|到|进|录|一下|一笔|着|起来)")  # 用户要的是把什么记下来
RECORDED = re.compile(r"记(?:好|住|下|下来|进去|录好|到[^，。]{1,8})(?:了|啦)|(?:已|已经|全|都)记(?:好|住|下)")
RECORDING = re.compile(r"改了：|(?:^|\s)输入 |存好了：|改好另存了：")  # 真往哪里写了东西
NOT_RECORDED = "回答里说记好了，可这件事里一条都没有真的记：先用 app_do 的 memory.add 记下（几条用 more 一次记完），记成了再说"


def claims_recorded(answer: str, s: Situation) -> bool:
    """用户要记下来，回答说记好了，可软件里什么都没改过、也没往哪个网页、程序里写过字。"""
    return bool(RECORDED.search(answer)) and bool(RECORD_WORD.search(" ".join([s.task, *s.steers]))) \
        and not any(RECORDING.search(x) for x in s.done)


# 结尾说「下面讲……」，后面却没有了
_PROMISED = re.compile(r"(?:下面|往下)我?(?:就|再|来|会|给你|跟你|详细|具体|一起|逐个|挨个)*(?:细?说|讲|聊|教|展开|分析)"
                       r"[^，。；！？,;!?：:\n]{0,15}[。！？!?：:~～…\s]*$")
NOT_TOLD = "回答的结尾说下面要讲，可后面什么都没有：把要讲的写全，用户问的每一样都要答到"


def promised_only(answer: str) -> bool:
    """回答停在「下面说……」上：答应的内容没写出来。"""
    return bool(_PROMISED.search(answer.strip()))


APP_DO_MORE = 30  # app_do 一次最多连着做几项


WHICH = re.compile(r"哪(?:个|一个|些|条|几个|一条|部)")  # 问的是「哪一个」：还没定下是哪个


NEEDLESS = re.compile(r"请确认|确认一下|确认要|是.{0,30}吗")  # 把用户说过的话再问一遍


RISKY = re.compile(r"删|清空|卸载|付|买|下单|转账")  # 这些事问一句是应该的


PAY_WORD = re.compile(r"支付|付款|付钱|提交订单|确认订单并|转账|pay", re.I)


# 按下去钱就出去的按钮，整个按钮的字就是它；「支付方式」「支付宝」、聊天里的「转账」入口不算
PAY_BUTTON = re.compile(r"(?:提交|确认)订单|(?:立即|马上|确认|继续|去)(?:支付|付款|转账|下单)[¥￥\s\d.,元]*"
                        r"|(?:支付|付款)\s*[¥￥\d][\d.,\s元]*")


ENTER = {"enter", "return", "回车"}
PRESSING = ENTER | {"space", "空格"}  # 焦点停在按钮上时，按这几个键等于点它


UNSURE = "（画面没有变化）"  # 按下去了但看不出结果：可能没按上，也可能程序还没反应过来


MAX_UNSURE_SENDS = 2  # 发送动作画面都没变，最多试几次：再按可能发重复


# 退出、注销、强制退出、锁屏。多按别的修饰键通常还是这件事，所以只要包含这些就拦
BLOCKED_KEYS = (({"cmd"}, "q"), ({"cmd", "alt"}, "esc"), ({"cmd", "shift"}, "delete"), ({"alt"}, "f4"))
# 系统的切换程序键：助手在虚拟屏上干活，按了没用，还可能把用户自己屏幕上的程序切走
SWITCH_KEYS = (({"cmd"}, "tab"), ({"alt"}, "tab"), ({"cmd"}, "`"))


KEY_NAMES = {"command": "cmd", "⌘": "cmd", "control": "ctrl", "option": "alt", "⌥": "alt", "escape": "esc",
              "backspace": "delete", "退格": "delete"}


# 算式里同一个符号的不同写法：「12 乘 8」和「12×8」是一回事
OP_WORDS = re.compile(r"乘以|除以|加上|减去")


OPS = str.maketrans({"乘": "×", "*": "×", "x": "×", "除": "÷", "/": "÷", "加": "+", "减": "-"})


def _combo_in(combo: str, table) -> bool:
    parts = [p.strip().casefold() for p in combo.replace("＋", "+").split("+") if p.strip()]
    parts = [KEY_NAMES.get(p, p) for p in parts]
    if not parts:
        return False
    mods, key = set(parts[:-1]), parts[-1]
    return any(key == k and need <= mods for need, k in table)


def blocked_key(combo: str) -> bool:
    return _combo_in(combo, BLOCKED_KEYS)


def switch_key(combo: str) -> bool:
    return _combo_in(combo, SWITCH_KEYS)


def squeeze(text: str) -> str:
    text = re.sub(r"\s+", "", text).casefold()
    return OP_WORDS.sub(lambda m: m[0][0], text).translate(OPS)  # 「乘以」和「乘」是一回事


SUM = re.compile(r"[\d.+\-*/()（）×÷xX]+")


TIMES = re.compile(r"(?:重复|连续|反复)[^，。,.]{0,12}?(\d+|[两二三四五六七八九十])\s*[次遍]|(\d+|[两二三四五六七八九十])\s*遍")


CN_NUM = {"两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def sum_from_said(value: str, said: str) -> bool:
    """算式里的数都是用户说过（或者上一轮算出来）的。「再乘以 2」要用上一轮的结果，写不成原话。"""
    if not SUM.fullmatch(value):
        return False
    return all(n in re.findall(r"\d+(?:\.\d+)?", said) for n in re.findall(r"\d+(?:\.\d+)?", value))


def asked_times(s: Situation) -> int:
    """用户明说要做几遍（「重复 3 次」「按 3 遍」），没说就是 1。"""
    for text in (*reversed(s.steers), s.task):
        m = TIMES.search(text)
        if m:
            got = m[1] or m[2]
            return int(got) if got.isdigit() else CN_NUM[got]
    return 1


def times_done(s: Situation) -> int:
    """真动手做了几遍：回放算一遍，自己一步步输入也算一遍。"""
    return sum((x.startswith("回放工作流") and "：做完了" in x) or x.startswith("输入") for x in s.done)


def replayed_or_open(s: Situation) -> bool:
    """回放过，或者这次新建的工作流已经存好了：程序还开着，接着当前画面操作（不再记进工作流）。"""
    return any(x.startswith(("回放工作流", "保存工作流", "记下了步骤")) for x in s.done)


def context(s: Situation) -> str:
    return " ".join([s.task, *s.steers, *(t for _, t in s.screen)])


SUBMIT = re.compile(r"发送|发布|发表|提交|注册|报名|领取|保存|好友|下单|确定|确认|send|submit", re.I)


PRESS = re.compile(r"^(?:点击|双击|右键|长按)\s+(\S+?)（(.*?)）")


LINK = set("的之和与那条个")  # 「李四的面馆」里的连接字


SPOT_NAME = "图标"  # 读不到控件时检测模型找到、框里没字的东西的名字（mac_live._spots：「图标（右上方）」）
# 列画面时按「它是什么」起的名字，括号里写的是位置、状态、里面的字，不是「哪一个人」：选哪个看画面就知道，不用问用户
KIND_NAMES = frozenset({SPOT_NAME, "勾选圈", "图片", "输入框", "按钮", "复选框", "单选", "链接", "下拉框", "滑块", "开关"})


# 列画面时程序写在名字后面的状态，不是「哪一个」：同名的两个勾选框，一个勾了一个没勾，不用问用户
STATE_NOTES = re.compile(r"（(?:已选|没选|选中|收着的[^）]*|展开着|灰的[^）]*|第 \d+ 个，共 \d+ 个)）")
QUALIFIED = re.compile(r"^(.+?)\s*[（(]([^）)]+)[）)]")


CHANGE = re.compile(r"改成|换成|改为|换为|不要.{0,6}要")


# 「还差一点就拼好了，我继续。」「第3、4集的图我马上补上」：答完就不会再做了
# 「刷完 20 个后没再回头找」说的是没做，不是还要做
UNDERWAY = re.compile(r"^(?:正在|还在)|(?<!没)(?<!没有)(?<!没再)(?<!不再)(?:继续|接着)(?:前进|往|找|走|试|点|按|做)"
                       r"|接下来(?:要|再|去)"
                       r"|(?:我|再|会)继续\s*[。.!！]?\s*$|还差一点就"
                       r"|(?<!没)(?<!没有)(?<!没再)(?<!不再)(?:马上|稍后|待会儿?|等下|回头|随后)(?:就|再)?(?:补|给|发|放|找|做|拼|整理)|⏳")


# 最后一句说马上要动手：「现在按时间顺序剪成一条。」。「现在去订还来得及」「现在搜的话」是给用户的建议，不算
_ABOUT_TO = re.compile(r"^(?:好[，,])?(?:那)?我?(?:现在|这就|马上|立刻|接下来|下面)(?:我|就|给你|帮你)*"
                       r"(?!.*(?:了|过|完|的话|还来得及|可以|只能|停|没|不|吗|呢|已|正在))"
                       r"[^，,；;]{0,16}?(剪|搜|找|查|下载|整理|拼|合成|导出|写|做|翻|列|截|分析|画)")
_SENTENCE_END = re.compile(r"[。！？!?\n]+")


def about_to(answer: str, task: str) -> str:
    """回答的最后一句是还没做的打算，而且正是用户交代的那件事（动词在他的话里）：还没做完就交差了。返回那一句，不是就空。"""
    said = [x.strip() for x in _SENTENCE_END.split(answer) if x.strip()]
    m = _ABOUT_TO.match(said[-1]) if said else None
    return said[-1] if m and m.group(1) in task else ""


UNSURE_Q = re.compile(r"无法确定|不确定|拿不准|哪个|哪一个|要不要|帮忙判断|您来|你来|怎么走|往哪")


PLACEHOLDER = re.compile(r"(?i)placeholder|todo|tbd|xxx|\.{2,}|…+|<[^<>]*>")


FOLDED = re.compile(r"展开|点击查看|查看更多|更多回复|条回复|加载更多|下拉加载|上滑加载")


ENDLESS = re.compile(r"看不完|没有尽头|没完没了|一直有新|加载不完|不断|至少")


SCROLL_ENOUGH = 40  # 滚了这么多次还没到头，多半是看不完的内容


# 提议上网查（「要我上网搜一下吗」）；「用词典查一下」是别的程序，不算
OFFER_LOOKUP = re.compile(r"(?:要不要|需不需要|需要|要)我[^。！!？?]{0,12}(?:搜|上网|网上)[^。！!？?]*[吗么][？?]?\s*$")


DOING = re.compile(r"\d\s*[+\-*/×÷=]|[？?。！!，,]|等于多少|帮我|一下")


REPEAT_MAX = 10000  # 循环展开后最多这么多步：防模型写错范围（比如 1 到 1 亿）把程序卡住


CN_DIGITS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


SHOWN_TEXT = ("result", "reason", "answer", "question")  # 直接显示给用户的字


def fraction(value) -> float | None:
    """0–1 之间的数（滚到哪个位置）；不是就 None。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0.0 <= number <= 1.0 else None


ASKED = re.compile(r"^问了用户「(.+)」，用户回答：(.+)$", re.S)


ASKED_SAME = 0.6  # 短的那句有这么多字和答过的问题对得上，算同一个问题换了说法


ASKED_MIN = 10  # 太短的问句（「你要选哪个？」）不比：字少，碰巧对上的多


# 想法是给用户看的：模型偶尔还是写了工具名（「用extract按意思从整页里挑」）。它后面本来就用大白话说了在干什么，
# 换成别的词会说重（「用按意思挑按意思…」），所以连同前面的「用 / 调用 / 通过」一起删掉
@functools.cache
def tool_name() -> re.Pattern:
    names = "|".join(sorted({*PARAMS, *merged.MERGED}, key=len, reverse=True))
    lead = r"(?:(?:用|调用|使用|通过|靠|再用|先用)\s*)?"
    return re.compile(rf"{lead}`?(?<![A-Za-z_])({names})(?![A-Za-z_])`?(?:\s*(?:工具|来))?\s*")


@functools.cache
def param_name() -> re.Pattern:
    """参数名（target、to_look…）：连同前面的「做 / 当 / 填进」一起删（「用它的编号做 target」）。"""
    names = sorted({k for props, _ in PARAMS.values() for k in props} - set(PARAMS), key=len, reverse=True)
    lead = r"(?:(?:做|当作|当|作为|填进|填|写进|写成|传给|传|设成|放进)\s*)?"
    return re.compile(rf"{lead}`?(?<![A-Za-z_])({'|'.join(names)})(?![A-Za-z_])`?(?:\s*(?:参数|字段|里|的值))?\s*")


CJK = "\u3400-\u9fff\uff00-\uffef（）：，。、"


# 想法是助手自己的话：「让模型挑」「交给程序读」说的都是它自己
SELF = re.compile(r"(?:让|交给|叫|请)(?:看图的?|认字的?)?(?:模型|大模型|小模型|AI|程序|系统|助手)(?:来|去)?")


# 「系统提醒我在打转」「程序提示我…」：背后谁提醒的不是它想的事，说成它自己发现的
TOLD = re.compile(r"(?:系统|程序|工具|后台|规则)(?:刚才?|又|已经)?(?:提醒|提示|告诉|说|警告|指出)(?:了)?"
                   r"(?:我(?!在|又|还|一直|正|老|总|已经)|说)?")  # 「提醒我在打转」的「我」是后半句的：留着


def plain_think(text: str) -> str:
    """想法里的工具名删掉：带下划线的一律删；单个英文词只在挨着中文或反引号时删（「open source」不动）。
    「让模型 / 交给程序…」换成「我」；「系统提醒我…」换成「我发现…」（背后谁提醒的不说）。"""
    text = TOLD.sub("我发现", SELF.sub("我", text))

    def drop(m: re.Match) -> str:
        name, whole = m.group(1), m.group(0)
        before = text[m.start() - 1] if m.start() else ""
        after = text[m.end()] if m.end() < len(text) else ""
        near = "`" in whole or whole != name + whole[len(name):] or any(
            c and re.match(f"[{CJK}]", c) for c in (before, after, whole[:1]))
        return "" if "_" in name or near else whole
    text = tool_name().sub(drop, text)
    text = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", param_name().sub(drop, text))
    return re.sub(r"\s{2,}", " ", text).strip()


def decided(raw: dict, s: Situation, tool: str, args: dict, note: str) -> Decision:
    goal, parts, part_done = objective(raw, s)
    return Decision(plain_think(str(raw.get("think", ""))), tool, args, note, reply(raw, s), goal,
                    task_title(raw), parts, part_done, strategy(raw),
                    tuple(x for x in raw.get("facts") or () if isinstance(x, dict)) if isinstance(raw.get("facts"), list) else ())


def task_title(raw: dict) -> str:
    """短标题：一行、去引号和网址；超长的不截半句（截出来常是半句话），就当没给。"""
    text = " ".join(str(raw.get("task_title") or "").split())
    text = unquoted(re.sub(r"https?://\S+", "", text))
    return text if len(text) <= TITLE_MAX else ""


PART_FROM = 0.7  # 小清单的一件，这么多的字要出自用户的原话：模型自己想的步骤（「打开贪吃蛇」「后台玩3局」）不算


def from_words(part: str, said: str) -> bool:
    """这一件是不是用户说的事（不是模型自己拆的步骤）：它的字大半在用户的话里。"""
    chars = [c for c in part if c.isalnum()]
    return bool(chars) and sum(c in said for c in chars) / len(chars) >= PART_FROM


def objective(raw: dict, s: Situation) -> tuple[str, tuple[str, ...], tuple[int, ...]]:
    """卡片上的目标（objective tracker）：goal 一句（截短、去引号，和现在的一样就当没给），
    parts 只在还没有目标时收（≤ PARTS_MAX 件，少于两件不算清单），part_done 是哪几件做完了（写一个数也认）。"""
    def short(x, room: int) -> str:
        text = unquoted(" ".join(str(x or "").split()))
        return text if len(text) <= room else closed(text[:room - 1] + "…")

    goal = short(raw.get("goal"), GOAL_MAX)
    if goal == s.goal:
        goal = ""
    parts: tuple[str, ...] = ()
    if not s.goal and isinstance(raw.get("parts"), list):
        said = " ".join([s.task, *s.steers])
        parts = tuple(p for p in (short(x, GOAL_MAX) for x in raw["parts"][:PARTS_MAX]) if p and from_words(p, said))
        parts = parts if len(parts) >= 2 else ()
    done = raw.get("part_done")
    given = done if isinstance(done, list) else [done]
    return goal, parts, tuple(n for n in given if isinstance(n, int) and not isinstance(n, bool) and n >= 1)


def reply(raw: dict, s: Situation) -> str:
    """用户插了话才要回；只留一句，太长的截到第一句。"""
    text = " ".join(str(raw.get("reply") or "").split())
    if not s.new_words or not text:
        return ""
    first = re.split(r"(?<=[。！？!?])", text)[0]
    return first if len(first) <= REPLY_MAX else first[:REPLY_MAX - 1] + "…"


TAKE_TITLE, TAKE_DETAIL = "我来操作", "你先停下，我在自己的屏幕上弄好了点「交还给助手」，你接着做"


TAKE_WORDS = re.compile(r"我来|自己(?:来|操作|登录|填)|接管")  # 模型自己也写了一项「我自己来」：不重复


SECRET_DETAIL = "在这里填，密码我看不到真的，只拿到代号；做完就忘"


TELL_WORDS = re.compile(r"告诉你|给你(?:账号|密码|验证码)|(?:账号|密码|验证码).{0,4}(?:发|给)你")  # 模型自己写的同一项




# 各组工具的规矩登记在这两张表里（engine/planner/tools/<组>.py）：check 只管按顺序过、按名字分派。
# 第一关 FORM：参数写法（缺什么、写错了、改成统一写法），在通用关卡之前；一个工具可以有几条，按登记顺序过。
# 第二关 RULES：这个工具自己的规矩（能不能现在做、会不会发重、要不要先问），在通用关卡之后；一个工具一条。
FormCheck = Callable[[str, dict, Situation], dict]
FORM: dict[str, list[FormCheck]] = {}
RULES: dict[str, FormCheck] = {}


def form(*tools: str) -> Callable[[FormCheck], FormCheck]:
    def add(f: FormCheck) -> FormCheck:
        for t in tools:
            FORM.setdefault(t, []).append(f)
        return f
    return add


def rule(*tools: str) -> Callable[[FormCheck], FormCheck]:
    def add(f: FormCheck) -> FormCheck:
        for t in tools:
            if t in RULES:
                raise ValueError(f"{t} 的规矩登记了两次")
            RULES[t] = f
        return f
    return add


def with_listed(args: dict, s: Situation) -> Situation:
    """用到的编号是前面列过、翻过去了的：当成画面上有，后面每条规矩都看得到它的名字（付钱、发送照样拦）。"""
    if not s.listed:
        return s
    here = {r for r, _ in s.screen}
    back = tuple((t, s.listed[t]) for t in named_refs(args) if t in s.listed and t not in here)
    return replace(s, screen=(*s.screen, *back)) if back else s


def named_refs(args: dict) -> list[str]:
    """这一步（连着做的就是每一步）要动的是哪几个编号。"""
    steps = [x.get("args") for x in args.get("list") or [] if isinstance(x, dict)]
    return list(dict.fromkeys(t for a in (args, *steps) for t in _targets(a)))


def _targets(args) -> list[str]:
    return [str(args[k]) for k in ("target", "to") if args.get(k)] if isinstance(args, dict) else []


def check(raw: dict, s: Situation) -> Decision:
    """把模型的回答变成能执行的决定；不合规矩就抛 Rejected。"""
    tool = raw.get("tool")
    args = raw.get("args")
    args = args if isinstance(args, dict) else {}
    if "_bad" in args:
        raise BadShape(f"{tool} 的参数不是完整的 JSON：括号、引号要成对，参数放在 args 里")
    args = {k: unescape_breaks(v) if k in SHOWN_TEXT and isinstance(v, str) else v for k, v in args.items()}
    tool, args = merged.split(tool, args)
    raw = {**raw, "tool": tool, "args": args}
    if tool not in TOOLS:
        raise Rejected(f"没有这个工具：{tool}")
    s = with_listed(args, s)
    thinking = replace(s, thoughts=(*s.thoughts, str(raw.get("think") or "")))  # 参数漏写的，照这一步的想法补
    for f in FORM.get(tool, ()):
        args = f(tool, args, thinking)
    if tool == "use_skill":
        args = _use_skill(args, s)
    load = _gates(tool, args, s, raw)
    if tool in ("wait_agent", "job_kill"):
        return decided(raw, s, tool, args, "")
    if tool == "app_do" and (need := to_open(args, s)):  # 参数用法还没给过它：先加载，这一次不执行
        return decided(raw, s, "use_skill", {"name": PREFIX + need[0], "open": need}, "")
    if (f := RULES.get(tool)) is not None:
        args = f(tool, args, s)
    out = decided(raw, s, tool, args, str(raw.get("note") or "").strip()[:NOTE_MAX])
    return replace(out, load=load) if load else out


def _use_skill(args: dict, s: Situation) -> dict:
    name = str(args.get("name") or "").strip()
    if name.startswith(PREFIX):  # 软件操作的一类
        key = name.removeprefix(PREFIX)
        if key not in groups(s):
            raise Rejected(f"软件操作清单里没有「{key}」这一类：能加载的是 {'、'.join(groups(s))}")
        if key in s.opened or not deferred(s):
            raise Rejected(f"「{key}」这一类的用法已经给你了：直接用 app_do 做")
        return {"name": name, "open": [key]}
    known = {key for key, *_ in s.catalog}
    if name not in known:
        raise Rejected(f"技能目录里没有「{name}」：name 写目录里的英文名")
    if name in s.loaded:
        raise Rejected(f"「{name}」已经在手上了：直接用它的工具做")
    return {"name": name}


BARE_LINK_TOOLS = ("ask_user", "use_skill", "app_query", "fail")  # 只发来链接时，问之前还能用的（查查已有的、加载本事）


def bare_link(s: Situation) -> bool:
    """整句只有一个网址，没别的话，没插话，也没有用户的习惯。"""
    return (not s.habit and not s.steers and not s.new_words and only_input(s.task)
            and "://" in complete_links(s.task))


def _gates(tool: str, args: dict, s: Situation, raw: dict) -> str:
    """所有工具都要过的关卡：本事没加载、后台任务在跑、用户刚插了话。
    返回要替模型加载的本事：它用了某项本事的工具却没先加载，而这个工具只属于这一项（程序能办的手续不退回去让它补）。"""
    load = ""
    if tool in SKILL_TOOLS and tool not in s.allowed_tools:
        owners = [key for key, _, _, tools in s.catalog if tool in tools]
        if len(owners) == 1:
            load = owners[0]
        elif owners:
            raise Rejected(f"{tool} 是「{owners[0]}」这项本事的工具：先用 use_skill 加载它（name 写 {owners[0]}）")
        else:
            raise Rejected(f"{tool} 这类软件用不上，换别的办法")
    choosing = s.jobs and tool == "app_do" and str(args.get("action") or "") == "video.pick"  # 下载在等用户挑视频
    if s.jobs and tool not in JOB_TOOLS and not choosing:
        raise Rejected("后台任务还在跑：现在只能 wait_agent 等它（插话在 reply 里回一句），用户要停或要换别的事就先 job_kill；"
                       + ("还没跑完不能 finish" if tool == "finish" else "要做别的先停掉它"))
    if tool in ("wait_agent", "job_kill") and not s.jobs:
        raise Rejected("没有在跑的后台任务")
    if tool == "job_kill" and not (s.new_words or s.steers):
        # 后台任务只能由用户叫停：模型自己觉得「重复了」「该重来」也不停，停了就白跑
        raise Rejected("用户没叫停，后台任务接着跑：用 wait_agent 等它做完")
    if raw.get("deviates") is True and tool not in ("ask_user", "fail") and not any(x.startswith("问了用户") for x in s.done):
        # 用户点名的程序、工具、做法做不成：换别的之前先问，不能自己换了再交差
        raise Rejected("你要换的做法不是用户指定的那种：先用 ask_user 说清楚原来的做不成、为什么，给选项"
                       "（换成哪种做法 / 我再试试原来的 / 不用了），用户同意了再换；真做不了就用 fail 照实说")
    if bare_link(s) and tool not in BARE_LINK_TOOLS and not any(x.startswith("问了用户") for x in s.done):
        # 只发来一个链接、没说做什么、也没记下用户的习惯：先问，不能凭之前聊过什么自己定（模型会编出「老规矩」）
        raise Rejected("用户只发来一个链接、没说要做什么，也没有记下的习惯：先用 ask_user 问要怎么处理"
                       "（给你有工具能做的几种，例如视频分析 / 只下载 / 打开网页看看），不要照之前聊过的自己定")
    answered = {x.rsplit("用户回答：", 1)[-1].strip() for x in s.done if "用户回答：" in x}
    app_first.check(tool, args, s)
    fresh_words = [w for w in s.new_words if w.strip() not in answered]  # 刚回答过问题的那句又到了一遍：不是插话
    if fresh_words and not s.reply_optional \
            and tool not in ("finish", "fail", "ask_user", "job_kill") and not str(raw.get("reply") or "").strip():
        raise NoReply("用户刚插了话：在 reply 里回他一句（问进度就照现在的进度答），再接着做")
    return load


# 登记各组工具的规矩（放在最后：它们要用上面定义的东西）
from cyber_worker.engine.planner.tools import (  # noqa: E402, F401
    agents,
    app,
    control,
    install,
    look,
    mcp,
    media,
    network,
    read,
    screen,
    show,
    web,
    workflows,
)
