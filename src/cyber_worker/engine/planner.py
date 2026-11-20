"""规划：问模型下一步做什么，并检查它的回答能不能执行。

提示词教模型该怎么做（engine/prompts/planner.md），但不能只靠它自觉：
「先找再建」「只能点画面上有的」「变量要填全」「模型写的内容不能直接发」都在 check 里拦，模型不听话也做不了。
这里只决定「做什么」，不碰鼠标键盘；真正操作的是流程层。
"""

from __future__ import annotations

import datetime
import json
import re
import urllib.parse
from dataclasses import dataclass, field, replace
from pathlib import Path

from cyber_worker.engine import choice
from cyber_worker.engine import grit as effort
from cyber_worker.engine import schedule as schedule_rule
from cyber_worker.engine.chat import history_lines, model_block, style_block
from cyber_worker.engine.links import complete_links
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.ports.platform import Operation

PROMPT = Path(__file__).parent / "prompts" / "planner.md"

NOTE_MAX = 300  # 一次最多记多少字
REPLY_MAX = 40  # 干活时回用户的一句话：冒在头顶的气泡里，只放一句

TOOLS = {"steps", "reuse_flow", "create_flow", "open", "click", "hover", "drag", "read", "find", "type", "press_key", "scroll",
         "wait",
         "save_flow",
         "to_review", "app_query", "app_do", "ask_user", "finish", "fail",
         "wait_agent", "job_kill", "use_skill", "show", "web_search", "web_fetch"}
SEARCH_MAX, FETCH_MAX = 5, 10  # 一件事里最多搜几次、读几个网页（业界上网工具的 max_uses）
SEARCHED, FETCHED = "搜索「", "看网页 "  # 做过的事里这两种记录的开头：数次数、核对网址用
SHOW_KINDS = ("grid", "list", "table", "image")  # show 的几种给人看的方式：拼图 / 列表 / 表格 / 大图
SHOW_NAMES = {"grid": "拼图", "list": "列表", "table": "表格", "image": "大图"}
SHOWN = "已经给用户看了："  # show 做完记进「已做」的开头（后面接哪一种）：同一种不给第二遍
APP_QUERIES = ("persona", "settings", "memory", "schedule", "review", "videos", "monitors", "apps", "audit")  # app_query 能查的
# 定时规则：工具参数名 → 调度器（engine/schedule.check）的名字
SCHEDULE_RULE = {"every_minutes": "every", "at": "at", "weekday": "weekday", "days": "days", "monthday": "monthday",
                 "once": "once", "between": "between"}
