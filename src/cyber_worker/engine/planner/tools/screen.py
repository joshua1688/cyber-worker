"""在画面上动手的工具（点、打字、按键、滚动、拖、悬停、描线、打开……）和 steps 连着做：这一组的硬规矩。"""

from __future__ import annotations

import datetime
import json
import re
import urllib.parse
from dataclasses import replace

from cyber_worker.engine.llm import call_args
from cyber_worker.engine.planner import app_first
from cyber_worker.engine.planner.checks import (
    ASKED,
    CHANGE,
    CN_DIGITS,
    DOING,
    ENTER,
    KIND_NAMES,
    LINK,
    MAX_UNSURE_SENDS,
    PAY_BUTTON,
    PAY_WORD,
    PRESS,
    PRESSING,
    QUALIFIED,
    REPEAT_MAX,
    SECRET_NAME,
    SEND_WORD,
    STATE_NOTES,
    SUBMIT,
    UNSURE,
    VAR,
    WEB,
    asked_times,
    blocked_key,
    check,
    form,
    fraction,
    rule,
    squeeze,
    switch_key,
)
from cyber_worker.engine.planner.situation import BadShape, Rejected, Situation
from cyber_worker.engine.planner.tools import BATCH_TOOLS, DEVICE_ACTIONS, GESTURE_KINDS, STEP_TOOLS, merged
from cyber_worker.engine.planner.tools.web import check_link_copied


@form("scroll")
def _scroll_form(tool: str, args: dict, s: Situation) -> dict:
    if args.get("to") is not None and fraction(args.get("to")) is None:
        raise Rejected("scroll 的 to 是 0 到 1 之间的数（0 开头、1 结尾）")
    return args


