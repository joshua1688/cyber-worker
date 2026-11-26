"""硬规矩：模型的每个决定先过这里，不合规的退回去说明怎么改（发送前核对、不重复、付款、选项……）。"""

from __future__ import annotations

import functools
import re
import urllib.parse
from dataclasses import replace

from cyber_worker.engine import choice
from cyber_worker.engine import schedule as schedule_rule
from cyber_worker.engine.chat import safe_suggest, unescape_breaks
from cyber_worker.engine.links import complete_links, find_links
from cyber_worker.engine.planner.prompt import (
    only_input,
)
from cyber_worker.engine.planner.situation import (
    Decision,
    Rejected,
    Situation,
    strategy,
)
from cyber_worker.engine.planner.tools import (
    _PARAMS,
    APP_QUERIES,
    BATCH_TOOLS,
    JOB_TOOLS,
    LIST_MAX,
    QUERIES_MAX,
    SECRET_KINDS,
    SHOW_KINDS,
    SKILL_TOOLS,
    STEP_TOOLS,
    TOOLS,
)

NOTE_MAX = 300  # 一次最多记多少字


REPLY_MAX = 40  # 干活时回用户的一句话：冒在头顶的气泡里，只放一句


GOAL_MAX = 28  # 任务目标（录像、直播左上角的卡片）一句话最多几个字


PARTS_MAX = 4  # 用户一句话里给了几件事：卡片上最多列几件


ZOOM_MAX = 8  # 一件事里最多放大看几次


ZOOMED = "放大看「"  # 做过的事里放大看的记录开头：数次数


SEARCH_MAX, FETCH_MAX = 5, 10  # 一件事里最多搜几次、读几个网页（业界上网工具的 max_uses）


SEARCHED, FETCHED = "搜索「", "看网页 "  # 做过的事里这两种记录的开头：数次数、核对网址用


LIST_ALL = 2000  # 页数多的转成后台任务（抓完存成表格），最多这么多页；pages 写 -1 = 抓到最后一页


LISTED = "抓列表 "  # 做过的事里抓列表的记录开头


SHOW_NAMES = {"grid": "拼图", "list": "列表", "table": "表格", "image": "大图"}


SHOWN = "已经给用户看了："  # show 做完记进「已做」的开头（后面接哪一种）：同一种不给第二遍


# 定时规则：工具参数名 → 调度器（engine/schedule.check）的名字
SCHEDULE_RULE = {"every_minutes": "every", "at": "at", "weekday": "weekday", "days": "days", "monthday": "monthday",
                 "once": "once", "between": "between"}


_VAR = re.compile(r"\{([^{}]+)\}")


SECRET_NAME = re.compile(r"\{((?:账号|密码|验证码)\d+)\}")  # 代号 {密码1}：真值只在打字那一下换进去


_WEB = re.compile(r"https?://", re.I)  # 网址


_SEND_WORD = re.compile(r"发送|发布|发表|send", re.I)


_CLAIMED = re.compile(r"(?:删除?|删掉|发送?|发出去|改|存|下载|挪进)(?:好|掉|完)?了")  # 回答里说「删了 / 改好了 / 发了」


APP_DO_MORE = 30  # app_do 一次最多连着做几项


_WHICH = re.compile(r"哪(?:个|一个|些|条|几个|一条|部)")  # 问的是「哪一个」：还没定下是哪个


_NEEDLESS = re.compile(r"请确认|确认一下|确认要|是.{0,30}吗")  # 把用户说过的话再问一遍


_RISKY = re.compile(r"删|清空|卸载|付|买|下单|转账")  # 这些事问一句是应该的


_PAY_WORD = re.compile(r"支付|付款|付钱|提交订单|确认订单并|转账|pay", re.I)


_ENTER = {"enter", "return", "回车"}


UNSURE = "（画面没有变化）"  # 按下去了但看不出结果：可能没按上，也可能程序还没反应过来


MAX_UNSURE_SENDS = 2  # 发送动作画面都没变，最多试几次：再按可能发重复


# 退出、注销、强制退出、锁屏。多按别的修饰键通常还是这件事，所以只要包含这些就拦
_BLOCKED_KEYS = (({"cmd"}, "q"), ({"cmd", "alt"}, "esc"), ({"cmd", "shift"}, "delete"), ({"alt"}, "f4"))


_KEY_NAMES = {"command": "cmd", "⌘": "cmd", "control": "ctrl", "option": "alt", "⌥": "alt", "escape": "esc",
              "backspace": "delete", "退格": "delete"}


# 算式里同一个符号的不同写法：「12 乘 8」和「12×8」是一回事
_OP_WORDS = re.compile(r"乘以|除以|加上|减去")


_OPS = str.maketrans({"乘": "×", "*": "×", "x": "×", "除": "÷", "/": "÷", "加": "+", "减": "-"})


def blocked_key(combo: str) -> bool:
    parts = [p.strip().casefold() for p in combo.replace("＋", "+").split("+") if p.strip()]
    parts = [_KEY_NAMES.get(p, p) for p in parts]
    if not parts:
        return False
    mods, key = set(parts[:-1]), parts[-1]
    return any(key == k and need <= mods for need, k in _BLOCKED_KEYS)


def _unsure_send(text: str) -> bool:
    action = text.removesuffix(UNSURE).casefold()
    return text.endswith(UNSURE) and (bool(_SUBMIT.search(action)) or action.startswith(tuple(f"按 {k}" for k in _ENTER)))


def _squeeze(text: str) -> str:
    text = re.sub(r"\s+", "", text).casefold()
    return _OP_WORDS.sub(lambda m: m[0][0], text).translate(_OPS)  # 「乘以」和「乘」是一回事


_SUM = re.compile(r"[\d.+\-*/()（）×÷xX]+")


_TIMES = re.compile(r"(?:重复|连续|反复)[^，。,.]{0,12}?(\d+|[两二三四五六七八九十])\s*[次遍]|(\d+|[两二三四五六七八九十])\s*遍")