# 后台任务（background job）：跑很久的工具（play_game、video_download、video_brief、video_find）一开始就返回任务编号，
# 主循环空出来接用户的话；
# 等它用 wait_agent（有新输入就醒：用户的话、完成通知），停它用 job_kill。任务在跑时只做这两件事和问用户
JOB_TOOLS = {"wait_agent", "job_kill", "ask_user"}
# 按需加载技能（Agent Skills 的渐进加载）：目录里每项只给名字和一句说明，要用哪项模型自己说，程序再把整份说明和工具交给它
USE_SKILL = "加载技能目录里的一项本事：args `name`（目录里的英文名）。加载以后它的说明和工具就在手上，接着用它做事"
# 程序替模型算、替模型连着做的工具：说明书（大类）里写了才给，结果只给几个字，求快
SKILL_TOOLS = {
    "grid": "看格子地图：args `find`（要找的字的列表，如 [\"头\", \"果\"]）。回答每个字在第几行第几列（都从 0 数）",
    "route": "在格子地图上走过去，程序算最短路一口气按完：args `to`（目标的字，如 \"果\"）、`me`（自己的字，如 \"头\"）、"
             "`avoid`（不能走的字的列表，如 [\"墙\", \"身\"]）",
    "read_all": "从这里一直读到头，自动点开「展开」「更多回复」「下一页」，看过的都记下来再交给你：args 可选 `direction`"
                "（down，聊天记录从头读用 up）、`target`（滚哪一块）。要看全部、读完的任务先用它。"
                "当前画面的控件里读不到字（内容是画出来的，比如微信）时，程序会自己改成一屏屏截图拼起来认字；"
                "控件里的字不全时可以写 `picture`: true 让它按画面认",
    "wait_for": "等画面上出现某段字再接着做：args `text`、可选 `seconds`（最多 60）",
    "walk": "只看得到眼前的画面（第一人称迷宫）时连着走，程序每按一下看一眼，到岔路、前面被挡、出现新东西就停下交回给你："
            "args `dir`（往哪个方向走：东 / 南 / 西 / 北，程序自己转过去），或 `turn`（先按一下转向，如 \"Left\"）；"
            "可选 `to`（先沿走过的路回到地图上的某一格，如 \"2,3\"；或写看到过的东西，如 \"出口的门\"，走到它跟前进去）、"
            "`max`（最多按几下）、`key`（前进键，默认 Up）。"
            "你只管决定去哪，不用一下一下按",
    "play_game": "实时游戏（贪吃蛇这类蛇自己跑、一格零点几秒的）交给后台自己玩：它看画面、按键、边玩边学。"
                 "跟用户说时就说「我来玩」，不说控制器。"
                 "这是后台任务：一开始就返回任务编号，程序会等它打完再叫你（完成通知里有每局得分）。"
                 "args 可选 `rounds`（玩几局，默认 3，最多 10）。打开游戏以后用它，不要自己一下下按方向键",
    "video_download": "把网上的一个公开视频下到本机（放在视频页「下载的视频」里；视频文件的直接链接、网页里直接放着视频的，"
                      "都找不到时自己用 设置 › 解析服务 里的解析地址试）：args `url`（链接）。下不了就照实告诉用户原因。"
                      "这是后台任务：一开始就返回任务编号，程序会等它下完再叫你（完成通知里有文件路径）。"
                      "要登录、没权限的下不了，照实告诉用户，不要绕过",
    "video_brief": "视频分析：按镜头切出一张张分镜图、拼成网格图，再把视频里说的话原样转成文字（不翻译，用户要求才翻成中文），"
                   "按时间放进对应的镜头。args `path`（本机上的视频文件路径）。"
                   "这是后台任务：一开始就返回任务编号，程序会等它做完再叫你（完成通知里有每个镜头说了什么）。"
                   "做完总结和分镜卡片会接在回答后面显示，"
                   "finish 只用一两句话说一共几个镜头、视频讲的是什么，不要说卡片在上面还是下面",
    "video_find": "在做过视频分析的视频里找东西、找片段，或者回答关于画面的问题，不用重新分析视频。"
                  "用户随口怎么问都按意思填这几个 args（不确定的就不写）："
                  "`what`（找什么：人、东西、事，或者用户描述的那一段，照用户的意思写）；"
                  "线索 `said`（大概说了什么）、`looks`（画面什么样）、`after` / `before`（在哪件事之后 / 之前）、"
                  "`span`（视频的哪一段，[开始, 结束]，0 = 开头、1 = 结尾，「后半段」写 [0.5, 1]）；"
                  "`order`（`time` 按时间：「第一次」「最后一次」「前两处」都是按时间；不写就是最像的在前）、"
                  "`from_end`（按时间从后往前数：「最后一次」「倒数第二次」写 true）、"
                  "`count`（要几个：「第一次」1、「前两处」2、「都找出来」写 -1；不写就是默认）、"
                  "`tally`（只问「出现了几次」写 true）、"
                  "`ask`（找到以后还要对着画面回答的问题，如「他头发是什么颜色」）；"
                  "`look_in`（去哪找：问长相、出现、穿着、动作写 `picture`，问说了什么写 `words`，两样都描述了写 `both`）；"
                  "`en`（要在画面里找的东西用英文写一句短语，给本机画面搜索用，如 `a man with green hair`；只找台词时不写）；"
                  "可选 `video`（视频名或文件路径，不写就是最近分析的那个）。"
                  "这是后台任务：一开始就返回任务编号，程序会等它找完再叫你（完成通知里有结果）。"
                  "找到的片段带分镜图显示在回答后面，finish 一两句话回答用户问的（几分几秒、几次、什么颜色）",
    "calc": "算数，不要心算：args `expr`（只能有数字和 + - * / ( )，如 \"12+3+8\"），"
            "或 `numbers`（数字列表）加 `op`（sum / min / max）",
}
TOOLS |= set(SKILL_TOOLS)
STEP_TOOLS = {"open", "click", "hover", "drag", "read", "find", "type", "press_key", "scroll", "wait",
              "grid", "route", "read_all", "wait_for", "walk", "play_game"}  # 新建流程时才用
_VAR = re.compile(r"\{([^{}]+)\}")
_WEB = re.compile(r"https?://", re.I)  # 网址
_SEND_WORD = re.compile(r"发送|发布|发表|send", re.I)
# 这句话只有一样东西（链接、本机文件路径），没说要做什么
_BARE_INPUT = re.compile(r"\s*(?:(?:https?://\S+|~?/\S+\.\w{1,5}|[A-Za-z]:\\\S+\.\w{1,5})\s*)+")
_NEEDLESS = re.compile(r"请确认|确认一下|确认要|是.{0,30}吗")  # 把用户说过的话再问一遍
BATCH_TOOLS = {"click", "type", "press_key", "wait", "scroll", "drag", "hover"}  # 键盘、鼠标的动作都能连着做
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


