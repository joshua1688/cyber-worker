"""在画面上动手的工具（点、打字、按键、滚动、拖、悬停、描线、打开……）和 steps 连着做：这一组的硬规矩。"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import replace

from cyber_worker.engine.planner.checks import (
    ASKED,
    CHANGE,
    CN_DIGITS,
    DOING,
    ENTER,
    LINK,
    MAX_UNSURE_SENDS,
    PAY_WORD,
    PRESS,
    QUALIFIED,
    REPEAT_MAX,
    SECRET_NAME,
    SEND_WORD,
    SPOT_NAME,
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
)
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools import BATCH_TOOLS, STEP_TOOLS
from cyber_worker.engine.planner.tools.web import check_link_copied


@form("scroll")
def _scroll_form(tool: str, args: dict, s: Situation) -> dict:
    if args.get("to") is not None and fraction(args.get("to")) is None:
        raise Rejected("scroll 的 to 是 0 到 1 之间的数（0 开头、1 结尾）")
    return args


@form("hold_key")
def _hold_key_form(tool: str, args: dict, s: Situation) -> dict:
    if blocked_key(str(args.get("key", ""))):
        raise Rejected(f"「{args.get('key')}」会退出程序或注销，不能用")
    return args


@rule("play_game")
def _play_game(tool: str, args: dict, s: Situation) -> dict:
    if wanted := next(filter(None, map(rounds_wanted, (*reversed(s.steers), s.task))), None):
        # 用户说了玩几局就玩几局，中途改了以最后说的为准（「改成只玩2局吧」）。
        # 局数只算 play_game 真正玩完的（打开游戏、重开、回放流程都不算）
        played = sum(int(n) for x in s.done for n in re.findall(r"玩了 (\d+) 局", x))
        args = {**args, "rounds": max(1, wanted - played)}
    return on_screen(tool, args, s)


@rule(*(STEP_TOOLS - {"play_game"}))  # play_game 先改局数再走这里
def on_screen(tool: str, args: dict, s: Situation) -> dict:
    # 还没复用、也没新建流程就动手：不退回，主循环替它开始记（flow/agent/loop.auto_flow）
    if tool == "stroke":
        check_stroke(args)
    args = check_link_copied(tool, args, s)
    check_target_before_send(tool, args, s)
    check_not_again(tool, args, s)
    check_which_one(tool, args, s)
    if tool == "press_key" and blocked_key(str(args.get("key", ""))):
        raise Rejected(f"「{args.get('key')}」会退出程序或注销，不能用。做完了用 finish，程序由系统来关")
    if tool == "open":
        check_open_failed_before(str(args.get("target", "")), s)
    if tool == "open" and args.get("borrow"):
        check_borrow_allowed(str(args.get("target", "")), s)
    if tool == "open" and not_a_program(str(args.get("target", "")).strip(), s.task):
        raise Rejected("open 只写程序名（比如「计算器」）或网址，不写要做的事。先打开程序，再一步步操作")
    if tool == "find" and not s.screen_note:
        raise Rejected("当前画面已经列全了，不用 find：要的东西在上面就直接点，不在就滚动或用 ask_user")
    if tool == "find" and not str(args.get("text", "")).strip():
        raise Rejected("find 要写 text：找什么字")
    if tool == "click":
        shown = dict(s.screen).get(str(args.get("target", "")), str(args.get("target", "")))
        if PAY_WORD.search(shown):  # 钱的事一律交给用户，这条不靠模型自觉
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
        raise Rejected(f"流程里没有这些变量：{'、'.join(unknown)}")
    used = [v for v in VAR.findall(text) if v in s.variables]
    changed = [t for t in s.steers if CHANGE.search(t)]
    if used and changed and not isinstance(args.get("inputs"), dict):
        # {变量} 填的还是一开始的内容：用户中途改了，要先把变量改成新的
        raise Rejected(f"用户刚说「{changed[-1]}」，变量「{used[0]}」现在还是「{s.variables[used[0]]}」。"
                       f"type 时带上 inputs，把 {used[0]} 改成用户新说的内容")
    leaked = [k for k, v in s.variables.items() if v and v in text]
    if leaked:  # 这次的内容写死进步骤，下次就不能复用了
        raise Rejected(f"这段内容是变量，写成 {{{leaked[0]}}}，不要写死")


@rule("steps")
def _steps(tool: str, args: dict, s: Situation) -> dict:
    if args.get("repeat") is not None:
        args = {**args, "list": expand_repeat(args.get("list"), args.pop("repeat"))}
    steps = args.get("list")
    if not isinstance(steps, list) or not steps:
        raise Rejected("steps 要有 list：一步一个 {tool, args}")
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
    return args


def unsure_send(text: str) -> bool:
    action = text.removesuffix(UNSURE).casefold()
    return text.endswith(UNSURE) and (bool(SUBMIT.search(action)) or action.startswith(tuple(f"按 {k}" for k in ENTER)))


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
        if line.startswith("输入 ") and "失败" not in line:
            typed = line[3:].removesuffix(UNSURE)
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
    m = QUALIFIED.match(label.strip())
    if not m:
        return
    name, which = m[1].strip(), m[2].strip()
    if name == SPOT_NAME:  # 截图上找到的没字的东西，括号里是方位不是身份：分辨它靠放大看，不靠问
        return
    others = [t for _, t in s.screen if t.strip() != label.strip()
              and (o := QUALIFIED.match(t.strip())) and o[1].strip() == name and o[2].strip() != which]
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
    return len(target) > 30 or bool(DOING.search(target)) or (len(target) >= 8 and target in task)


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


def check_open_failed_before(target: str, s: Situation) -> None:
    """打开过同一个东西、失败了：原样再开一遍还是一样，不让白等。"""
    for line in s.done:
        name, sep, why = line.partition(" 失败：")
        if sep and name.startswith("打开 ") and same_target(name[3:], target):
            raise Rejected(f"「{target}」刚才打开失败了（{why}），再开一遍还是一样。换个明显不同的办法，"
                           "或者用 ask_user 问用户，或者用 fail 说清楚卡在哪")


def check_borrow_allowed(target: str, s: Situation) -> None:
    """借用户开着的窗口动到的是用户自己的东西：用户的话里提到了这个程序，或者这件事里问过用户，才借。"""
    name = target.strip().removesuffix(".app").casefold()
    words = {name, *name.split()} - {""}
    said = " ".join((s.task, *s.steers)).casefold()
    if any(w in said for w in words) or any(ASKED.match(x) for x in s.done):
        return
    raise Rejected("借用户开着的窗口要用户自己说过；没说就 ask_user 问（用他开着的那个，还是不用）")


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