_CN_NUM = {"两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _sum_from_said(value: str, said: str) -> bool:
    """算式里的数都是用户说过（或者上一轮算出来）的。「再乘以 2」要用上一轮的结果，写不成原话。"""
    if not _SUM.fullmatch(value):
        return False
    return all(n in re.findall(r"\d+(?:\.\d+)?", said) for n in re.findall(r"\d+(?:\.\d+)?", value))


def asked_times(s: Situation) -> int:
    """用户明说要做几遍（「重复 3 次」「按 3 遍」），没说就是 1。"""
    for text in (*reversed(s.steers), s.task):
        m = _TIMES.search(text)
        if m:
            got = m[1] or m[2]
            return int(got) if got.isdigit() else _CN_NUM[got]
    return 1


def _times_done(s: Situation) -> int:
    """真动手做了几遍：回放算一遍，自己一步步输入也算一遍。"""
    return sum((x.startswith("回放流程") and "：做完了" in x) or x.startswith("输入") for x in s.done)


def replayed_or_open(s: Situation) -> bool:
    """回放过，或者这次新建的流程已经存好了：程序还开着，接着当前画面操作（不再记进流程）。"""
    return any(x.startswith(("回放流程", "保存流程", "记下了步骤")) for x in s.done)


def _context(s: Situation) -> str:
    return " ".join([s.task, *s.steers, *(t for _, t in s.screen)])


_SUBMIT = re.compile(r"发送|发布|发表|提交|注册|报名|领取|保存|好友|下单|确定|确认|send|submit", re.I)


_PRESS = re.compile(r"^(?:点击|双击|右键|长按)\s+(\S+?)（(.*?)）")


def _check_not_again(tool: str, args: dict, s: Situation) -> None:
    """提交一类的按钮做成过一次，同样的内容不再按：发两遍、加两遍好友收不回来。这条不靠模型自觉。"""
    enter = tool == "press_key" and str(args.get("key", "")).strip().casefold() in _ENTER
    if tool != "click" and not enter:
        return
    ref = str(args.get("target", ""))
    label = dict(s.screen).get(ref, ref) if not enter else "回车"
    if not enter and not _SUBMIT.search(label):
        return
    pressed, typed = [], ""
    for line in s.done:
        if line.startswith("输入 ") and "失败" not in line:
            typed = line[3:].removesuffix(UNSURE)
            continue
        m = _PRESS.match(line)
        if m and "失败" not in line and _SUBMIT.search(m[2]):
            pressed.append((m[1], m[2], typed))  # 看不出结果也算按过：成功了不提示的页面，再按就是第二遍
            typed = ""
    if enter:  # 提交过以后什么也没改就按回车，等于再提交一遍
        same = [p for p in pressed if not typed or p[2] == typed]
    else:
        # 没有新输入：按的就是同一个东西；输入了一样的字：发的是同样的内容。按钮重画过编号会变，有输入时按名字认
        same = [p for p in pressed if p[0] == ref or (typed and p[1] == label and p[2] == typed)]
        same = [p for p in same if not typed or p[2] == typed]
    if len(same) >= asked_times(s):
        raise Rejected(f"「{label}」这次已经按过了，内容也一样。画面没有提示不代表没成功，再按就是第二遍，"
                       "收不回来。用 finish 照实说按过了、页面没有显示结果；真的没成功（画面上有报错）才用 fail")


_LINK = set("的之和与那条个")  # 「李四的面馆」里的连接字


def _shown(value: str, shown: str) -> bool:
    """画面上看得到这个内容：原样有，或者能拆成画面上都有的几段（「张三爬山」= 张三 + 爬山）。每段至少两个字，不拆成单字乱凑。"""
    if value in shown:
        return True
    ok = [True] + [False] * len(value)
    for i in range(len(value)):
        if not ok[i]:
            continue
        if value[i] in _LINK:
            ok[i + 1] = True
        for j in range(i + 2, len(value) + 1):
            if value[i:j] in shown:
                ok[j] = True
    return ok[-1] and len(value) >= 2


SPOT_NAME = "图标"  # 读不到控件时检测模型找到、框里没字的东西的名字（mac_live._spots：「图标（右上方）」）


_QUALIFIED = re.compile(r"^(.+?)\s*[（(]([^）)]+)[）)]")


def _check_which_one(tool: str, args: dict, s: Situation) -> None:
    """画面上有好几个同名的（张伟（同事）、张伟（大学同学）），用户这次没说是哪一个，就不能替他选，也不能按记忆选。"""
    if tool != "click":
        return
    label = dict(s.screen).get(str(args.get("target", "")), "")
    m = _QUALIFIED.match(label.strip())
    if not m:
        return
    name, which = m[1].strip(), m[2].strip()
    if name == SPOT_NAME:  # 截图上找到的没字的东西，括号里是方位不是身份：分辨它靠放大看，不靠问
        return
    others = [t for _, t in s.screen if t.strip() != label.strip()
              and (o := _QUALIFIED.match(t.strip())) and o[1].strip() == name and o[2].strip() != which]
    answers = [m2.group(2) for line in s.done if (m2 := ASKED.match(line))]  # 问过以后用户答的也算他说的
    said = _squeeze(" ".join([s.task, *s.steers, *answers]))
    if others and _squeeze(which) not in said:
        raise Rejected(f"画面上有好几个「{name}」，用户这次没说是「{which}」那个。用 ask_user 问是哪一个；以前记得的不算")


def _check_target_before_send(tool: str, args: dict, s: Situation) -> None:
    """按发送之前，发给谁、发什么都要在画面上看得到：开错聊天绝不能发，这条不靠模型自觉。"""
    texts = dict(s.screen)
    if tool == "click":
        target = str(args.get("target", ""))
        sending = _SEND_WORD.search(texts.get(target, target))
    elif tool == "press_key":
        sending = str(args.get("key", "")).casefold() in _ENTER and any(
            _SEND_WORD.fullmatch(t.strip()) for t in texts.values())
    else:
        return
    if not sending:
        return
    if sum(_unsure_send(x) for x in s.done) >= MAX_UNSURE_SENDS:
        raise Rejected("发送已经按过了，画面都没变，不知道发出去没有。不能再按，用 ask_user 让用户看一眼")
    shown = _squeeze(" ".join(texts.values()))
    missing = [v for v in s.variables.values() if v and not _shown(_squeeze(v), shown)]
    if missing:
        raise Rejected(f"画面上看不到「{'、'.join(missing)}」，不能发。可能开错了地方，用 fail 说明")


_ALL = re.compile(r"全部|所有|都看|看完|读完|从头到尾|一共|总共|最后一[条个页]|到底")


_CHANGE = re.compile(r"改成|换成|改为|换为|不要.{0,6}要")


# 「还差一点就拼好了，我继续。」「第3、4集的图我马上补上」：答完就不会再做了
_UNDERWAY = re.compile(r"^(?:正在|还在)|(?:继续|接着)(?:前进|往|找|走|试|点|按|做)|接下来(?:要|再|去)"
                       r"|(?:我|再|会)继续\s*[。.!！]?\s*$|还差一点就"
                       r"|(?:马上|稍后|待会儿?|等下|回头|随后)(?:就|再)?(?:补|给|发|放|找|做|拼|整理)|⏳")


_UNSURE_Q = re.compile(r"无法确定|不确定|拿不准|哪个|哪一个|要不要|帮忙判断|您来|你来|怎么走|往哪")


_PLACEHOLDER = re.compile(r"(?i)placeholder|todo|tbd|xxx|\.{2,}|…+|<[^<>]*>")


_READING = re.compile(r"看|读|翻|浏览|评论|回复|消息|聊天|记录|内容|帖|动态|文章|列表|结果")


_FOLDED = re.compile(r"展开|点击查看|查看更多|更多回复|条回复|加载更多|下拉加载|上滑加载")


_ENDLESS = re.compile(r"看不完|没有尽头|没完没了|一直有新|加载不完|不断|至少")


SCROLL_ENOUGH = 40  # 滚了这么多次还没到头，多半是看不完的内容


# 提议上网查（「要我上网搜一下吗」）；「用词典查一下」是别的程序，不算
_OFFER_LOOKUP = re.compile(r"(?:要不要|需不需要|需要|要)我[^。！!？?]{0,12}(?:搜|上网|网上)[^。！!？?]*[吗么][？?]?\s*$")


def _offers_lookup(result: str, s: Situation) -> bool:
    """回答结尾是「要我上网搜一下吗？」这类提议，而这件事还没上网查过（用户要的是答案，不是再被问一次）。"""
    last = result.strip().split("\n\n")[-1]
    return bool(_OFFER_LOOKUP.search(last)) and not any(x.startswith(SEARCHED) for x in s.done)


def _not_read_through(args: dict, s: Situation) -> str:
    """用户要的是全部、到底：没滚到头、画面上还有没展开的，就不能说看完了。看不完的（信息流）照实说就行。"""
    if not s.screen and not any(x.startswith("滚动") for x in s.done):
        return ""  # 这件事没在画面上翻过内容（答案来自查视频、查网页、查软件）：没有「滚到头」这回事
    if not _ALL.search(s.task) or not _READING.search(s.task) or _ENDLESS.search(str(args.get("result", ""))):
        return ""  # 只管「看全部、读完」这类：吃掉所有果子、删掉所有已取消的订单不是要读到头
    scrolls = [x for x in s.done if x.startswith("滚动")]
    folded = [t for _, t in s.screen if _FOLDED.search(t) and len(t) <= 20]
    if folded and any(w in s.task for w in ("全部", "所有", "展开", "看完", "读完")):
        return f"画面上还有「{folded[0]}」没点开，用户要看全部。点开看完再回答；看不完就照实说看到了哪里"
    if not any("到头了" in x for x in scrolls) and len(scrolls) < SCROLL_ENOUGH:
        return ("用户要的是全部或最后的内容，可还没确认到头：一直往下（聊天记录往上）滚，滚到写着「到头了」再回答。"
                "内容一直加载不完，就照实说看了多少、还没看完")
    return ""


_DOING = re.compile(r"\d\s*[+\-*/×÷=]|[？?。！!，,]|等于多少|帮我|一下")


def not_a_program(target: str, task: str) -> bool:
    """open 的 target 写成了要做的事（「计算器算一下2+2等于多少」）：程序名不带算式、问号、整句话。网址不算。"""
    if not target or _WEB.match(target):
        return False
    return len(target) > 30 or bool(_DOING.search(target)) or (len(target) >= 8 and target in task)


REPEAT_MAX = 10000  # 循环展开后最多这么多步：防模型写错范围（比如 1 到 1 亿）把程序卡住


def expand_repeat(steps, repeat) -> list:
    """steps 的循环写法：{"var": "n", "from": 1, "to": 100, "step": 1}，把 list 里每个字符串参数中的 {n} 换成当前值，
    按 n 依次展开。模型只写规律，不用一条条写几百步（本地模型写长串要好几分钟）。"""
    if not isinstance(repeat, dict) or not isinstance(steps, list):
        raise Rejected("repeat 要写成 {\"var\": \"n\", \"from\": 1, \"to\": 100}，list 是每一轮要做的几步")
    var = str(repeat.get("var") or "n").strip("{} ") or "n"
    try:
        start, end, step = int(repeat.get("from", 1)), int(repeat.get("to")), int(repeat.get("step") or 1)
    except (TypeError, ValueError):
        raise Rejected("repeat 的 from、to、step 要是整数") from None
    if step == 0 or (end - start) * step < 0:
        raise Rejected("repeat 的范围走不到头：from、to、step 对不上")
    values = range(start, end + (1 if step > 0 else -1), step)
    if len(values) * max(1, len(steps)) > REPEAT_MAX:
        raise Rejected(f"repeat 展开后超过 {REPEAT_MAX} 步，范围是不是写错了")
    mark = "{" + var + "}"

    def fill(v, n):
        if isinstance(v, str):
            return v.replace(mark, str(n))
        if isinstance(v, dict):
            return {k: fill(x, n) for k, x in v.items()}
        if isinstance(v, list):
            return [fill(x, n) for x in v]
        return v

    return [fill(one, n) for n in values for one in steps]


_CN_DIGITS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def rounds_wanted(task: str) -> int | None:
    """用户这句话里说的局数（「玩3局」「连玩三局」「来两盘」）；没说返回 None。"""
    m = re.search(r"(\d+|[一两二三四五六七八九十])\s*(?:局|盘|把)", task or "")
    if not m:
        return None
    n = int(m.group(1)) if m.group(1).isdigit() else _CN_DIGITS[m.group(1)]
    return n if 0 < n <= 50 else None


def _same_target(a: str, b: str) -> bool:
    """同一个打开对象：一样的名字，或者同一个网页（问号后面的参数不算）。"""
    a, b = a.strip(), b.strip()
    if a == b:
        return True
    if not (_WEB.match(a) and _WEB.match(b)):
        return False
    pa, pb = urllib.parse.urlparse(a), urllib.parse.urlparse(b)
    return (pa.netloc, pa.path.rstrip("/")) == (pb.netloc, pb.path.rstrip("/"))


def _check_open_failed_before(target: str, s: Situation) -> None:
    """打开过同一个东西、失败了：原样再开一遍还是一样，不让白等。"""
    for line in s.done:
        name, sep, why = line.partition(" 失败：")
        if sep and name.startswith("打开 ") and _same_target(name[3:], target):
            raise Rejected(f"「{target}」刚才打开失败了（{why}），再开一遍还是一样。换个明显不同的办法，"
                           "或者用 ask_user 问用户，或者用 fail 说清楚卡在哪")


_SHOWN_TEXT = ("result", "reason", "answer", "question", "suggest")  # 直接显示给用户的字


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


def _asked_before(question: str, done: tuple[str, ...]) -> str:
    """这件事里问过、用户也答了的同一个问题（换了说法也算）：返回当时的回答，没有就空。"""
    from difflib import SequenceMatcher
    q = question.strip()
    if not q:
        return ""
    for line in done:
        m = ASKED.match(line)
        old = m.group(1) if m else ""
        if not m or min(len(old), len(q)) < ASKED_MIN:
            continue
        same = sum(b.size for b in SequenceMatcher(None, old, q).get_matching_blocks()) / min(len(old), len(q))
        if same >= ASKED_SAME:
            return m.group(2).strip()
    return ""


def check(raw: dict, s: Situation) -> Decision:
    """把模型的回答变成能执行的决定；不合规矩就抛 Rejected。"""
    tool = raw.get("tool")
    args = raw.get("args")
    args = args if isinstance(args, dict) else {}
    args = {k: unescape_breaks(v) if k in _SHOWN_TEXT and isinstance(v, str) else v for k, v in args.items()}
    if tool not in TOOLS:
        raise Rejected(f"没有这个工具：{tool}")
    if tool == "video_download":  # 见过的网址写法不同、编码抄错一个字：换成见过的原样
        args = _check_link_copied(tool, args, s)
    if tool == "scroll" and args.get("to") is not None and fraction(args.get("to")) is None:
        raise Rejected("scroll 的 to 是 0 到 1 之间的数（0 开头、1 结尾）")
    if tool == "find" and not any(str(args.get(k) or "").strip() for k in ("text", "pattern", "role")):
        raise Rejected("find 要写 text（要找的字）、pattern（正则，一次找一批）或 role（某一类控件）")
    if tool == "extract" and not str(args.get("query") or "").strip():
        raise Rejected("extract 要写 query：要从这一页里挑出什么")
    if tool == "find" and args.get("pattern"):
        try:
            re.compile(str(args["pattern"]))
        except re.error as e:
            raise Rejected(f"pattern 不是有效的正则：{e}") from e
    if tool == "wait_for" and not str(args.get("text") or "").strip() and args.get("state") != "load":
        raise Rejected("wait_for 要写 text（等哪段字出现 / 消失）；等网页加载完写 state: \"load\"")
    if tool == "ask_user" and (again := _asked_before(str(args.get("question") or ""), s.done)):
        raise Rejected(f"这个问题这件事里已经问过，用户答了「{again}」：照这个答案去做，别换个说法再问。"
                       "答案对应画面上哪一项想不清，就 zoom 放大对照着看")
    if tool == "hold_key" and blocked_key(str(args.get("key", ""))):
        raise Rejected(f"「{args.get('key')}」会退出程序或注销，不能用")
    if (tool == "ask_user" and str(args.get("confirm") or "").strip() and s.actions and not s.screen
            and not any(x.startswith("查 ") for x in s.done)):  # 删软件里的东西：提示里的清单可能不全
        raise Rejected("删之前先用 app_query 把对得上的全找出来（提示里的清单不全，比如只列了分析过的视频），"
                       "看清楚有几个、叫什么，再确认")
    if tool == "ask_user" and str(args.get("confirm") or "").strip() and _WHICH.search(str(args.get("question") or "")):
        raise Rejected("还不知道删哪个就不是删除确认：ask_user 不带 confirm，每个候选一项写全名（删「…」），"
                       "能都删加「都删」，再加「算了」；用户点了写着名字的那项就是确认过了，不用再问")
    if tool == "ask_user" and str(args.get("confirm") or "").strip():  # 删东西前确认：固定两项，页面画成红色的删除卡片
        args = {**args, "options": [{"title": "删除", "detail": str(args["confirm"]).strip()[:choice.DETAIL_MAX], "danger": True},
                                    {"title": "算了", "detail": "留着"}], "about": "删除前确认"}
    elif tool == "ask_user" and (args.get("takeover") or _secret_kinds(args)):
        # 要用户来（登录、付款）：「我来操作」= 把窗口交给他；要账号密码 =「告诉你…，你来填」，填的内容只给代号
        kinds = _secret_kinds(args)
        fixed = ([{"title": TAKE_TITLE, "detail": TAKE_DETAIL, "takeover": True, "recommend": True}]
                 if args.get("takeover") else [])
        if kinds:
            fixed.append({"title": f"告诉你{'、'.join(kinds)}，你来填", "detail": SECRET_DETAIL, "secrets": list(kinds),
                          **({} if fixed else {"recommend": True})})
        rest = [o for o in choice.clean_options(args.get("options"))
                if not _TAKE_WORDS.search(o["title"]) and not _TELL_WORDS.search(o["title"])][:choice.MAX_OPTIONS - len(fixed)]
        args = {**{k: v for k, v in args.items() if k != "secrets"},
                "options": [*fixed, *(rest or [{"title": "不用了", "detail": "换个办法，或者先不做"}])],
                "about": str(args.get("about") or "").strip()[:40]}
    elif tool == "ask_user" and args.get("questions"):  # 一次问几道题：顶上一排小标签，一题一题选，最后提交
        try:
            questions = choice.clean_questions(args["questions"])
        except choice.QuestionError as e:
            raise Rejected(str(e)) from e
        about = str(args.get("about") or "").strip()[:40]
        if len(questions) == 1:  # 只有一道：就是平常的选择题
            args = {**{k: v for k, v in args.items() if k != "questions"}, "question": questions[0]["question"],
                    "options": questions[0]["options"], "about": about}
        else:
            args = {**{k: v for k, v in args.items() if k != "options"}, "questions": questions, "about": about,
                    "question": str(args.get("question") or "").strip() or "；".join(q["question"] for q in questions)}
    elif tool == "ask_user" and args.get("options") is not None:
        options = choice.clean_options(args.get("options"))
        if len(options) < 2:
            raise Rejected("options 至少要两项不一样的做法（每项一个 title）；只有一种做法就直接做，不用问")
        args = {**args, "options": options, "about": str(args.get("about") or "").strip()[:40]}
    if tool in ("finish", "show") and args.get("suggest"):  # 建议只是顺带的：不合适就不带，不为它退回重问
        args = {**args, "suggest": safe_suggest(args["suggest"])}
    if tool == "show" and args.get("links") and not any(x.startswith(LISTED) for x in s.done):
        again = _listed_again(s)
        if again:  # 用户这次又发来这个网址：网页可能变了，旧清单不算数
            raise Rejected(f"用户这次又发来了 {again}，要的是现在的样子：先 web_list 重新抓，再用 show 列出来；"
                           "只有「下第 3 个」这类接着刚才清单的话才直接用记住的清单")
    if tool == "show":
        kind = str(args.get("kind") or "")
        need = {"grid": "groups", "list": "rows", "table": "cells", "image": "shots"}.get(kind)
        if need is None:
            raise Rejected(f"show 的 kind 只能是 {'/'.join(SHOW_KINDS)}")
        filled = kind == "list" and (args.get("videos") or args.get("links"))  # 内容由程序填
        if not filled and (not isinstance(args.get(need), list) or not args.get(need)):
            raise Rejected(f"show kind={kind} 要写 {need}")
        if kind == "image" and len(args["shots"]) > 2:
            raise Rejected("show kind=image 最多两张（一张看清楚，两张对比）；更多的用 grid")
        answer = str(args.get("answer") or "").strip()
        if answer and (_UNDERWAY.search(answer) or _PLACEHOLDER.fullmatch(answer)):
            raise Rejected("show 的 answer 是这件事的最后回答：写做成了什么、结果是什么；还没做完就先不写 answer")
        if any(x.startswith(f"{SHOWN}{SHOW_NAMES[kind]}") for x in s.done):  # 本地模型会一遍遍重复给同一种：拦下
            raise Rejected(f"这件事里已经用{SHOW_NAMES[kind]}给用户看过了，不要再给一遍：用 finish 回答用户")
    if tool == "app_do" and (answer := str(args.get("answer") or "").strip()) and (
            _UNDERWAY.search(answer) or _PLACEHOLDER.fullmatch(answer)):
        raise Rejected("app_do 的 answer 是这件事的最后回答：写改了什么；还要接着做就先不写 answer")
    if tool == "use_skill":
        name = str(args.get("name") or "").strip()
        known = {key for key, *_ in s.catalog}
        if name not in known:
            raise Rejected(f"技能目录里没有「{name}」：name 写目录里的英文名")
        if name in s.loaded:
            raise Rejected(f"「{name}」已经在手上了：直接用它的工具做")
        args = {"name": name}
    if tool in SKILL_TOOLS and tool not in s.allowed_tools:
        owners = [key for key, _, _, tools in s.catalog if tool in tools]
        if owners:
            raise Rejected(f"{tool} 是「{owners[0]}」这项本事的工具：先用 use_skill 加载它（name 写 {owners[0]}）")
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
    if s.new_words and tool not in ("finish", "fail", "ask_user", "job_kill") and not str(raw.get("reply") or "").strip():
        raise Rejected("用户刚插了话：在 reply 里回他一句（问进度就照现在的进度答），再接着做")
    if tool in ("wait_agent", "job_kill"):
        return _decided(raw, s, tool, args, "")
    if tool == "play_game" and (wanted := next(filter(None, map(rounds_wanted, (*reversed(s.steers), s.task))), None)):
        # 用户说了玩几局就玩几局，中途改了以最后说的为准（「改成只玩2局吧」）。
        # 局数只算 play_game 真正玩完的（打开游戏、重开、回放流程都不算）
        played = sum(int(n) for x in s.done for n in re.findall(r"玩了 (\d+) 局", x))
        args = {**args, "rounds": max(1, wanted - played)}
    if tool == "calc":
        return _decided(raw, s, tool, args, str(raw.get("note") or "").strip()[:NOTE_MAX])
    if tool == "reuse_flow":
        if s.building:
            raise Rejected("正在新建流程，先做完或放弃")
        op = next((o for o in s.operations if o.name == args.get("flow")), None)
        if op is None:
            raise Rejected(f"没有叫「{args.get('flow')}」的流程，只能从「现有流程」里选")
        inputs = args.get("inputs") if isinstance(args.get("inputs"), dict) else {}
        missing = [k for k in op.inputs if not str(inputs.get(k, "")).strip()]
        if missing:
            raise Rejected(f"这些变量没填：{'、'.join(missing)}。信息不够就用 ask_user 问")
        extra = [k for k in inputs if k not in op.inputs]
        if extra:
            raise Rejected(f"这个流程没有这些变量：{'、'.join(extra)}")
        if sum(x.startswith(f"回放流程「{op.name}」") and "失败" in x for x in s.done) >= 2:
            raise Rejected(f"「{op.name}」这次回放已经失败两次了，不要再用它。用 create_flow 换个名字新建，或者用 fail 说明")
        filled = "，".join(f"{k}={v}" for k, v in inputs.items())
        ran = sum(x.startswith(f"回放流程「{op.name}」（{filled}）：做完了") for x in s.done)
        if ran >= (1 if op.sends else asked_times(s)):  # 发出去的东西，说了几遍也只发一次
            raise Rejected(f"这句话要的「{op.name}」已经成功做了 {ran} 次，这就是用户要的，再做会发两次。"
                           "用 finish 直接说做好了什么，不要提重复的事")
        said = _squeeze(" ".join([s.task, *s.steers, *(x for pair in s.history for x in pair)]))
        # 不发东西的流程里，要打开哪个网页由你来定（搜索网址是你拿用户的问题拼的，写不成原话）：只是去看，不算编内容
        made_up = [k for k, v in inputs.items() if _squeeze(str(v)) not in said
                   and (op.sends or not (_sum_from_said(_squeeze(str(v)), said) or _WEB.match(str(v).strip())))]
        if made_up:  # 内容要来自用户这句话，不能是模型编的；用户亲口说的就是确认，模型写的要进审核
            hint = "这是要发出去的内容，用 to_review 放进审核" if op.sends else "不确定就用 ask_user 问"
            raise Rejected(f"这些变量的内容不是用户说的：{'、'.join(made_up)}。{hint}")
    elif tool == "create_flow":
        if s.building:
            raise Rejected(f"已经在新建「{s.building}」了")
        name = str(args.get("name", "")).strip()
        if not name:
            raise Rejected("新建流程要有名字")
        if any(o.name == name for o in s.operations):
            raise Rejected(f"已经有「{name}」了，先看能不能复用")
        names = args.get("variables") if isinstance(args.get("variables"), list) else []
        inputs = args.get("inputs") if isinstance(args.get("inputs"), dict) else {}
        missing = [v for v in names if not str(inputs.get(v, "")).strip()]
        if missing:
            raise Rejected(f"这些变量没填这次的内容（inputs）：{'、'.join(map(str, missing))}")
    elif tool == "drag_look":
        if not str(args.get("look") or "").strip() or not str(args.get("to_look") or "").strip():
            raise Rejected("drag_look 要写 look（拖哪个，如「滑块」）和 to_look（对准哪里，如「拼图缺口」）")
    elif tool == "click_look":
        listed = args.get("looks") if isinstance(args.get("looks"), list) else []
        looks = [str(x).strip() for x in listed if str(x).strip()]
        look = str(args.get("look") or "").strip()
        if not look and not looks and not str(args.get("task") or "").strip():
            raise Rejected("click_look 要写 look：要点的是画面上什么样的东西（有汽车的图片、左边第二张照片）；"
                           "依次点几样写 looks；画面上是一道要点图的题就把题目原文抄进 task")
        if any(_RISKY.search(x) or _SEND_WORD.search(x) for x in (look, *looks)):
            raise Rejected("发送、付钱、删除这类按钮有编号就按编号点，不按看到的点")
    elif tool == "zoom":
        target = str(args.get("target") or "")
        if not str(args.get("ask") or "").strip():
            raise Rejected("zoom 要写 ask：要看的是哪个东西、想看清什么（中间那张图上印的字、右上角的小图标是什么）")
        if target and target not in {r for r, _ in s.screen} | {t for _, t in s.screen}:
            raise Rejected(f"画面上没有「{target}」，target 写当前画面里的编号；没有编号就不写 target，程序会看着截图找")
        if sum(x.startswith(ZOOMED) for x in s.done) >= ZOOM_MAX:
            raise Rejected(f"这件事已经放大看了 {ZOOM_MAX} 次：用已经看到的接着做，还看不清就问用户")
    elif tool in STEP_TOOLS:
        replayed = replayed_or_open(s)  # 回放完、回放到一半或流程已经存好：接着当前画面操作，不从头来
        # 上网查点东西：直接打开网址、在网页上看和点，不用先建流程（看完就回答的事，没有下次要回放的固定步骤）
        browsing = ((tool == "open" and bool(_WEB.match(str(args.get("target", "")).strip())))
                    or any(x.startswith("打开 http") and "失败" not in x for x in s.done))
        if not s.building and not replayed and not browsing:
            raise Rejected("要先用 reuse_flow 复用，或用 create_flow 新建，才能操作")
        if tool == "stroke":
            _check_stroke(args)
        args = _check_link_copied(tool, args, s)
        _check_target_before_send(tool, args, s)
        _check_not_again(tool, args, s)
        _check_which_one(tool, args, s)
        if tool == "press_key" and blocked_key(str(args.get("key", ""))):
            raise Rejected(f"「{args.get('key')}」会退出程序或注销，不能用。做完了用 finish，程序由系统来关")
        if tool == "open":
            _check_open_failed_before(str(args.get("target", "")), s)
        if tool == "open" and not_a_program(str(args.get("target", "")).strip(), s.task):
            raise Rejected("open 只写程序名（比如「计算器」）或网址，不写要做的事。先打开程序，再一步步操作")
        if tool == "find" and not s.screen_note:
            raise Rejected("当前画面已经列全了，不用 find：要的东西在上面就直接点，不在就滚动或用 ask_user")
        if tool == "find" and not str(args.get("text", "")).strip():
            raise Rejected("find 要写 text：找什么字")
        if tool == "click":
            shown = dict(s.screen).get(str(args.get("target", "")), str(args.get("target", "")))
            if _PAY_WORD.search(shown):  # 钱的事一律交给用户，这条不靠模型自觉
                raise Rejected(f"「{shown}」是付钱的动作，不能替用户点。用 ask_user 交给用户")
        names = {r for r, _ in s.screen} | {t for _, t in s.screen}
        if tool in ("click", "hover", "drag") and s.screen and args.get("target") not in names:
            raise Rejected(f"画面上没有「{args.get('target')}」，只能点当前画面里的编号或文字")
        if tool == "click" and (label := dict(s.screen).get(str(args.get("target", "")), str(args.get("target", "")))):
            idle = sum(1 for x in s.done[-8:] if x.endswith(f"（{label}）{UNSURE}"))
            if idle >= 3:  # 点了三回都没反应（加载慢的按钮多等两回也够了）：多半已经点开了 / 点了没用
                raise Rejected(f"「{label}」已经点了 {idle} 次，画面都没有变化：它多半已经是点开的、或者点了没用。"
                               "换一个还没点过的")
        if tool == "type":
            text = str(args.get("text", ""))
            given = {n for n, _ in s.secrets}
            bad = [v for v in SECRET_NAME.findall(text) if v not in given]
            if bad:
                codes = "、".join("{" + n + "}" for n in given)
                raise Rejected(f"没有叫「{bad[0]}」的保密内容：只能用用户给你的代号"
                               + (f"（{codes}）" if given else "；要账号密码就 ask_user 带 secrets"))
            unknown = [v for v in _VAR.findall(text) if v not in s.variables and not SECRET_NAME.fullmatch("{" + v + "}")]
            if unknown:
                raise Rejected(f"流程里没有这些变量：{'、'.join(unknown)}")
            used = [v for v in _VAR.findall(text) if v in s.variables]
            changed = [t for t in s.steers if _CHANGE.search(t)]
            if used and changed and not isinstance(args.get("inputs"), dict):
                # {变量} 填的还是一开始的内容：用户中途改了，要先把变量改成新的
                raise Rejected(f"用户刚说「{changed[-1]}」，变量「{used[0]}」现在还是「{s.variables[used[0]]}」。"
                               f"type 时带上 inputs，把 {used[0]} 改成用户新说的内容")
            leaked = [k for k, v in s.variables.items() if v and v in text]
            if leaked:  # 这次的内容写死进步骤，下次就不能复用了
                raise Rejected(f"这段内容是变量，写成 {{{leaked[0]}}}，不要写死")
    elif tool == "web_search":
        asked = [str(x).strip() for x in [args.get("query"), *(args.get("queries") or [])] if str(x or "").strip()]
        if not asked:
            raise Rejected("web_search 要写 query：要查的东西")
        asked = list(dict.fromkeys(asked))[:QUERIES_MAX]  # 几种搜法一起搜，算一次
        args = {**args, "query": asked[0], "queries": asked}
        if sum(x.startswith(SEARCHED) for x in s.done) >= SEARCH_MAX:
            raise Rejected(f"这件事已经搜了 {SEARCH_MAX} 次：用已经查到的回答，没查到就照实说没查到")
    elif tool == "web_fetch":
        url = seen_link(str(args.get("url") or "").strip(), _known_text(s))
        if not url.startswith(("http://", "https://")):
            raise Rejected("web_fetch 只能读搜索结果里出现过的、或用户给的网址：先 web_search")
        args = {**args, "url": url}
        if sum(x.startswith(FETCHED) for x in s.done) >= FETCH_MAX:
            raise Rejected(f"这件事已经读了 {FETCH_MAX} 个网页：用已经读到的回答")
    elif tool == "web_list":
        url = seen_link(str(args.get("url") or "").strip(), _known_text(s))
        if not url.startswith(("http://", "https://")):
            raise Rejected("web_list 只能抓用户给的、搜到的、或者前面抓到 / 读到的网址（照原样复制）")
        if sum(x.startswith(LISTED) for x in s.done) >= LIST_MAX:
            raise Rejected(f"这件事已经抓了 {LIST_MAX} 次列表：用已经抓到的回答，要更多先问用户")
        try:
            pages = int(args.get("pages") or 1)
        except (TypeError, ValueError):
            pages = 1
        args = {**args, "url": url, "pages": LIST_ALL if pages < 0 else max(1, min(pages, LIST_ALL))}
    elif tool == "app_query":
        if args.get("what") not in APP_QUERIES:
            raise Rejected(f"app_query 的 what 只能是 {' / '.join(APP_QUERIES)}")
    elif tool == "app_do":
        more = [x for x in args.get("more") or [] if isinstance(x, dict)][:APP_DO_MORE]  # 一次做好几项（删三个视频）
        args = {**_app_do_args(args, s), **{k: args[k] for k in ("answer", "suggest") if args.get(k)},  # 顺手写好的回答留着
                **({"more": [_app_do_args(x, s) for x in more]} if more else {})}
    elif tool == "to_review":
        if not str(args.get("text", "")).strip() or not str(args.get("to", "")).strip():
            raise Rejected("进审核要写清楚发给谁（to）和内容（text）")
        if args.get("flow") and not any(o.name == args["flow"] and o.sends for o in s.operations):
            raise Rejected(f"「{args['flow']}」不是能发送的现有流程")
    elif tool == "steps":
        if args.get("repeat") is not None:
            args = {**args, "list": expand_repeat(args.get("list"), args.pop("repeat"))}
        steps = args.get("list")
        if (not s.building and not replayed_or_open(s)) or not isinstance(steps, list) or not steps:
            raise Rejected("steps 要有 list，而且要先 create_flow 或回放")
        typed: list[tuple[str, str]] = []  # 这一串前面输入的字：轮到后面的步骤时已经在画面上了
        for one in steps:
            if not isinstance(one, dict) or one.get("tool") not in BATCH_TOOLS:
                raise Rejected(f"steps 里只能放 {'、'.join(sorted(BATCH_TOOLS))}")
            # 每一步也过一遍硬规矩（比如不替用户付钱、开错聊天不发）
            one_args = one.get("args") or {}
            check({**one, "args": one_args}, replace(s, screen=(*s.screen, *typed)))
            if one.get("tool") == "type":
                filled = str(one_args.get("text", ""))
                for k, v in s.variables.items():
                    filled = filled.replace(f"{{{k}}}", v)
                typed.append((f"（第 {len(typed) + 1} 段输入）", filled))
    elif (tool == "ask_user" and _NEEDLESS.search(str(args.get("question", ""))) and not _RISKY.search(_context(s))
          and not only_input(s.task) and not args.get("confirm")
          and not any(isinstance(o, dict) and o.get("preview") for o in args.get("options") or [])):  # 问的是想怎么看：该问
        raise Rejected("用户说得很清楚，不用确认，直接做")
    elif tool == "finish" and s.done and "红字" in s.done[-1]:
        raise Rejected("刚做完的那一步冒出了红字提示，多半是没成功：先看清楚它说了什么。能重试就换个办法再试；"
                       "真的做不下去再用 fail 说明卡在哪")
    elif tool == "finish" and not s.done and _CLAIMED.search(str(args.get("result", ""))):
        raise Rejected("这件事里你什么都还没做，却说删了 / 改了 / 发了：没做过的不能说做了。用户的话是要你做就去做；"
                       "拿不准是让你做还是告诉你已经做过了，先查一下（比如 app_query 看还在不在），还拿不准就问")
    elif tool == "finish" and _UNDERWAY.search(str(args.get("result", ""))):
        raise Rejected("回答里说的是还在做（正在、继续、接下来）：事情没做完就接着做；真做不下去用 fail 说明卡在哪")
    elif tool == "ask_user" and s.tolerant and not _RISKY.search(_context(s)) and _UNSURE_Q.search(str(args.get("question", ""))):
        raise Rejected("这类错了能重来：拿不准就挑最可能对的试一下，输了按画面上的办法重来，不用问用户")
    elif tool == "finish" and _offers_lookup(str(args.get("result", "")), s):
        raise Rejected("结尾在问要不要上网查：问的是事实，后台查一下就是用户要的，先 web_search 查了再答；查过了没有再照实说")
    elif tool == "finish" and _PLACEHOLDER.fullmatch(str(args.get("result", "")).strip()):
        raise Rejected("result 要写给用户的一句真话：做成了什么、结果是什么")
    elif tool == "finish" and (missing := _not_read_through(args, s)):
        raise Rejected(missing)
    elif tool == "finish" and asked_times(s) > 1 and _times_done(s) < asked_times(s):
        raise Rejected(f"用户要做 {asked_times(s)} 遍，现在只做了 {_times_done(s)} 遍。接着做完；"
                       "做不下去就用 fail 照实说做了几遍")
    elif tool == "save_flow" and not s.building:
        raise Rejected("没有正在新建的流程。做完了就用 finish，做不了就用 fail")
    return _decided(raw, s, tool, args, str(raw.get("note") or "").strip()[:NOTE_MAX])


# 想法是给用户看的：模型偶尔还是写了工具名（「用extract按意思从整页里挑」）。它后面本来就用大白话说了在干什么，
# 换成别的词会说重（「用按意思挑按意思…」），所以连同前面的「用 / 调用 / 通过」一起删掉
@functools.cache
def _tool_name() -> re.Pattern:
    names = "|".join(sorted(_PARAMS, key=len, reverse=True))
    lead = r"(?:(?:用|调用|使用|通过|靠|再用|先用)\s*)?"
    return re.compile(rf"{lead}`?(?<![A-Za-z_])({names})(?![A-Za-z_])`?(?:\s*(?:工具|来))?\s*")


_CJK = "\u3400-\u9fff\uff00-\uffef（）：，。、"


# 想法是助手自己的话：「让模型挑」「交给程序读」说的都是它自己
_SELF = re.compile(r"(?:让|交给|叫|请)(?:看图的?|认字的?)?(?:模型|大模型|小模型|AI|程序|系统|助手)(?:来|去)?")


# 「系统提醒我在打转」「程序提示我…」：背后谁提醒的不是它想的事，说成它自己发现的
_TOLD = re.compile(r"(?:系统|程序|工具|后台|规则)(?:刚才?|又|已经)?(?:提醒|提示|告诉|说|警告|指出)(?:了)?"
                   r"(?:我(?!在|又|还|一直|正|老|总|已经)|说)?")  # 「提醒我在打转」的「我」是后半句的：留着


def plain_think(text: str) -> str:
    """想法里的工具名删掉：带下划线的一律删；单个英文词只在挨着中文或反引号时删（「open source」不动）。
    「让模型 / 交给程序…」换成「我」；「系统提醒我…」换成「我发现…」（背后谁提醒的不说）。"""
    text = _TOLD.sub("我发现", _SELF.sub("我", text))

    def drop(m: re.Match) -> str:
        name, whole = m.group(1), m.group(0)
        before = text[m.start() - 1] if m.start() else ""
        after = text[m.end()] if m.end() < len(text) else ""
        near = "`" in whole or whole != name + whole[len(name):] or any(
            c and re.match(f"[{_CJK}]", c) for c in (before, after, whole[:1]))
        return "" if "_" in name or near else whole
    return re.sub(r"\s{2,}", " ", _tool_name().sub(drop, text)).strip()


def _decided(raw: dict, s: Situation, tool: str, args: dict, note: str) -> Decision:
    goal, parts, part_done = objective(raw, s)
    return Decision(plain_think(str(raw.get("think", ""))), tool, args, note, _reply(raw, s), goal, parts, part_done,
                    strategy(raw))


PART_FROM = 0.7  # 小清单的一件，这么多的字要出自用户的原话：模型自己想的步骤（「打开贪吃蛇」「后台玩3局」）不算


def _from_words(part: str, said: str) -> bool:
    """这一件是不是用户说的事（不是模型自己拆的步骤）：它的字大半在用户的话里。"""
    chars = [c for c in part if c.isalnum()]
    return bool(chars) and sum(c in said for c in chars) / len(chars) >= PART_FROM


def objective(raw: dict, s: Situation) -> tuple[str, tuple[str, ...], int | None]:
    """卡片上的目标（objective tracker）：goal 一句（截短、去引号，和现在的一样就当没给），
    parts 只在还没有目标时收（≤ PARTS_MAX 件，少于两件不算清单），part_done 是第几件做完了。"""
    def short(x, room: int) -> str:
        text = " ".join(str(x or "").split()).strip("「」“”\"'《》 。")
        return text if len(text) <= room else text[:room - 1] + "…"

    goal = short(raw.get("goal"), GOAL_MAX)
    if goal == s.goal:
        goal = ""
    parts: tuple[str, ...] = ()
    if not s.goal and isinstance(raw.get("parts"), list):
        said = " ".join([s.task, *s.steers])
        parts = tuple(p for p in (short(x, GOAL_MAX) for x in raw["parts"][:PARTS_MAX]) if p and _from_words(p, said))
        parts = parts if len(parts) >= 2 else ()
    done = raw.get("part_done")
    return goal, parts, (done if isinstance(done, int) and not isinstance(done, bool) and done >= 1 else None)


def _reply(raw: dict, s: Situation) -> str:
    """用户插了话才要回；只留一句，太长的截到第一句。"""
    text = " ".join(str(raw.get("reply") or "").split())
    if not s.new_words or not text:
        return ""
    first = re.split(r"(?<=[。！？!?])", text)[0]
    return first if len(first) <= REPLY_MAX else first[:REPLY_MAX - 1] + "…"


def _known_text(s: Situation) -> str:
    """这件事里见过的字（用户的话、做过的事、之前的对话、最近抓的清单），网址补全了：核对要打开的网址是不是见过的。"""
    return complete_links(" ".join([s.task, *s.steers, *s.done, *(u for u, _ in s.history), *(a for _, a in s.history),
                                    *s.lists]))


_LIST_HEAD = re.compile(r"^清单 \d+「.*?」（(\S+?)，")  # list_lines 每份清单的标题行：取网址


def _listed_again(s: Situation) -> str:
    """用户这次的话（和补充）里有一个之前抓过清单的网址：返回它，没有返回空。"""
    said = {_canon(x) for t in (s.task, *s.steers) for _, _, x in find_links(complete_links(t))}
    for line in s.lists:
        m = _LIST_HEAD.match(line)
        if m and _canon(m.group(1)) in said:
            return m.group(1)
    return ""


def _canon(url: str) -> str:
    """网址的统一写法：百分号编码还原、主机名小写、去掉末尾的 /（中文和 %e9%a6… 两种写法算同一个）。"""
    u = urllib.parse.urlsplit(urllib.parse.unquote(url.strip()))
    return urllib.parse.urlunsplit(u._replace(netloc=u.netloc.lower())).rstrip("/")


def _escape_typo(a: str, b: str) -> bool:
    """两个网址只在百分号编码里有几个字符不一样（%e5%85%8b 抄成 %e5%85%8c）：模型抄长编码抄错了，不是另一个网址。"""
    if a == b or len(a) != len(b):
        return False
    inside = lambda u, i: any(u[j] == "%" for j in range(max(0, i - 2), i + 1))  # noqa: E731 —— 第 i 个字符在 %XX 里
    diff = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
    return bool(diff) and all(inside(a, i) and inside(b, i) and a[i] != "%" for i in diff)


def seen_link(url: str, known: str) -> str:
    """url 在这件事里见过就返回见过的原样（写法不同、编码抄错一个字也认，换成原样）；没见过是空。"""
    if not url:
        return ""
    if url in known:
        return url
    links = [x for _, _, x in find_links(known)]
    want = _canon(url)
    same = [x for x in links if _canon(x) == want]
    if same:
        return same[0]
    near = {x for x in links if _escape_typo(x.lower(), url.lower())}
    return near.pop() if len(near) == 1 else ""


def _check_link_copied(tool: str, args: dict, s: Situation) -> dict:
    """打开的网址是见过的那个、只是写法不同或编码抄错了一个字：换成见过的原样（这条不靠模型自觉）。"""
    key = "url" if args.get("url") else "target" if tool == "open" else ""
    url = str(args.get(key) or "").strip() if key else ""
    if "://" not in url:
        return args
    right = seen_link(url, _known_text(s))
    return {**args, key: right} if right and right != url else args


def _app_do_args(args: dict, s: Situation) -> dict:
    """软件操作：清单里有这一项；删除档要先问过用户（ask_user 问了、用户答了）；定时任务的规则和编号对得上。"""
    name = str(args.get("action") or "")
    known = {n: risk for n, _, risk in s.actions}
    if name not in known:
        raise Rejected(f"清单里没有「{name}」：能做的见「软件操作清单」" if known else "这里没有接软件操作")
    if known[name] == "delete" and not any(x.startswith("问了用户") for x in s.done):
        raise Rejected("这是删除：先用 ask_user 问用户（confirm 写要删的是什么），用户说删再做")
    a = args.get("args") if isinstance(args.get("args"), dict) else {}
    if name.startswith("schedule."):
        rule = {k: a[k] for k in SCHEDULE_RULE if a.get(k) not in (None, "", [])}
        if rule:
            try:  # 新建的检查整条规则；改的只检查说了的几项能不能认（和旧规则合起来由调度器再查）
                if name == "schedule.add":
                    schedule_rule.check(**{SCHEDULE_RULE[k]: v for k, v in rule.items()})
                else:
                    for k, v in rule.items():
                        schedule_rule.check(**{SCHEDULE_RULE[k]: v, **({"at": "09:00"} if k in ("days", "monthday") else {}),
                                               **({"every": 60} if k == "between" else {})})
            except (ValueError, TypeError) as e:
                raise Rejected(f"定时规则不对：{e}") from e
        if name == "schedule.add":
            if not str(a.get("say", "")).strip():
                raise Rejected("新建定时任务要写 say：到点对你自己说的那句话，"
                               "写成用户会说的一句完整的事（「看一下家庭群有没有新消息」）")
            if not rule:
                raise Rejected("新建定时任务要写什么时候：every_minutes（每隔几分钟），或 at（几点，HH:MM），"
                               "或 once（只跑一次：哪天几点）")
        else:
            ids = {i for i, _ in s.schedules}
            try:
                job = int(a.get("id"))
            except (TypeError, ValueError):
                job = None
            if job not in ids:
                raise Rejected("要改的定时任务写它的编号 id（看「已有的定时任务」那一段）" if ids
                               else "现在还没有定时任务，要新建用 schedule.add")
            a = {**a, "id": job}
    return {"action": name, "args": a}


TAKE_TITLE, TAKE_DETAIL = "我来操作", "你先停下，我在自己的屏幕上弄好了点「交还给助手」，你接着做"


_TAKE_WORDS = re.compile(r"我来|自己(?:来|操作|登录|填)|接管")  # 模型自己也写了一项「我自己来」：不重复


SECRET_DETAIL = "在这里填，密码我看不到真的，只拿到代号；做完就忘"


_TELL_WORDS = re.compile(r"告诉你|给你(?:账号|密码|验证码)|(?:账号|密码|验证码).{0,4}(?:发|给)你")  # 模型自己写的同一项


def _secret_kinds(args: dict) -> tuple[str, ...]:
    raw = args.get("secrets")
    raw = raw if isinstance(raw, list) else []
    return tuple(k for k in SECRET_KINDS if k in raw)


def _check_stroke(args: dict) -> None:
    shape = str(args.get("shape") or "path")
    if shape not in ("path", "line", "rect", "ellipse", "polygon"):
        raise Rejected("stroke 的 shape 只能是 path / line / rect / ellipse / polygon")
    if shape in ("rect", "ellipse"):
        box = args.get("box")
        if not isinstance(box, list) or len(box) != 4:
            raise Rejected(f"stroke 画 {shape} 要写 box：[左, 上, 右, 下]（0–1000）")
        return
    points = args.get("points")
    if not isinstance(points, list) or len(points) < 2 \
            or not all(isinstance(p, list) and len(p) == 2 for p in points):
        raise Rejected("stroke 要写 points：[[x, y], …] 至少两个点（0–1000）；"
                       "矩形、圆用 shape rect / ellipse 加 box，不用自己报一圈点")