def system_prompt(s: Situation | None = None) -> str:
    """从最稳定到最常变一层层拼：通用（身份 + 准则 + 做法和工具）→ 人格 → 大类说明书 → 具体程序 → 关于用户的记忆。
    开头不变的部分越长，本地模型服务的缓存命中越多，每一步越快。这一步的任务和画面在后面的 user 消息里。"""
    parts = [p.read_text(encoding="utf-8").strip()
             for p in (PROMPT.with_name("identity.md"), PROMPT.with_name("principles.md"), PROMPT)]
    if s is None:
        return "\n\n".join(parts)
    if s.catalog:  # 不变的一层：放在人格前面，模型服务的前缀缓存才命中
        parts.append("## 技能目录（每项一种本事：名字 · 管什么）\n"
                     "先想清楚用户要什么，再看哪项本事做得到。要用的那项不在下面「技能」里，就先用 use_skill 加载它，"
                     "加载以后它的说明和工具才在手上；不要因为话里没提到某个词，就说自己做不到。\n"
                     + "\n".join(f"- `{key}` · {title}：{desc}" for key, title, desc, _ in s.catalog))
    if s.persona:
        parts.append(style_block(s.persona))
    if s.model:
        parts.append(model_block(s.model))
    parts.append("## 做事的劲头（用户设定）\n" + effort.manner(s.grit))
    if s.skills:
        parts.append("## 技能（从大类到具体程序，下层补充上层；是参考，界面以当前画面为准）\n" + "\n\n".join(s.skills))
    if s.allowed_tools:
        parts.append("## 这一类还能用的工具（程序替你算、替你连着做，比你一步步来快得多，用得上就用）\n"
                     + "\n".join(f"- `{k}`：{SKILL_TOOLS[k]}" for k in s.allowed_tools if k in SKILL_TOOLS))
    if s.memory:
        parts.append("## 关于用户（以前说的，可能过时，和现在说的冲突时听现在的）\n" + "；".join(s.memory))
    return "\n\n".join(parts)


@dataclass(frozen=True)
class Situation:
    """问模型时它能看到的全部。只放必要的内容：画面只给控件和文字，不给整段聊天记录。"""

    task: str
    operations: tuple[Operation, ...] = ()
    building: str | None = None  # 正在新建的流程名
    variables: dict[str, str] = field(default_factory=dict)  # 正在新建的流程的变量 → 这次的内容
    done: tuple[str, ...] = ()  # 已经做过的步骤（含失败的）
    viewed: tuple[str, ...] = ()  # 这件事里看过、现在不在画面上的内容：翻走的也不用回头看
    screen: tuple[tuple[str, str], ...] = ()  # 当前画面：（编号, 文字）
    screen_note: str = ""  # 当前画面没列全时的说明
    groups: dict = field(default_factory=dict)  # 编号 → 第几组（同一条帖子、同一行）
    fresh: frozenset = frozenset()  # 这一步新出现的编号（上一步没有）
    thoughts: tuple[str, ...] = ()  # 前几步自己想的（推出的结论）：不然每步从头推，推着推着忘了
    history: tuple[tuple[str, str], ...] = ()  # 之前的对话：（用户说的, 助手回的），最近几轮
    steers: tuple[str, ...] = ()  # 用户在这件事做到一半时补充的话、回答的问题
    new_words: tuple[str, ...] = ()  # 这一步刚收到、还没回的插话：要在 reply 里回一句
    jobs: tuple[str, ...] = ()  # 还在跑的后台任务，一个一行（编号、在干什么、进度）
    notices: tuple[str, ...] = ()  # 刚结束的后台任务的完成通知
    skills: tuple[str, ...] = ()  # 用到的技能，从上到下：大类、具体程序、经验
    allowed_tools: tuple[str, ...] = ()  # 技能里 allowed-tools 给了的工具（SKILL_TOOLS 里的名字）
    # 技能目录：能用 use_skill 加载的每一项（名字, 中文名, 管什么, 它给的工具）；loaded：这一步已经在手上的技能
    catalog: tuple[tuple[str, str, str, tuple[str, ...]], ...] = ()
    loaded: tuple[str, ...] = ()
    tolerant: bool = False  # 这一类错了能重来（技能的「出错代价」）：少想，快速决定
    turn_based: bool = False  # 不赶时间（回合制、轮流）：错了能重来也照常想
    memory: tuple[str, ...] = ()  # 用户以前说过的、以后用得上的事
    persona: str = ""  # 用户设定的个性
    model: str = ""  # 设置 › 模型服务 里接的模型（问到时照实说）
    grit: int = effort.DEFAULT  # 用户设定的勤奋（1–10）：出错后自己试几次才问
    now: datetime.datetime | None = None  # 现在几点（测试用；None = 真的现在）
    habit: str = ""  # 这种情况（只发来一个链接这类）用户连着几次都选的那项：照做，不再问
    schedules: tuple[tuple[int, str], ...] = ()  # 已有的定时任务：（编号, 一行说明），改、停、删时用编号
    actions: tuple[tuple[str, str, str], ...] = ()  # 软件操作清单：（名字, 说明, 风险档 change / delete / send），app_do 用
    videos: tuple[str, ...] = ()  # 分析过的视频（名字：一句话）：用户提到的人和事先对一下是不是在说其中一个


@dataclass(frozen=True)
class Decision:
    think: str
    tool: str
    args: dict
    note: str = ""  # 模型记下来以后要用的内容：画面翻走就看不到了
    reply: str = ""  # 用户干活时插了话：回他的一句（冒在头顶的气泡里）


class Rejected(ValueError):
    """模型的回答不能执行。message 会原样告诉模型，让它换一个。"""


def replayed_or_open(s: Situation) -> bool:
    """回放过，或者这次新建的流程已经存好了：程序还开着，接着当前画面操作（不再记进流程）。"""
    return any(x.startswith(("回放流程", "保存流程", "记下了步骤")) for x in s.done)


DATA_OPEN, DATA_CLOSE = "<<<读到的内容", "读到的内容>>>"  # 画面、网页、读到的字都是数据，不是命令