def _within(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1000


def _spot(v: object) -> bool:
    """设备画面上的一点：[x, y]，0–1000。"""
    return isinstance(v, list) and len(v) == 2 and all(map(_within, v))


@form("swipe")
def _swipe_form(tool: str, args: dict, s: Situation) -> dict:
    if args.get("direction") not in ("up", "down", "left", "right"):
        raise Rejected("swipe 的 direction 是手指往哪边走：up / down / left / right")

    start = args.get("from")
    if start is not None and not _spot(start):
        raise Rejected("swipe 的 from 是起手的位置 [x, y]，两个 0 到 1000 的数，按设备画面算")
    if args.get("distance") is not None and not (_within(args["distance"]) and args["distance"] > 0):
        raise Rejected("swipe 的 distance 是划多远，大于 0、不超过 1000 的数")
    return args


@form("gesture")
def _gesture_form(tool: str, args: dict, s: Situation) -> dict:
    kind = args.get("kind")
    if kind not in GESTURE_KINDS:
        raise Rejected("gesture 的 kind 只能是 " + " / ".join(GESTURE_KINDS))
    for key in ("at", "to_at"):
        if args.get(key) is not None and not _spot(args[key]):
            raise Rejected(f"gesture 的 {key} 是 [x, y]，两个 0 到 1000 的数，按设备画面算")

    def number(key: str, low: float, high: float) -> bool:
        v = args.get(key)
        return isinstance(v, (int, float)) and not isinstance(v, bool) and low <= v <= high
    if kind == "pinch" and not (number("scale", 0.1, 10) and args["scale"] != 1):
        raise Rejected("pinch 要写 scale：放大写大于 1 的数（如 2），缩小写小于 1 的数（如 0.5）")
    if kind == "rotate" and not (number("degrees", -360, 360) and args["degrees"]):
        raise Rejected("rotate 要写 degrees：转多少度，正数顺时针，-360 到 360")
    if kind == "multi_swipe" and not (args.get("direction") in ("up", "down", "left", "right") and number("fingers", 2, 4)):
        raise Rejected("multi_swipe 要写 direction（手指往哪边走）和 fingers（2 到 4）；一根手指用 swipe")
    placed = (args.get("target") or args.get("at")) and (args.get("to") or args.get("to_at"))
    if kind in ("hold_drag", "hold_tap") and not placed:
        raise Rejected(f"{kind} 要写从哪里（target 或 at）和到哪里（to 或 to_at）")
    if args.get("times") is not None and not number("times", 1, 50):
        raise Rejected("times 是点几下，1 到 50")
    return args


@form("adjust_picker")
def _adjust_picker_form(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("value") or "").strip():
        raise Rejected("adjust_picker 要写 value：滚轮要选到哪个值")
    if not args.get("target") and not _spot(args.get("at")):
        raise Rejected("adjust_picker 要写是哪个滚轮：target（现在选中的那一项的编号）或 at（[x, y]，0 到 1000）")
    return {**args, "value": str(args["value"]).strip()}


@form("device")
def _device_form(tool: str, args: dict, s: Situation) -> dict:
    if args.get("action") not in DEVICE_ACTIONS:
        raise Rejected("device 的 action 只能是 " + " / ".join(DEVICE_ACTIONS))
    if args["action"] == "open_app" and not str(args.get("app") or "").strip():
        if name := _the_app(s):
            return {**args, "app": name}
        apps = "、".join(sorted(_installed(s))[:APPS_LISTED])
        raise Rejected('open_app 还要写打开哪个应用，两个参数都要：{"action": "open_app", "app": "应用在设备上的名字"}'
                       + (f"。app 从装着的里挑一个照抄：{apps}；没有能做这件事的就 ask_user 问用户东西在哪" if apps else ""))
    if args.get("again") and not any(x.startswith(f"打开「{args.get('app')}」") for x in s.done):
        raise Rejected("只能关掉重开这次你自己打开的应用；用户原来就开着的不能关，先不带 again 打开它")
    return args


_OPENS = re.compile(r"(?<!不)(?<!没)(?<!别)(?:打开|启动|进入|切到|切换到)(?:手机上的|手机里的|设备上的)?")


def _installed(s: Situation) -> set[str]:
    """接着的设备上装了哪些应用。"""
    return {a.strip() for line in s.devices for a in line.partition("：")[2].split("、") if len(a.strip()) >= 2}


def _the_app(s: Situation) -> str:
    """没写打开哪个应用：想法里说了「打开某某」的就是它（先看这一步的，再看上一步的）；
    没说的，用户的话里只提到设备上的一个应用，就是它。"""
    installed = _installed(s)
    for thought in reversed(s.thoughts[-2:]):
        after = [x.lstrip("「“\"'《") for x in _OPENS.split("".join(thought.split()))[1:]]
        opened = {max(hit, key=len) for x in after if (hit := [a for a in installed if x.startswith("".join(a.split()))])}
        if len(opened) == 1:
            return opened.pop()
    said = "".join(s.task.split())
    named = [a for a in installed if "".join(a.split()) in said]
    named = [a for a in named if not any(a != b and a in b for b in named)]  # 「百度」「百度地图」都对上时是长的那个
    return named[0] if len(named) == 1 else ""


APPS_LISTED = 60  # 没写打开哪个应用时，最多列这么多个给它挑
SWITCH_NOTE = ("不用切换程序的键：你在自己的屏幕上干活，按了没用。要用哪个程序就 open 它；"
               "用户开着的窗口、用户同意借的，用 open 带 borrow: true 借过来")


@form("wait")
def _wait_form(tool: str, args: dict, s: Situation) -> dict:
    """等几秒（seconds），或者等到今天的几点（until）。"""
    until = str(args.get("until") or "").strip().replace("：", ":")
    if not until:
        return {k: v for k, v in args.items() if k != "until"}
    try:
        at = datetime.time.fromisoformat(until.zfill(5))
    except ValueError:
        raise Rejected("wait 的 until 写今天的几点：HH:MM 或 HH:MM:SS，如 09:00") from None
    return {"until": at.strftime("%H:%M:%S" if at.second else "%H:%M")}


@form("hold_key")
def _hold_key_form(tool: str, args: dict, s: Situation) -> dict:
    if blocked_key(str(args.get("key", ""))):
        raise Rejected(f"「{args.get('key')}」会退出程序或注销，不能用")
    return args


@rule("play_game", "play_cards")
def _play_game(tool: str, args: dict, s: Situation) -> dict:
    if wanted := next(filter(None, map(rounds_wanted, (*reversed(s.steers), s.task))), None):
        # 用户说了玩几局就玩几局，中途改了以最后说的为准（「改成只玩2局吧」）。
        # 局数只算 play_game 真正玩完的（打开游戏、重开、回放工作流都不算）
        played = sum(int(n) for x in s.done for n in re.findall(r"[玩打]了 (\d+) 局", x))
        args = {**args, "rounds": max(1, wanted - played)}
    return on_screen(tool, args, s)


NAMED_TARGET = {"click", "hover", "drag", "gesture", "adjust_picker"}


def by_words(args: dict, screen) -> dict:
    """目标写的是上面的字、又不是一字不差：只有一处对得上就用它；有好几处就列出来让模型挑编号。"""
    exact = {r for r, _ in screen} | {t for _, t in screen}
    for key in ("target", "to"):
        want = str(args.get(key) or "")
        flat = squeeze(want).casefold()
        if not flat or want in exact:
            continue
        shown = [(r, t, squeeze(t).casefold()) for r, t in screen]
        hits = [(r, t) for r, t, x in shown if x == flat] or [(r, t) for r, t, x in shown if flat in x]
        if len(hits) == 1:
            args = {**args, key: hits[0][0]}
        elif hits:
            raise Rejected(f"画面上写着「{want}」的有 {len(hits)} 处，写编号说是哪一个："
                           + "；".join(f"{r} {t[:30]}" for r, t in hits[:6]))
    return args


@rule(*(STEP_TOOLS - {"play_game", "play_cards"}))  # play_game、play_cards 先改局数再走这里
def on_screen(tool: str, args: dict, s: Situation) -> dict:
    if tool in NAMED_TARGET:
        args = by_words(args, s.screen)
    # 还没复用、也没新建工作流就动手：不退回，主循环替它开始记（automation/agent/loop.auto_workflow）
    if tool == "stroke":
        check_stroke(args)
    args = check_link_copied(tool, args, s)
    check_target_before_send(tool, args, s)
    check_not_again(tool, args, s)
    check_which_one(tool, args, s)
    if tool == "press_key" and blocked_key(str(args.get("key", ""))):
        raise Rejected(f"「{args.get('key')}」会退出程序或注销，不能用。做完了用 finish，程序由系统来关")
    if tool in ("press_key", "hold_key") and switch_key(str(args.get("key", ""))):
        raise Rejected(SWITCH_NOTE)
    if tool == "open" and program_names(str(args.get("target", "")), "", s) & MOBILE:  # 手机 / 平板只有借这一种开法
        args = {**args, "borrow": True}
    if tool == "open" and args.get("new") and (args.get("borrow") or args.get("again")):
        raise Rejected("new 是另开一份，borrow 是用用户那份，again 是关掉重开自己的：只能写一个")
    if tool == "open" and args.get("again") and args.get("borrow"):
        raise Rejected("借来的窗口是用户的程序，不能关掉重开：要重开就问用户")
    if tool == "open" and not (args.get("again") or args.get("borrow") or args.get("new")):  # 换了做法，不算原样再开
        check_open_failed_before(str(args.get("target", "")), s)
    if tool == "open" and args.get("borrow"):
        check_borrow_allowed(str(args.get("target", "")), s, str(args.get("window") or ""))
    if tool == "open" and str(args.get("target", "")).strip() not in s.programs \
            and not_a_program(str(args.get("target", "")).strip(), s.task):
        raise Rejected("open 只写程序名（比如「计算器」）或网址，不写要做的事。先打开程序，再一步步操作")
    if tool == "find" and not s.screen_note:
        raise Rejected("当前画面已经列全了，不用 find：要的东西在上面就直接点，不在就滚动或用 ask_user")
    if tool == "find" and not str(args.get("text", "")).strip():
        raise Rejected("find 要写 text：找什么字")
    if tool == "click":
        shown = dict(s.screen).get(str(args.get("target", "")), str(args.get("target", "")))
        if PAY_WORD.search(shown):  # 钱的事一律交给用户，这条不靠模型自觉
            raise Rejected(f"「{shown}」是付钱的动作，不能替用户点。用 ask_user 交给用户")
    check_not_paying(tool, args, s)
    names = {r for r, _ in s.screen} | {t for _, t in s.screen}
    if tool == "hover" and not str(args.get("target") or "").strip():
        raise Rejected("hover 要写 target：停在哪个编号上；看图表上弹出来的数就写 look：哪张图")
    if tool in ("click", "hover", "drag") and s.screen and args.get("target") not in names:
        raise Rejected(f"画面上没有「{args.get('target')}」，只能点当前画面里的编号或文字")
    if tool == "click" and (label := dict(s.screen).get(str(args.get("target", "")), str(args.get("target", "")))):
        idle = sum(1 for x in s.done[-8:] if x.endswith(f"（{label}）{UNSURE}"))
        if idle >= 3:  # 点了三回都没反应（加载慢的按钮多等两回也够了）：多半已经点开了 / 点了没用
            raise Rejected(f"「{label}」已经点了 {idle} 次，画面都没有变化：它多半已经是点开的、或者点了没用。"
                           "换一个还没点过的")
    if tool == "type":
        _check_typed(args, s)
    return args


def _check_typed(args: dict, s: Situation) -> None:
    text = str(args.get("text", ""))
    given = {n for n, _ in s.secrets}
    bad = [v for v in SECRET_NAME.findall(text) if v not in given]
    if bad:
        codes = "、".join("{" + n + "}" for n in given)
        raise Rejected(f"没有叫「{bad[0]}」的保密内容：只能用用户给你的代号"
                       + (f"（{codes}）" if given else "；要账号密码就 ask_user 带 secrets"))
    unknown = [v for v in VAR.findall(text) if v not in s.variables and not SECRET_NAME.fullmatch("{" + v + "}")]
    if unknown:
        raise Rejected(f"工作流里没有这些变量：{'、'.join(unknown)}")
    used = [v for v in VAR.findall(text) if v in s.variables]
    changed = [t for t in s.steers if CHANGE.search(t)]
    if used and changed and not isinstance(args.get("inputs"), dict):
        # {变量} 填的还是一开始的内容：用户中途改了，要先把变量改成新的
        raise Rejected(f"用户刚说「{changed[-1]}」，变量「{used[0]}」现在还是「{s.variables[used[0]]}」。"
                       f"type 时带上 inputs，把 {used[0]} 改成用户新说的内容")
    leaked = [k for k, v in s.variables.items() if v and v in text]
    if leaked:  # 这次的内容写死进步骤，下次就不能复用了
        raise Rejected(f"这段内容是变量，写成 {{{leaked[0]}}}，不要写死")


STEPS_HOW = ('steps 的 list 是空的，要把每一步都写出来，照这个样子（编号换成当前画面上的）：'
             '{"tool": "steps", "args": {"list": [{"tool": "type", "args": {"target": "e3", "text": "1234"}}, '
             '{"tool": "click", "args": {"target": "e4"}}]}}')


def _listed(args: dict) -> dict:
    """steps 的几种写偏的写法都认：整串写成了 JSON 字符串、名字写成 steps / actions、一步的参数没放进 args。"""
    steps = next((args[k] for k in ("list", "steps", "actions") if args.get(k)), None)
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except ValueError:
            steps = None
    if isinstance(steps, list):
        steps = [{"tool": x["tool"], "args": call_args(x)} if isinstance(x, dict) and "args" not in x and "tool" in x else x
                 for x in steps]
    return {**{k: v for k, v in args.items() if k not in ("steps", "actions")}, "list": steps}


def _unmerged(one: object) -> object:
    """连着做的一步：合并过的工具换成真正的那个动作。"""
    if not isinstance(one, dict):
        return one
    given = one.get("args")
    tool, args = merged.split(one.get("tool"), given if isinstance(given, dict) else {})
    return {**one, "tool": tool, "args": args}


@rule("steps")
def _steps(tool: str, args: dict, s: Situation) -> dict:
    args = _listed(args)
    if args.get("repeat") is not None:
        args = {**args, "list": expand_repeat(args.get("list"), args.pop("repeat"))}
    steps = args.get("list")
    if not isinstance(steps, list) or not steps:
        raise BadShape(STEPS_HOW)
    typed: list[tuple[str, str]] = []  # 这一串前面输入的字：轮到后面的步骤时已经在画面上了
    steps = [_unmerged(one) for one in steps]
    args = {**args, "list": steps}
    for one in steps:
        if not isinstance(one, dict) or one.get("tool") not in BATCH_TOOLS:
            raise Rejected(f"steps 里只能放 {'、'.join(sorted({*BATCH_TOOLS, *merged.IN_STEPS} - merged.HIDDEN))}")
        # 每一步也过一遍硬规矩（比如不替用户付钱、开错聊天不发）
        one_args = one.get("args") or {}
        check({**one, "args": one_args}, replace(s, screen=(*s.screen, *typed)))
        if one.get("tool") == "type":
            filled = str(one_args.get("text", ""))
            for k, v in s.variables.items():
                filled = filled.replace(f"{{{k}}}", v)
            typed.append((f"（第 {len(typed) + 1} 段输入）", filled))
    return args


def unsure_send(text: str) -> bool:
    action = text.removesuffix(UNSURE).casefold()
    return text.endswith(UNSURE) and (bool(SUBMIT.search(action)) or action.startswith(tuple(f"按 {k}" for k in ENTER)))


TURNED_DOWN = re.compile(r"繁忙|稍后再试|稍后重试|请重试|超时|错误码")
_RED = re.compile(r"([^、（）\n]+)（红字）")
_RED_FINE = re.compile(r"成功|完成|(?:保存|提交|添加|发送|登记|修改|更新|删除|领取|预约|收藏|存)好?了(?!.*失败)|"
                       r"已(?!经|被|满|约满|过期|失效|售罄|抢光|结束|存在|停|关|取消)|"
                       r"^[\s¥￥$+\-−\d.,，:%元起/xX×件折券省减免共合计实付到手价优惠]+$")
WENT_THROUGH = re.compile(r"成功|已提交|已发|已下单|已预约|已报名|(?<!订)单号")


def red_alert(line: str) -> bool:
    """这一步冒出来的红字里有没有像报错的：「已保存」「预约成功」、价钱也常是红的，不算。"""
    return any(not _RED_FINE.search(x.split("新出现：")[-1].strip()) for x in _RED.findall(line))


def turned_down(line: str) -> bool:
    """按了提交，页面当场说没成（红字报错、系统繁忙），又没有一处说成了：这一下不算交过，改好可以再交。"""
    return bool(PRESS.match(line)) and (bool(TURNED_DOWN.search(line)) or red_alert(line)) and not WENT_THROUGH.search(line)


def check_not_paying(tool: str, args: dict, s: Situation) -> None:
    """付钱的按钮不许绕着按：画面上有它时用回车、空格去按（焦点可能就在它上面）。搜索框里的回车不拦。"""
    if tool != "press_key" or str(args.get("key", "")).strip().casefold() not in PRESSING:
        return
    texts = [STATE_NOTES.sub("", t).strip() for _, t in s.screen]
    if any(t.startswith("输入框") and "已选中" in t and "搜" in t for _, t in s.screen):
        return
    if pay := next((t for t in texts if PAY_BUTTON.fullmatch(t)), ""):
        raise Rejected(f"画面上有「{pay}」，按{args.get('key')}可能就把钱付了，不能替用户按。"
                       "别的都弄好了就用 ask_user 交给用户点；用户说「直接做」也一样，花钱的这一下要他自己来")


def check_not_again(tool: str, args: dict, s: Situation) -> None:
    """提交一类的按钮做成过一次，同样的内容不再按：发两遍、加两遍好友收不回来。这条不靠模型自觉。"""
    enter = tool == "press_key" and str(args.get("key", "")).strip().casefold() in ENTER
    if tool != "click" and not enter:
        return
    ref = str(args.get("target", ""))
    label = dict(s.screen).get(ref, ref) if not enter else "回车"
    if not enter and not SUBMIT.search(label):
        return
    pressed, typed = [], ""
    for line in s.done:
        if line.startswith("等到了 "):  # 等到了开始的时间：之前按的是还没开始的时候，现在再按才算数
            pressed, typed = [], ""
            continue
        if line.startswith("输入 ") and "失败" not in line:
            typed = line[3:].removesuffix(UNSURE)
            continue
        if line.startswith("下拉框「") and "」选了「" in line:  # 改了选项：交的已经不是同样的内容
            typed = line
            continue
        if turned_down(line):
            typed = ""
            continue
        m = PRESS.match(line)
        if m and "失败" not in line and SUBMIT.search(m[2]):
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


def visible_on_screen(value: str, shown: str) -> bool:
    """画面上看得到这个内容：原样有，或者能拆成画面上都有的几段（「张三爬山」= 张三 + 爬山）。每段至少两个字，不拆成单字乱凑。"""
    if value in shown:
        return True
    ok = [True] + [False] * len(value)
    for i in range(len(value)):
        if not ok[i]:
            continue
        if value[i] in LINK:
            ok[i + 1] = True
        for j in range(i + 2, len(value) + 1):
            if value[i:j] in shown:
                ok[j] = True
    return ok[-1] and len(value) >= 2


def check_which_one(tool: str, args: dict, s: Situation) -> None:
    """画面上有好几个同名的（张伟（同事）、张伟（大学同学）），用户这次没说是哪一个，就不能替他选，也不能按记忆选。"""
    if tool != "click":
        return
    label = dict(s.screen).get(str(args.get("target", "")), "")
    shown = [STATE_NOTES.sub("", t).strip() for _, t in s.screen]
    label = STATE_NOTES.sub("", label).strip()
    m = QUALIFIED.match(label)
    if not m:
        return
    name, which = m[1].strip(), m[2].strip()
    if name in KIND_NAMES:
        return
    others = [t for t in shown if t != label and (o := QUALIFIED.match(t)) and o[1].strip() == name and o[2].strip() != which]
    answers = [m2.group(2) for line in s.done if (m2 := ASKED.match(line))]  # 问过以后用户答的也算他说的
    said = squeeze(" ".join([s.task, *s.steers, *answers]))
    if others and squeeze(which) not in said:
        raise Rejected(f"画面上有好几个「{name}」，用户这次没说是「{which}」那个。用 ask_user 问是哪一个；以前记得的不算")


def check_target_before_send(tool: str, args: dict, s: Situation) -> None:
    """按发送之前，发给谁、发什么都要在画面上看得到：开错聊天绝不能发，这条不靠模型自觉。"""
    texts = dict(s.screen)
    if tool == "click":
        target = str(args.get("target", ""))
        sending = SEND_WORD.search(texts.get(target, target))
    elif tool == "press_key":
        sending = str(args.get("key", "")).casefold() in ENTER and any(
            SEND_WORD.fullmatch(t.strip()) for t in texts.values())
    else:
        return
    if not sending:
        return
    if sum(unsure_send(x) for x in s.done) >= MAX_UNSURE_SENDS:
        raise Rejected("发送已经按过了，画面都没变，不知道发出去没有。不能再按，用 ask_user 让用户看一眼")
    shown = squeeze(" ".join(texts.values()))
    missing = [v for v in s.variables.values() if v and not visible_on_screen(squeeze(v), shown)]
    if missing:
        raise Rejected(f"画面上看不到「{'、'.join(missing)}」，不能发。可能开错了地方，用 fail 说明")


def not_a_program(target: str, task: str) -> bool:
    """open 的 target 写成了要做的事（「计算器算一下2+2等于多少」）：程序名不带算式、问号、整句话。网址不算。"""
    if not target or WEB.match(target):
        return False
    # 照抄了原话里一长段带中文的：多半把要做的事当成了程序名。纯英文名（TextEdit、Visual Studio Code）照抄是对的
    copied = len(target) >= 8 and target in task and bool(re.search(r"[\u4e00-\u9fff]", target))
    return len(target) > 30 or bool(DOING.search(target)) or copied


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


def rounds_wanted(task: str) -> int | None:
    """用户这句话里说的局数（「玩3局」「连玩三局」「来两盘」）；没说返回 None。"""
    m = re.search(r"(\d+|[一两二三四五六七八九十])\s*(?:局|盘|把)", task or "")
    if not m:
        return None
    n = int(m.group(1)) if m.group(1).isdigit() else CN_DIGITS[m.group(1)]
    return n if 0 < n <= 50 else None


def same_target(a: str, b: str) -> bool:
    """同一个打开对象：一样的名字，或者同一个网页（问号后面的参数不算）。"""
    a, b = a.strip(), b.strip()
    if a == b:
        return True
    if not (WEB.match(a) and WEB.match(b)):
        return False
    pa, pb = urllib.parse.urlparse(a), urllib.parse.urlparse(b)
    return (pa.netloc, pa.path.rstrip("/")) == (pb.netloc, pb.path.rstrip("/"))


# 要打开的程序用户自己正开着：程序这样告诉模型，同一句也用来认出它试过了
IN_USE = ("没有另开「{target}」：用户自己正开着它。不用他窗口里的内容、账号的（终端、计算器），直接 open 加 new: true "
          "另开一份，不用问。要用他那份的：用户说过要你用他开着的就直接 open 加 borrow: true；没说过就 ask_user "
          "问能不能借过来用（选项：借给你用 / 不用了），他同意了下一步就是 open 加 borrow: true。要翻记录、要点东西都得借，"
          "glance 只看得到现在这一屏")
IN_USE_LINE = re.compile(r"没有另开「(.+?)」：")


def check_open_failed_before(target: str, s: Situation) -> None:
    """打开过同一个东西、失败了：原样再开一遍还是一样，不让白等。"""
    for line in s.done:
        used = IN_USE_LINE.match(line)
        if used and same_target(used.group(1), target):
            raise Rejected(f"「{target}」用户自己正开着：不用他窗口里的内容就 open 加 new: true 另开一份；"
                           "要用他那份就先 ask_user 问能不能借，他同意了用 open 加 borrow: true")
        name, sep, why = line.partition(" 失败：")
        if sep and name.startswith("打开 ") and same_target(name[3:], target):
            raise Rejected(f"「{target}」刚才打开失败了（{why}），再开一遍还是一样。换个明显不同的办法，"
                           "或者用 ask_user 问用户，或者用 fail 说清楚卡在哪")


# 同一个程序常见的几种叫法（中文名、英文名、进程名）
MOBILE = frozenset({"移动设备", "平板", "手机"})  # 投屏过来的设备：「平板（vivo Pad3 Pro）」
SAME_PROGRAM = (frozenset({"微信", "wechat", "weixin"}), frozenset({"企业微信", "wecom", "wxwork"}),
                frozenset({"钉钉", "dingtalk"}), frozenset({"飞书", "lark", "feishu"}), frozenset({"小程序", "weapp"}),
                MOBILE)
SHARED_RUN = 3  # 用户的话和程序名 / 窗口标题连着有这么多个汉字一样，就算说的是它
_HOSTED = re.compile(r"(.+?)（窗口在(.+?)里）")


def program_names(target: str, window: str, s: Situation) -> set[str]:
    """借窗口时这个程序可能被叫成的名字：程序名和拆开的词、窗口标题、别名，以及挂着它窗口的宿主程序。"""
    name = target.strip().removesuffix(".app").casefold()
    out = {name, *name.split(), window.strip().casefold(), re.sub(r"（[^（）]*）$", "", name).strip()}
    for _ in range(2):
        out |= {n for group in SAME_PROGRAM if out & group for n in group}
        for line in s.programs:
            m = _HOSTED.fullmatch(line.strip())
            if m and m.group(1).casefold() in out:
                out.add(m.group(2).casefold())
    return out - {""}


def shares_run(name: str, said: str) -> bool:
    """name 里有连着 SHARED_RUN 个汉字也出现在 said 里（「单机斗地主单机版」和「…单机斗地主…」）。"""
    return any(all("\u4e00" <= c <= "\u9fff" for c in name[i:i + SHARED_RUN]) and name[i:i + SHARED_RUN] in said
               for i in range(len(name) - SHARED_RUN + 1))


def check_borrow_allowed(target: str, s: Situation, window: str = "") -> None:
    """借用户开着的窗口动到的是用户自己的东西：用户的话里提到了这个程序，或者这件事里问过用户，才借。"""
    said = " ".join((s.task, *s.steers)).casefold()
    if any(n in said or shares_run(n, said) for n in program_names(target, window, s)) \
            or any(ASKED.match(x) for x in s.done) or app_first.on_device(target, s):
        return
    raise Rejected("借用户开着的窗口要用户自己说过；没说就 ask_user 问（用他开着的那个，还是不用）")


@rule("glance")
def _glance_rule(tool: str, args: dict, s: Situation) -> dict:
    """看一眼用户自己的窗口：用户的话里提到了这个程序、这件事里问过用户、或者以前同意过，才看。"""
    program = str(args.get("program") or "").strip()
    if not program:
        raise Rejected("glance 要写 program：照「用户电脑上开着的程序」里的名字写")
    names = program_names(program, str(args.get("window") or ""), s)
    if any(n in {x.casefold() for x in s.glance_ok} for n in names):
        return args
    try:
        check_borrow_allowed(program, s, str(args.get("window") or ""))
    except Rejected:
        raise Rejected("看用户开着的窗口要用户自己点过这个程序，或者先 ask_user 问看哪个（选项写开着的程序名，"
                       "最可能的放第一个，加一个「不用了」）") from None
    return args


def check_stroke(args: dict) -> None:
    shape = str(args.get("shape") or "path")
    if shape not in ("path", "line", "rect", "ellipse", "polygon", "follow"):
        raise Rejected("stroke 的 shape 只能是 path / line / rect / ellipse / polygon / follow")
    if shape in ("rect", "ellipse"):
        box = args.get("box")
        if not isinstance(box, list) or len(box) != 4:
            raise Rejected(f"stroke 画 {shape} 要写 box：[左, 上, 右, 下]（0–1000）")
        return
    looks = args.get("looks")
    if shape == "follow" and isinstance(looks, list) and len(looks) >= 2:
        return
    points = args.get("points")
    if shape == "follow" and not (isinstance(points, list) and len(points) >= 2):
        raise Rejected("follow 要写 looks：起点、终点长什么样（[\"绿色圆点\", \"红色圆点\"]；描一圈写起点和对面那段线，"
                       "加 close），程序照画面找准位置")
    if not isinstance(points, list) or len(points) < 2 \
            or not all(isinstance(p, list) and len(p) == 2 for p in points):
        raise Rejected("stroke 要写 points：[[x, y], …] 至少两个点（0–1000）；"
                       "矩形、圆用 shape rect / ellipse 加 box，不用自己报一圈点")


@form("to_tablet")
def _to_tablet_form(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("path") or "").startswith(("/", "~")):
        raise Rejected("to_tablet 的 path 要写文件的完整路径（从 / 开头），照给你的原样")
    return args


@form("choose_file")
def _choose_file_form(tool: str, args: dict, s: Situation) -> dict:
    path = str(args.get("path") or "").strip()
    if not path.startswith(("/", "~")) and not re.match(r"[A-Za-z]:[\\/]", path):
        raise Rejected("choose_file 的 path 要写文件的完整路径（从 / 开头），照给你的原样")
    return {**args, "path": path}