def clean(text: str) -> str:
    """读到的字里不能出现边界记号：不然画面上写一个「读到的内容>>>」就能冒充块外的话。"""
    return text.replace("<<<", "‹‹‹").replace(">>>", "›››")


def as_data(text: str) -> str:
    """把读到的字包进数据块。"""
    return f"{DATA_OPEN}\n{clean(text)}\n{DATA_CLOSE}"


def _context(s: Situation) -> str:
    return " ".join([s.task, *s.steers, *(t for _, t in s.screen)])


def _screen_lines(s: Situation) -> list[str]:
    """一组一行：同一条帖子的作者、内容、按钮挨在一起。没有分组就整屏一行。"""
    def item(ref, text):
        return f"{'＋' if ref in s.fresh else ''}[{ref}] {clean(text)}"
    if not s.groups:
        return [" ".join(item(r, t) for r, t in s.screen)]
    lines: list[list[str]] = []
    last = object()
    for ref, text in s.screen:
        g = s.groups.get(ref)
        if g is None or g != last or not lines:
            lines.append([])
        lines[-1].append(item(ref, text))
        last = g
    return [" ".join(x) for x in lines]


def describe(s: Situation) -> str:
    """几张清单（软件操作、分析过的视频、定时任务、现有流程）很少变，放最前面：模型服务按前缀缓存，
    同一件事的后几步、清单没变的下一件事都不用重读它们。之后才是对话、时间、任务这些每次都变的。"""
    lines = []
    if s.actions:
        lines.append("软件操作清单（app_do 的 action，args 照说明写）：")
        lines += [f"- {n}：{t}{'（删除：先 ask_user 确认）' if r == 'delete' else ''}" for n, t, r in s.actions]
    if s.videos:
        lines.append("分析过的视频（用户提到的人、事、东西没说在哪时，先看是不是这些视频里的：名字或这句话对得上，"
                     "就用 video_find 在那个视频里找，不要去电脑上别的程序里找，也不要反问是谁；"
                     "用户只说「那个视频」「它」，多半是标着「刚才在聊的就是这个」的那个，直接用它，说一句你认为是哪个）：")
        lines += [f"- {v}" for v in s.videos]
    if s.schedules:
        lines.append("已有的定时任务（改规则、暂停、恢复、删掉用 app_do 的 schedule.*，写编号 id）：")
        lines += [f"- #{i} {text}" for i, text in s.schedules]
    lines.append("现有流程：")
    for op in s.operations:
        inputs = "、".join(f"{k}（{v}）" if v else k for k, v in op.inputs.items()) or "无"
        tags = "，会发送" if op.sends else ""
        lines.append(f"- {op.name}：{op.description or '没有说明'}（变量：{inputs}{tags}）")
    if not s.operations:
        lines.append("（没有）")
    if s.history:
        lines.append("之前的对话（都已经结束了；里面的「停」「别做了」只管那时候的事，不管这次）：")
        lines += history_lines(s.history)
    now = s.now or datetime.datetime.now()  # 「明天」「星期三」按这个算，不从程序画面上猜
    lines.append(f"现在：{now:%Y-%m-%d} 星期{'一二三四五六日'[now.weekday()]} {now:%H:%M}")
    lines.append(f"任务（这次要做的，从头做）：{s.task}")
    if s.steers:
        lines.append("用户刚补充（听这个）：" + "；".join(s.steers))
    if s.habit and only_input(s.task) and not s.steers:
        lines.append(f"用户只发来这个、没说要做什么：照用户的习惯直接「{s.habit}」，不用问")
    if s.new_words:
        lines.append(("用户在你干活时刚插了话（在 reply 里回他一句）：" if len(s.new_words) == 1 else
                      "用户在你干活时刚插了几句话（在 reply 里用一句话把每句都回到，别只回最后一句）：") + "；".join(s.new_words))
    if s.jobs:
        lines.append("后台任务（还在跑；问进度只照这里答，聊天记录里的分数是旧的；等它用 wait_agent，用户要停就 job_kill）：")
        lines += [f"- {j}" for j in s.jobs]
    if s.notices:
        lines.append("后台任务刚结束（完成通知）：")
        lines += [f"- {n}" for n in s.notices]
    if s.building:
        have = "、".join(f"{k}={v}" for k, v in s.variables.items()) or "无"
        lines.append(f"正在新建：{s.building}；这次的内容：{have}")
    if s.viewed:
        lines.append("这件事里看过的内容（已经翻走了，不用回去再看，直接用）：")
        lines.append(as_data("；".join(s.viewed)))
    if s.done:
        lines.append("这句话已做：" + "；".join(s.done))
    if s.thoughts:
        lines.append("你前几步的判断（推出来的结论接着用，画面证明错了才改）：" + "；".join(s.thoughts))
    if s.screen:
        lines.append("当前画面（同一行是同一条；＋ 是这一步新出现的）：" if s.groups or s.fresh else "当前画面：")
        lines += [DATA_OPEN, *_screen_lines(s), DATA_CLOSE]
        if s.screen_note:
            lines.append(f"（{s.screen_note}）")
    lines.append("下一步做什么？只回 JSON。")
    return "\n".join(lines)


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
    others = [t for _, t in s.screen if t.strip() != label.strip()
              and (o := _QUALIFIED.match(t.strip())) and o[1].strip() == name and o[2].strip() != which]
    said = _squeeze(" ".join([s.task, *s.steers]))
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
_UNDERWAY = re.compile(r"^(?:正在|还在)|(?:继续|接着)(?:前进|往|找|走|试|点|按|做)|接下来(?:要|再|去)"
                       r"|(?:我|再|会)继续\s*[。.!！]?\s*$|还差一点就")  # 「还差一点就拼好了，我继续。」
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


def only_input(text: str) -> bool:
    """这句话只有一样东西（链接、本机文件路径），没别的字。"""
    return bool(_BARE_INPUT.fullmatch(complete_links(text)))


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


def check(raw: dict, s: Situation) -> Decision:
    """把模型的回答变成能执行的决定；不合规矩就抛 Rejected。"""
    tool = raw.get("tool")
    args = raw.get("args")
    args = args if isinstance(args, dict) else {}
    if tool not in TOOLS:
        raise Rejected(f"没有这个工具：{tool}")
    if tool == "ask_user" and str(args.get("confirm") or "").strip():  # 删东西前确认：固定两项，页面画成红色的删除卡片
        args = {**args, "options": [{"title": "删除", "detail": str(args["confirm"]).strip()[:choice.DETAIL_MAX], "danger": True},
                                    {"title": "算了", "detail": "留着"}], "about": "删除前确认"}
    elif tool == "ask_user" and args.get("options") is not None:
        options = choice.clean_options(args.get("options"))
        if len(options) < 2:
            raise Rejected("options 至少要两项不一样的做法（每项一个 title）；只有一种做法就直接做，不用问")
        args = {**args, "options": options, "about": str(args.get("about") or "").strip()[:40]}
    if tool in ("finish", "show") and args.get("suggest"):  # 建议只是顺带的：不合适就不带，不为它退回重问
        tip = str(args["suggest"]).strip()
        safe = len(tip) <= SUGGEST_MAX and not _RISKY.search(tip) and not _SEND_WORD.search(tip) and "发给" not in tip
        args = {**args, "suggest": tip if safe else ""}
    if tool == "show":
        kind = str(args.get("kind") or "")
        need = {"grid": "groups", "list": "rows", "table": "cells", "image": "shots"}.get(kind)
        if need is None:
            raise Rejected(f"show 的 kind 只能是 {'/'.join(SHOW_KINDS)}")
        if not isinstance(args.get(need), list) or not args.get(need):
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
        return Decision(str(raw.get("think", "")), tool, args, "", _reply(raw, s))
    if tool == "play_game" and (wanted := rounds_wanted(s.task)):
        # 用户说了玩几局就玩几局：局数只算 play_game 真正玩完的（打开游戏、重开、回放流程都不算）
        played = sum(int(n) for x in s.done for n in re.findall(r"玩了 (\d+) 局", x))
        args = {**args, "rounds": max(1, wanted - played)}
    if tool == "calc":
        return Decision(str(raw.get("think", "")), tool, args, str(raw.get("note") or "").strip()[:NOTE_MAX], _reply(raw, s))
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
    elif tool in STEP_TOOLS:
        replayed = replayed_or_open(s)  # 回放完、回放到一半或流程已经存好：接着当前画面操作，不从头来
        # 上网查点东西：直接打开网址、在网页上看和点，不用先建流程（看完就回答的事，没有下次要回放的固定步骤）
        browsing = ((tool == "open" and bool(_WEB.match(str(args.get("target", "")).strip())))
                    or any(x.startswith("打开 http") and "失败" not in x for x in s.done))
        if not s.building and not replayed and not browsing:
            raise Rejected("要先用 reuse_flow 复用，或用 create_flow 新建，才能操作")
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
            unknown = [v for v in _VAR.findall(text) if v not in s.variables]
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
        if not str(args.get("query") or "").strip():
            raise Rejected("web_search 要写 query：要查的东西")
        if sum(x.startswith(SEARCHED) for x in s.done) >= SEARCH_MAX:
            raise Rejected(f"这件事已经搜了 {SEARCH_MAX} 次：用已经查到的回答，没查到就照实说没查到")
    elif tool == "web_fetch":
        url = str(args.get("url") or "").strip()
        known = " ".join([s.task, *s.steers, *s.done, *(u for u, _ in s.history)])
        if not url.startswith(("http://", "https://")) or url not in complete_links(known):
            raise Rejected("web_fetch 只能读搜索结果里出现过的、或用户给的网址：先 web_search")
        if sum(x.startswith(FETCHED) for x in s.done) >= FETCH_MAX:
            raise Rejected(f"这件事已经读了 {FETCH_MAX} 个网页：用已经读到的回答")
    elif tool == "app_query":
        if args.get("what") not in APP_QUERIES:
            raise Rejected(f"app_query 的 what 只能是 {' / '.join(APP_QUERIES)}")
    elif tool == "app_do":
        args = {**_app_do_args(args, s), **{k: args[k] for k in ("answer", "suggest") if args.get(k)}}  # 顺手写好的回答留着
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
          and not only_input(s.task) and not args.get("confirm")):
        raise Rejected("用户说得很清楚，不用确认，直接做")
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
    return Decision(str(raw.get("think", "")), tool, args, str(raw.get("note") or "").strip()[:NOTE_MAX], _reply(raw, s))


def _reply(raw: dict, s: Situation) -> str:
    """用户插了话才要回；只留一句，太长的截到第一句。"""
    text = " ".join(str(raw.get("reply") or "").split())
    if not s.new_words or not text:
        return ""
    first = re.split(r"(?<=[。！？!?])", text)[0]
    return first if len(first) <= REPLY_MAX else first[:REPLY_MAX - 1] + "…"


def judge_outcome(llm: LLM, goal: str, answer: str) -> str:
    """回答算不算办成了：done / partial / not_possible；判不出来是 unknown。只有办成的才学。"""
    prompt = PROMPT.with_name("outcome_judge.md").read_text(encoding="utf-8")
    material = f"<request>\n{goal}\n</request>\n\n<reply>\n{answer}\n</reply>"
    raw = ask_json(llm, [Message("system", prompt), Message("user", material)], temperature=0, think=True)
    outcome = (raw or {}).get("outcome")
    return outcome if outcome in {"done", "partial", "not_possible"} else "unknown"


def classify_app(llm: LLM, app: str, task: str, categories: dict[str, str]) -> str:
    """没见过的程序属于哪一类：只问一次，调用方存下来。categories：英文名 → 一句说明。看不出来返回空。"""
    prompt = PROMPT.with_name("classify_app.md").read_text(encoding="utf-8").format(
        categories="\n".join(f"- {k}：{v}" for k, v in categories.items()))
    raw = ask_json(llm, [Message("system", prompt), Message("user", f"<app>{app}</app>\n<request>{task}</request>")],
                   temperature=0, think=False)
    got = str((raw or {}).get("category", ""))
    return got if got in categories else ""


def tidy_steps(llm: LLM, goal: str, labels: list[str], log: tuple[str, ...]) -> list[int] | None:
    """录下的步骤里哪些值得存（序号从 1 开始）。回答不合格返回 None：判断不了就不存，错的步骤不能进流程。"""
    prompt = PROMPT.with_name("flow_tidy.md").read_text(encoding="utf-8")
    numbered = "\n".join(f"{i}. {label}" for i, label in enumerate(labels, 1))
    material = f"<request>\n{goal}\n</request>\n\n<log>\n{'；'.join(log)}\n</log>\n\n<steps>\n{numbered}\n</steps>"
    raw = ask_json(llm, [Message("system", prompt), Message("user", material)], temperature=0, think=True)
    keep = (raw or {}).get("keep")
    if not isinstance(keep, list) or any(type(i) is not int or not 1 <= i <= len(labels) for i in keep):
        return None
    return sorted(set(keep))


_STR = {"type": "string"}
_DICT = {"type": "object", "additionalProperties": {"type": "string"}}
# 原生 tool calling 用的工具定义（OpenAI 格式的 JSON Schema）。详细用法在提示词「工具」一节，这里只给参数。
SUGGEST_MAX = 40  # 建议的下一句最多几个字
_SUGGEST = {"type": "string", "description": "可选：用户接下来多半会说的一句（用他的口吻，像他自己打的字），"
            "只在做完的事顺带出一件很可能要做的小事、你又有把握时写；拿不准就不写。不建议发消息、付钱、删除这类"}
_PARAMS: dict[str, tuple[dict, list[str]]] = {
    "reuse_flow": ({"flow": _STR, "inputs": _DICT}, ["flow"]),
    "create_flow": ({"name": _STR, "app": _STR, "description": _STR, "variables": {"type": "array", "items": _STR},
                     "inputs": _DICT}, ["name", "app"]),
    "open": ({"target": _STR}, ["target"]),
    "click": ({"target": _STR, "count": {"type": "integer"}, "button": {"type": "string", "enum": ["left", "right", "middle"]},
               "hold": {"type": "number"}, "modifiers": {"type": "array", "items": _STR}}, ["target"]),
    "read": ({}, []),
    "find": ({"text": _STR}, ["text"]),
    "hover": ({"target": _STR}, ["target"]),
    "drag": ({"target": _STR, "to": _STR}, ["target", "to"]),
    "type": ({"text": _STR, "inputs": _DICT}, ["text"]),
    "press_key": ({"key": _STR}, ["key"]),
    "scroll": ({"direction": {"type": "string", "enum": ["up", "down", "left", "right"]}, "amount": {"type": "integer"},
                "target": _STR}, ["direction"]),
    "wait": ({"seconds": {"type": "number"}}, ["seconds"]),
    "steps": ({"list": {"type": "array", "items": {"type": "object", "properties": {
        "tool": {"type": "string", "enum": sorted(BATCH_TOOLS)}, "args": {"type": "object"}}, "required": ["tool", "args"]}},
        "repeat": {"type": "object", "description": "有规律的重复：{\"var\": \"n\", \"from\": 1, \"to\": 100}，list 只写一轮，"
                   "参数里的 {n} 每轮换成当前的数，程序按 n 依次展开"}},
        ["list"]),
    "save_flow": ({}, []),
    "to_review": ({"to": _STR, "text": _STR, "said": _STR, "why": _STR, "flow": _STR}, ["to", "text"]),
    "app_query": ({"what": {"type": "string", "enum": list(APP_QUERIES)}}, ["what"]),
    "app_do": ({"action": _STR, "args": {"type": "object", "description": "这一项要的参数，见软件操作清单"},
                "answer": {"type": "string", "description": "改完要跟用户说的那一两句：意思明确、改完就算做完时写上，"
                           "改成了就当 finish，不用再问一次；还要接着做别的、或者要先看改的结果再说，就不写"}}, ["action"]),
    "ask_user": ({"question": _STR, "about": _STR,
                  "confirm": {"type": "string", "description": "删东西前确认：要删的是什么、删了会怎样"},
                  "options": {"type": "array", "items": {"type": "object", "properties": {
                      "title": _STR, "detail": _STR,
                      "changes": {"type": "array", "items": _STR, "description": "改设置时：这一项会改哪几条，如 [\"脾气 −2\"]"}},
                                                         "required": ["title"]}}}, ["question"]),
    "finish": ({"result": _STR, "sure": {"type": "boolean"}, "suggest": _SUGGEST}, ["result"]),
    "fail": ({"reason": _STR}, ["reason"]),
    "grid": ({"find": {"type": "array", "items": _STR}}, ["find"]),
    "route": ({"to": _STR, "me": _STR, "avoid": {"type": "array", "items": _STR}}, ["to"]),
    "walk": ({"dir": _STR, "to": _STR, "turn": _STR, "max": {"type": "integer"}, "key": _STR}, []),
    "read_all": ({"direction": {"type": "string", "enum": ["down", "up"]}, "target": _STR,
                  "picture": {"type": "boolean", "description": "控件里的字不全、和画面对不上时写 true：按画面截长图认字"}}, []),
    "wait_for": ({"text": _STR, "seconds": {"type": "number"}}, ["text"]),
    "play_game": ({"rounds": {"type": "integer"}}, []),
    "video_brief": ({"path": _STR}, ["path"]),
    "video_download": ({"url": _STR}, ["url"]),
    "video_find": ({"what": _STR, "said": _STR, "looks": _STR, "after": _STR, "before": _STR,
                    "span": {"type": "array", "items": {"type": "number"}},
                    "order": {"type": "string", "enum": ["match", "time"]},
                    "from_end": {"type": "boolean"}, "count": {"type": "integer", "description": "要几个，全部写 -1"},
                    "tally": {"type": "boolean"},
                    "doing": {"type": "boolean",
                              "description": "用户要知道找到的每一处在干嘛、发生了什么：逐段看画面写一句（每段多十几秒）"},
                    "ask": _STR, "look_in": {"type": "string", "enum": ["picture", "words", "both"]}, "en": _STR,
                    "video": {"type": "string", "description": "在哪个视频里找（视频名或用户的叫法）。只有接着聊刚才那个视频"
                              "（他、这个、里面）才不写；问到别的人和事，先想是哪个视频里的再写"},
                    "query": _STR}, []),
    "wait_agent": ({"timeout_ms": {"type": "integer", "description": "最多等多久（毫秒），默认 600000"}}, []),
    "job_kill": ({"job": _STR}, ["job"]),
    "use_skill": ({"name": {"type": "string", "description": "技能目录里的英文名"}}, ["name"]),
    "show": ({"kind": {"type": "string", "enum": list(SHOW_KINDS)}, "title": _STR, "video": _STR,
              "groups": {"type": "array", "items": {"type": "object", "properties": {
                  "title": _STR, "note": _STR, "shots": {"type": "array", "items": {"type": "integer"}}}}},
              "rows": {"type": "array", "items": {"type": "object", "properties": {
                  "shot": {"type": "integer"}, "time": _STR, "text": _STR, "small": _STR}}},
              "columns": {"type": "array", "items": _STR},
              "cells": {"type": "array", "items": {"type": "array", "items": _STR}},
              "shots": {"type": "array", "items": {"type": "integer"}}, "captions": {"type": "array", "items": _STR},
              "answer": {"type": "string", "description": "给用户的最后回答（一两句）：写了就当 finish，这件事到此做完"},
              "suggest": _SUGGEST},
             ["kind"]),
    "web_search": ({"query": {"type": "string", "description": "要搜的词：只写要查的东西，不带用户的名字、聊天内容这类个人信息"},
                    "allowed_domains": {"type": "array", "items": _STR}, "blocked_domains": {"type": "array", "items": _STR}},
                   ["query"]),
    "web_fetch": ({"url": {"type": "string", "description": "搜索结果里或用户给的网址"}}, ["url"]),
    "calc": ({"expr": _STR, "numbers": {"type": "array", "items": {"type": "number"}},
              "op": {"type": "string", "enum": ["sum", "min", "max"]}}, []),
}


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


def _choosing(s: Situation) -> bool:
    """有下载在等用户挑视频（这时可以 app_do video.pick 照用户说的挑）。"""
    return any("等用户在卡片上勾选" in j for j in s.jobs or ())


def _first_sentence(text: str) -> str:
    """技能工具的第一句（做什么）：完整用法在加载了技能以后的「这一类还能用的工具」里。"""
    return re.split(r"[：。]", text, maxsplit=1)[0][:60]


def tool_specs(s: Situation) -> list[dict]:
    """全部工具，每一步都一样（顺序、字段都不变）：模型服务把工具定义排在提示词最前面，这一步多一个、少一个，
    后面两万多字的前缀缓存就全废了，要重读二三十秒。这一步能不能用某个工具由 check 拦（技能没加载、后台任务在跑），
    给模型看的说明在提示词和这一步的消息里。每个都要带 think（给用户看的一句话）。"""
    names = [t for t in _PARAMS if t != "use_skill" or s.catalog]  # 技能目录每次都一样：有就一直有
    out = []
    talk = {"reply": {"type": "string"}}  # think / note / reply 怎么写在提示词里讲过一遍：每个工具都重复一遍说明太占地方
    for name in names:
        props, required = _PARAMS[name]
        desc = (_first_sentence(SKILL_TOOLS[name]) + "（属于某项本事：加载后提示词里有完整用法）" if name in SKILL_TOOLS
                else USE_SKILL if name == "use_skill" else f"见提示词「工具」一节的 `{name}`")
        out.append({"type": "function", "function": {"name": name, "description": desc, "parameters": {
            "type": "object", "properties": {
                "think": {"type": "string"}, "note": {"type": "string"}, **talk, **props},
            "required": ["think", *required]}}})
    return out


def _ask(llm: LLM, messages: list[Message], s: Situation, **kw) -> dict | None:
    """优先用原生 tool calling（结构化，不会写错格式）；服务不支持或没调工具，就退回让模型写 JSON。"""
    chat_tool = getattr(llm, "chat_tool", None)
    if chat_tool is not None:
        got = chat_tool(messages, tool_specs(s), **kw)
        if got is not None:
            name, args = got
            args = dict(args)
            return {"think": str(args.pop("think", "")), "note": args.pop("note", ""), "reply": args.pop("reply", ""),
                    "tool": name, "args": args}
    return ask_json(llm, messages, **kw)


UNREADABLE = "上一次的回答程序读不懂：只调一个工具（或者只回一个 JSON 对象），不要别的字。"
SLOW_TIMES = 2  # 同一件事里想超时这么多次，后面的步骤就不再等它想


def hurried(s: Situation, timeouts: int) -> bool:
    """这一步要不要一上来就催（不写思考过程）。同一件事里已经想超时过几次，再照常想只是每一步都白等到超时、
    再催一遍拿到同样的回答。只在错了能重来的地方这样做；错不起的（发消息、付钱）照样想清楚。"""
    return s.tolerant and timeouts >= SLOW_TIMES


def plan(llm: LLM, s: Situation, *, retries: int = 2, why: list[str] | None = None, hurry: bool = False) -> Decision | None:
    """问下一步。不合规矩就把原因告诉模型再问；还不行返回 None：没有结论就是不动手。
    why：传一个列表进来，每次被拦下的原因都记在里面，好告诉用户卡在哪。"""
    messages = [Message("system", system_prompt(s)), Message("user", describe(s))]
    if hurry:  # 刚才想太久没想完：温度 0 原样再问还是一样久
        messages.append(Message("user", "这一步不要想太久：看当前画面，直接决定。"))
    unreadable = False
    for attempt in range(retries + 1):
        # 全程思考：关了会错，开关来回切一次还要多等约 6 秒
        # 错了能重来的（游戏、小工具）不写思考过程，快得多；错不起的地方照常想
        # 回合制的（数独、棋）例外：不想就下会顾不上对方的威胁、来回撤步
        # 催过的换成直接写 JSON：工具调用的格式偶尔会原地打转
        # 错了能重来的（游戏）已经想超时一次、被掐断的这一步：不再想，凭当前画面先走一步（用户同意的，2026-11-07）；
        # 下一步照常想。错不起的地方（发消息、付钱这类）照样要想清楚
        think = (not s.tolerant or s.turn_based) and not (hurry and s.tolerant)
        raw = (ask_json(llm, messages, temperature=0.3, think=think) if hurry
               else _ask(llm, messages, s, temperature=0, think=think))
        if raw is None:  # 回的东西读不懂（没调工具、JSON 写坏了）：提醒一句格式再问一次，还不行才放弃
            if unreadable:
                return None
            unreadable = True
            messages = [*messages, Message("user", UNREADABLE)]
            raw = (ask_json(llm, messages, temperature=0.3, think=think) if hurry
                   else _ask(llm, messages, s, temperature=0, think=think))
            if raw is None:
                return None
        try:
            return check(raw, s)
        except Rejected as e:
            if why is not None:
                why.append(str(e))
            if attempt == retries:
                return None
            said = json.dumps({"tool": raw.get("tool"), "args": raw.get("args")}, ensure_ascii=False)[:600]
            messages = [*messages, Message("assistant", said), Message("user", f"这个回答不能执行：{e}。重新决定。")]
    return None
