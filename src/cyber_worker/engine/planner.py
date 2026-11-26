"""规划：问模型下一步做什么，并检查它的回答能不能执行。

提示词教模型该怎么做（engine/prompts/planner.md），但不能只靠它自觉：
「先找再建」「只能点画面上有的」「变量要填全」「模型写的内容不能直接发」都在 check 里拦，模型不听话也做不了。
这里只决定「做什么」，不碰鼠标键盘；真正操作的是流程层。
"""

from __future__ import annotations

import datetime
import functools
import json
import re
import urllib.parse
from dataclasses import dataclass, field, replace
from pathlib import Path

from cyber_worker.engine import choice
from cyber_worker.engine import grit as effort
from cyber_worker.engine import schedule as schedule_rule
from cyber_worker.engine.chat import history_lines, model_block, now_line, safe_suggest, style_block, unescape_breaks
from cyber_worker.engine.links import complete_links, find_links
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.ports.platform import Operation

PROMPT = Path(__file__).parent / "prompts" / "planner.md"

NOTE_MAX = 300  # 一次最多记多少字
REPLY_MAX = 40  # 干活时回用户的一句话：冒在头顶的气泡里，只放一句
GOAL_MAX = 28  # 任务目标（录像、直播左上角的卡片）一句话最多几个字
NAME_MAX = 8  # 字幕上这一步的短名字最多几个字
_NAME = {"type": "string", "description": f"字幕上这一步写的短名字：几个字说是画面上哪一块（≤{NAME_MAX} 字），"
                                          "按这一步现说，不抄 ask / look 那一长句"}


def step_name(args: dict) -> str:
    """模型给这一步的短名字（放大看「哪一块」、找「什么」）：去掉引号和结尾标点，太长截断；没给是空。"""
    text = " ".join(str(args.get("name") or "").split()).strip("「」“”\"'《》，,。.；;、：:！!？? ")
    return text[:NAME_MAX]


CARD_FIELDS = ("goal", "parts", "part_done", "strategy")  # 每个工具都能带、写到卡片上的字段
STRATEGY_MAX = 12  # 策略名最多几个字（模型报的办法名，卡片上悬停看得到）
PARTS_MAX = 4  # 用户一句话里给了几件事：卡片上最多列几件

# 业界通用的操作（Playwright / browser-use 同名）：导航、标签页、下拉框、按住键、剪贴板、等待、读到头
GENERAL_TOOLS = {"go_back", "go_forward", "reload", "list_tabs", "switch_tab", "close_tab", "get_dropdown_options",
                 "select_option", "hold_key", "read_clipboard", "write_clipboard", "wait_for", "read_all", "extract",
                 "download_file"}
TOOLS = {"steps", "reuse_flow", "create_flow", "open", "click", "hover", "drag",
         "stroke", "read", "find", "type", "press_key", "scroll",
         "wait", *GENERAL_TOOLS,
         "save_flow",
         "to_review", "app_query", "app_do", "ask_user", "finish", "fail",
         "wait_agent", "job_kill", "use_skill", "show", "web_search", "web_fetch", "web_list", "zoom", "click_look",
         "drag_look"}
ZOOM_MAX = 8  # 一件事里最多放大看几次
ZOOMED = "放大看「"  # 做过的事里放大看的记录开头：数次数
QUERIES_MAX = 3  # 一次 web_search 最多带几种搜法（同时搜，合成一份结果）
SEARCH_MAX, FETCH_MAX = 5, 10  # 一件事里最多搜几次、读几个网页（业界上网工具的 max_uses）
SEARCHED, FETCHED = "搜索「", "看网页 "  # 做过的事里这两种记录的开头：数次数、核对网址用
LIST_MAX, LIST_PAGES = 10, 10  # 一件事里最多抓几次列表、一次直接抓（交给模型看）最多几页
LIST_ALL = 2000  # 页数多的转成后台任务（抓完存成表格），最多这么多页；pages 写 -1 = 抓到最后一页
LISTED = "抓列表 "  # 做过的事里抓列表的记录开头
VIDEO_FIELDS = ("name", "summary", "length")  # 列下载的视频时每条可带的几样：名字 / 简介 / 时长
LIST_LAYOUTS = choice.PREVIEWS  # 同一批条目的排法，模型按内容自己挑：一行一条 / 大图卡片 / 表格
SHOW_KINDS = ("grid", "list", "table", "image")  # show 的几种给人看的方式：拼图 / 列表 / 表格 / 大图
SHOW_NAMES = {"grid": "拼图", "list": "列表", "table": "表格", "image": "大图"}
SHOWN = "已经给用户看了："  # show 做完记进「已做」的开头（后面接哪一种）：同一种不给第二遍
APP_QUERIES = ("persona", "settings", "memory", "schedule", "review", "videos", "monitors", "apps", "audit")  # app_query 能查的
# 定时规则：工具参数名 → 调度器（engine/schedule.check）的名字
SCHEDULE_RULE = {"every_minutes": "every", "at": "at", "weekday": "weekday", "days": "days", "monthday": "monthday",
                 "once": "once", "between": "between"}
# 后台任务（background job）：跑很久的工具（play_game、video_download、video_brief、video_edit、video_find）一开始就返回任务编号，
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
                      "这件事里一次下好几个、是同一部剧 / 同一个系列的，每个都带同一个 `series`（剧名，不带「第几集」）"
                      "和各自的 `episode`（第几集，数字）：放进一个剧集文件夹；只下一个、或者几个不相干的，不写"
                      "这是后台任务：一开始就返回任务编号，程序会等它下完再叫你（完成通知里有文件路径）。"
                      "要登录、没权限的下不了，照实告诉用户，不要绕过",
    "video_brief": "视频分析：按镜头切出一张张分镜图、拼成网格图，再把视频里说的话原样转成文字（不翻译，用户要求才翻成中文），"
                   "按时间放进对应的镜头。args `path`（本机上的视频文件路径）。"
                   "这是后台任务：一开始就返回任务编号，程序会等它做完再叫你（完成通知里有每个镜头说了什么）。"
                   "做完总结和分镜卡片会接在回答后面显示，"
                   "finish 只用一两句话说一共几个镜头、视频讲的是什么，不要说卡片在上面还是下面",
    "video_edit": "自动剪辑：把视频里多余的部分去掉，自然为主——说话中间的长停顿缩短，卡壳的「嗯、呃」、"
                  "说错了马上重说的半句删掉，录屏里很久没变化的地方快进。剪好的另存进视频页「剪好的视频」，原片不动。"
                  "句中的「啊」、结巴不剪（和前后的字连着念，切不干净，剪坏了还不如不剪）。"
                  "args `path`（本机上的视频文件路径；网上的先用 video_download 下下来）。"
                  "用户说剪一下、剪短、精剪、去掉停顿 / 口头禅 / 废话时用。"
                  "这是后台任务：一开始就返回任务编号，程序会等它做完再叫你（完成通知里有剪了多少、剪了什么）。"
                  "做完结果卡片会接在回答前面显示，finish 只用一两句话说剪好了、主要剪了什么，不要说卡片在上面还是下面",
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
STEP_TOOLS = {"open", "click", "hover", "drag", "stroke", "read", "find", "type", "press_key", "scroll", "wait",
              "grid", "route", "read_all", "wait_for", "walk", "play_game",
              "go_back", "go_forward", "reload", "list_tabs", "switch_tab", "close_tab",
              "get_dropdown_options", "select_option", "hold_key", "extract"}  # 新建流程时才用
_VAR = re.compile(r"\{([^{}]+)\}")
SECRET_KINDS = choice.SECRET_KINDS
SECRET_NAME = re.compile(r"\{((?:账号|密码|验证码)\d+)\}")  # 代号 {密码1}：真值只在打字那一下换进去
_WEB = re.compile(r"https?://", re.I)  # 网址
_SEND_WORD = re.compile(r"发送|发布|发表|send", re.I)
# 这句话只有一样东西（链接、本机文件路径），没说要做什么
_BARE_INPUT = re.compile(r"\s*(?:(?:https?://\S+|~?/\S+\.\w{1,5}|[A-Za-z]:\\\S+\.\w{1,5})\s*)+")
_CLAIMED = re.compile(r"(?:删除?|删掉|发送?|发出去|改|存|下载|挪进)(?:好|掉|完)?了")  # 回答里说「删了 / 改好了 / 发了」
APP_DO_MORE = 30  # app_do 一次最多连着做几项
_WHICH = re.compile(r"哪(?:个|一个|些|条|几个|一条|部)")  # 问的是「哪一个」：还没定下是哪个
_NEEDLESS = re.compile(r"请确认|确认一下|确认要|是.{0,30}吗")  # 把用户说过的话再问一遍
BATCH_TOOLS = {"click", "type", "press_key", "wait", "scroll", "drag", "stroke", "hover",
               "hold_key", "select_option", "go_back", "go_forward", "reload", "switch_tab",
               "click_look"}  # 键盘、鼠标的动作都能连着做；按看到的点也算（依次点击几样东西）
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
    shown: tuple[str, ...] = ()  # 最近给用户看过的卡片，一张一行（只放名称）：用户只看得到回答和卡片
    lists: tuple[str, ...] = ()  # 最近抓到的清单（web_list），一份一段：追问「下第 3 个」「下他的」从这里拿链接
    secrets: tuple[tuple[str, str], ...] = ()  # 用户给的保密内容：（代号, 是什么、能在哪填），真值不给模型
    goal: str = ""  # 卡片上现在写的任务目标（objective）：空 = 还没定，这一步要给 goal
    parts: tuple[str, ...] = ()  # 卡片上的小清单，每件一行「序号. 内容」，做完的标「（已做完）」
    tried: tuple[str, ...] = ()  # 这件事里用过的策略，按先后，每行「名字（为什么换掉）」；最后一行是现在用的


@dataclass(frozen=True)
class Decision:
    think: str
    tool: str
    args: dict
    note: str = ""  # 模型记下来以后要用的内容：画面翻走就看不到了
    reply: str = ""  # 用户干活时插了话：回他的一句（冒在头顶的气泡里）
    goal: str = ""  # 这件事的一句目标（objective）：第一步定，用户改了要求时重写；空 = 不变
    parts: tuple[str, ...] = ()  # 用户一句话里明确给的几件事（checklist）：只在第一步给
    part_done: int | None = None  # 小清单里刚做完第几件（从 1 数）
    strategy: str = ""  # 这一步用的策略（整体的办法，不是下一步）；和现在的一样或空 = 没换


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
        lines.append("分析过的视频（只是做过视频分析的那些，不是全部下载的视频，要全部用 app_query videos 查；"
                     "用户提到的人、事、东西没说在哪时，先看是不是这些视频里的：名字或这句话对得上，"
                     "就用 video_find 在那个视频里找，不要去电脑上别的程序里找，也不要反问是谁；"
                     "用户只说「那个视频」「它」，多半是标着「刚才在聊的就是这个」的那个，直接用它，说一句你认为是哪个）：")
        lines += [f"- {v}" for v in s.videos]
    if s.lists:
        lines.append("最近抓到的清单（web_list 抓的；用户说「下第 3 个」「下他的」「打开那个」就从这里照原样拿链接，"
                     "不要重新抓，也不要凭记忆写网址；用户又发来同一个网址要列出来，是要现在的样子，重新抓）：")
        lines += list(s.lists)
    if s.shown:
        lines.append("刚给用户看过的卡片（用户只看得到你的回答和这些卡片；「第 3 个」「那个」先从这里认）：")
        lines += list(s.shown)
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
    if s.goal:
        lines.append(f"卡片上的目标：{s.goal}")
        if s.parts:
            lines.append("卡片上的小清单（做完哪件就在 part_done 写它的序号）：" + "；".join(s.parts))
        if s.new_words or s.steers:
            lines.append("用户补充了话：先对一下卡片上的目标还对不对。他的话改变了要做的事（换了一个、加了要求、只要一部分），"
                         "就在 goal 里重写一句；没变就不写")
    else:
        lines.append("卡片上还没有目标：这一步给 goal")
    if s.tried:
        lines.append(f"现在用的策略：{s.tried[-1]}")
        if len(s.tried) > 1:
            lines.append("换掉过的策略（没成，别绕回去原样再来；情况变了才再用）：" + "；".join(s.tried[:-1]))
    else:
        lines.append("还没定策略：这一步给 strategy")
    if s.steers:
        lines.append("用户刚补充（听这个）：" + "；".join(s.steers))
    if s.habit and only_input(s.task) and not s.steers:
        lines.append(f"用户只发来这个、没说要做什么：照用户的习惯直接「{s.habit}」，不用问" if "：" not in s.habit else
                     f"用户只发来这个、没说要做什么：用户的习惯是 {s.habit}，这几样照做、不用再问；别的拿不准再问")
    if s.new_words:
        lines.append(("用户在你干活时刚插了话（在 reply 里回他一句）：" if len(s.new_words) == 1 else
                      "用户在你干活时刚插了几句话（在 reply 里用一句话把每句都回到，别只回最后一句）：") + "；".join(s.new_words))
    if s.jobs:
        lines.append("后台任务（还在跑；问进度只照这里答，聊天记录里的分数是旧的；等它用 wait_agent，用户要停就 job_kill）：")
        lines += [f"- {j}" for j in s.jobs]
    if s.notices:
        lines.append("后台任务刚结束（完成通知）：")
        lines += [f"- {n}" for n in s.notices]
    if s.secrets:
        lines.append("用户给的保密内容（你只拿到代号）：要填就用 type，text 写 {代号}，程序会把真的内容填进去；"
                     "不要说出、复述、猜它们，回答里也只说代号是什么（比如「密码」），不写内容：")
        lines += [f"- {{{n}}}：{what}" for n, what in s.secrets]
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
    if now_line(s.persona):  # 这一次抽到的说话开关：放最后，前面每次都一样的提示词才能整段用缓存
        lines.append(now_line(s.persona))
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


def strategy(raw: dict) -> str:
    """模型报的策略名：一行、去引号、截到 STRATEGY_MAX 字。"""
    text = " ".join(str(raw.get("strategy") or "").split()).strip("「」“”\"'《》 。")
    return text if len(text) <= STRATEGY_MAX else text[:STRATEGY_MAX - 1] + "…"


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
_QUESTION_OPTION = {"type": "object", "properties": {"title": _STR, "detail": _STR, "recommend": {"type": "boolean"}},
                    "required": ["title"]}
_QUESTIONS = {  # 一次问几道题（和 Claude Code 的 AskUserQuestion 一样：1–4 题，每题 2–4 项），后面的题可带 show_if
    "type": "array", "maxItems": choice.MAX_QUESTIONS,
    "description": f"拿不准的有好几件（先定 A，A 定了还要定 B）时一次问完，最多 {choice.MAX_QUESTIONS} 题，"
                   "用户一题一题点、最后一起提交；这时不写 options",
    "items": {"type": "object", "required": ["header", "question", "options"], "properties": {
        "header": {"type": "string", "description": f"这道题的小标签，{choice.HEADER_MAX} 字以内，如「怎么处理」"},
        "question": _STR,
        "options": {"type": "array", "minItems": 2, "maxItems": choice.MAX_OPTIONS, "items": _QUESTION_OPTION},
        "show_if": {"type": "object", "description": "前面某题选了某项才问这题", "properties": {
            "question": {"type": "integer", "description": "前面第几题（从 1 数）"},
            "answer": {"type": "string", "description": "那题的选项名"}}}}}}
_DICT = {"type": "object", "additionalProperties": {"type": "string"}}
# 原生 tool calling 用的工具定义（OpenAI 格式的 JSON Schema）。详细用法在提示词「工具」一节，这里只给参数。
_SUGGEST = {"type": "string", "description": "可选：用户接下来多半会说的一句（用他的口吻，像他自己打的字），"
            "只在做完的事顺带出一件很可能要做的小事、你又有把握时写；拿不准就不写。不建议发消息、付钱、删除这类"}
_PARAMS: dict[str, tuple[dict, list[str]]] = {
    "reuse_flow": ({"flow": _STR, "inputs": _DICT}, ["flow"]),
    "create_flow": ({"name": _STR, "app": _STR, "description": _STR, "variables": {"type": "array", "items": _STR},
                     "inputs": _DICT}, ["name", "app"]),
    "open": ({"target": _STR,
              "background": {"type": "boolean", "description": "这件事不用人看着、在后台做完就行（下载文件、解析视频、抓数据）"
                             "写 true：直播窗不自动弹出给用户看；要用户看着、跟着学的不写"}}, ["target"]),
    "click": ({"target": _STR, "count": {"type": "integer"}, "button": {"type": "string", "enum": ["left", "right", "middle"]},
               "hold": {"type": "number"}, "modifiers": {"type": "array", "items": _STR}}, ["target"]),
    "read": ({}, []),
    "find": ({"text": _STR, "pattern": {"type": "string", "description": "正则：一次找出一批（「第(7\\d\\d|800)集」）"},
              "role": {"type": "string", "enum": ["link", "button", "textbox", "checkbox", "radio", "menuitem", "text"],
                       "description": "只找这一类控件"},
              "exact": {"type": "boolean", "description": "一字不差才算（找「第7集」不要「第17集」）"},
              "within": {"type": "string", "description": "只在这一块里找：那一块的编号，或那一块里的一段字"}}, []),
    "extract": ({"query": {"type": "string", "description": "要从这一页里挑出什么，一句话"}}, ["query"]),
    "zoom": ({"target": {"type": "string", "description": "可选：界面里相近的编号，只当提示；位置由程序看着截图找"},
              "name": _NAME,
              "ask": {"type": "string", "description": "要看的是哪个东西、想看清什么：中间那张图上印的字、右上角的小图标是什么"},
              "text": {"type": "boolean", "description": "要认的是字、数字（小字、验证码、图上印的字）写 true："
                                                         "先交给认字的小模型，快得多；它没把握才再交给你看。看图里是什么东西就不写"}},
             ["ask"]),
    "click_look": ({"look": {"type": "string", "description": "要点的是画面上什么样的东西：有汽车的图片、九宫格里的第三张"},
                    "name": _NAME,
                    "task": {"type": "string",
                             "description": "画面上是一道要点图的题（依次点击某几个字 / 图标、选出所有…）："
                                            "把题目原文一字不改抄进来，不写 look；"
                                            "程序把题目和图一起交给看图的模型做、按顺序点完"},
                    "looks": {"type": "array", "items": {"type": "string"},
                              "description": "依次点好几样时（点选验证：按顺序点足球、甜甜圈、蝴蝶）一次写全，"
                                             "按顺序点；不写 look"},
                    "all": {"type": "boolean", "description": "符合的全部都点（选图验证：选出所有有汽车的）；不写只点最像的一个"},
                    "within": {"type": "string", "description": "可选：在画面哪一块里找（那几张图所在的地方）；不写程序自己找"},
                    "again": {"type": "boolean", "description": "点过的不再点（再点会取消选中）；真要取消选中才写 true"}},
                   []),
    "drag_look": ({"look": {"type": "string", "description": "按住拖的是画面上哪个东西：滑块、拼图块"},
                   "to_look": {"type": "string", "description": "要对准哪里：拼图缺口、空着的那一格"},
                   "moving": {"type": "string", "description": "可选：要对准的是跟着动的另一个东西时写它（拖滑块动的是拼图块）"}},
                  ["look", "to_look"]),
    "hover": ({"target": _STR}, ["target"]),
    "drag": ({"target": _STR, "to": _STR}, ["target", "to"]),
    "stroke": ({"shape": {"type": "string", "enum": ["path", "line", "rect", "ellipse", "polygon"]},
                "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}},
                           "description": "path / line / polygon 经过的点 [[x, y], …]，0–1000"},
                "box": {"type": "array", "items": {"type": "number"},
                        "description": "rect / ellipse 的范围 [左, 上, 右, 下]，0–1000"},
                "target": {"type": "string", "description": "可选：在哪个控件里画（画布的编号），坐标按它算；不写按整个窗口"},
                "smooth": {"type": "boolean"}, "close": {"type": "boolean"}}, []),
    "type": ({"text": _STR, "inputs": _DICT}, ["text"]),
    "press_key": ({"key": _STR}, ["key"]),
    "scroll": ({"direction": {"type": "string", "enum": ["up", "down", "left", "right"]}, "amount": {"type": "integer"},
                "target": _STR, "edge": {"type": "boolean"}, "to": {"type": "number"}}, ["direction"]),
    "wait": ({"seconds": {"type": "number"}}, ["seconds"]),
    "wait_for": ({"text": _STR, "state": {"type": "string", "enum": ["visible", "hidden", "load"]},
                  "seconds": {"type": "number"}}, []),
    "read_all": ({"direction": {"type": "string", "enum": ["down", "up"]}, "target": _STR,
                  "picture": {"type": "boolean", "description": "控件里的字不全、和画面对不上时写 true：按画面截长图认字"},
                  "from": {"type": "string", "description": "可选：只读一段时，开头的标记（画面上会出现的字）。"
                                                           "读昨天的消息：{\"from\": \"昨天\", \"to\": \"今天\"}"},
                  "to": {"type": "string", "description": "可选：结尾的标记（如「今天」）；不写读到最后"}}, []),
    "go_back": ({}, []),
    "go_forward": ({}, []),
    "reload": ({}, []),
    "list_tabs": ({}, []),
    "switch_tab": ({"tab": {"type": "string", "description": "标签页的名字（包含就算）或第几个（从 1 数）"}}, ["tab"]),
    "close_tab": ({"tab": {"type": "string", "description": "不写就是正在看的这个"}}, []),
    "get_dropdown_options": ({"target": _STR}, ["target"]),
    "select_option": ({"target": _STR, "option": _STR}, ["target", "option"]),
    "hold_key": ({"key": _STR, "seconds": {"type": "number"}}, ["key", "seconds"]),
    "read_clipboard": ({}, []),
    "write_clipboard": ({"text": _STR}, ["text"]),
    "download_file": ({"target": {"type": "string",
                                  "description": "画面上那个链接的编号、嗅探到的地址编号（s1 这样），"
                                                 "或者用户给的网址"}}, ["target"]),
    "steps": ({"list": {"type": "array", "items": {"type": "object", "properties": {
        "tool": {"type": "string", "enum": sorted(BATCH_TOOLS)}, "args": {"type": "object"}}, "required": ["tool", "args"]}},
        "repeat": {"type": "object", "description": "有规律的重复：{\"var\": \"n\", \"from\": 1, \"to\": 100}，list 只写一轮，"
                   "参数里的 {n} 每轮换成当前的数，程序按 n 依次展开"}},
        ["list"]),
    "save_flow": ({}, []),
    "to_review": ({"to": _STR, "text": _STR, "said": _STR, "why": _STR, "flow": _STR}, ["to", "text"]),
    "app_query": ({"what": {"type": "string", "enum": list(APP_QUERIES)}}, ["what"]),
    "app_do": ({"action": _STR, "args": {"type": "object", "description": "这一项要的参数，见软件操作清单"},
                "more": {"type": "array", "items": {"type": "object", "properties": {"action": _STR, "args": {"type": "object"}}},
                         "description": "接着一起做的几项（同样 {action, args}）：要做好几项时一次写完，不用一项问一次"},
                "answer": {"type": "string", "description": "改完要跟用户说的那一两句：意思明确、改完就算做完时写上，"
                           "改成了就当 finish，不用再问一次；还要接着做别的、或者要先看改的结果再说，就不写"}}, ["action"]),
    "ask_user": ({"question": _STR, "about": _STR,
                  "confirm": {"type": "string", "description": "删东西前确认：要删的是什么、删了会怎样"},
                  "secrets": {"type": "array", "items": {"type": "string", "enum": list(SECRET_KINDS)},
                              "description": "要用户的账号、密码才能往下做时写要哪几样：多一项「告诉你…，你来填」，"
                              "账号、验证码照原文给你，密码只拿到代号（{密码1}），type 写代号；不写在 question 里让用户直接打"},
                  "takeover": {"type": "boolean", "description": "付款要用户自己来，写 true："
                               "第一项自动是「我来操作」（窗口交到用户屏幕上，他弄完交还给你），options 只写别的做法"},
                  "options": {"type": "array", "items": {"type": "object", "properties": {
                      "title": _STR, "detail": _STR,
                      "changes": {"type": "array", "items": _STR, "description": "改设置时：这一项会改哪几条，如 [\"脾气 −2\"]"},
                      "recommend": {"type": "boolean", "description": "这一项明显比别的更可能才写 true；几项差不多就都不写"},
                      "preview": {"type": "string", "enum": list(choice.PREVIEWS),
                                  "description": "拿不准怎么排给用户看时：这一项是哪种排法，页面画个小示意图"}},
                                                         "required": ["title"]}},
                  "questions": _QUESTIONS}, ["question"]),
    "finish": ({"result": _STR, "sure": {"type": "boolean"}, "suggest": _SUGGEST,
                "attach": {"type": "string", "enum": ["found"],
                           "description": "found：把最近一次 find 找到的原文全部附在回答后面（程序贴，你不用抄）"}}, ["result"]),
    "fail": ({"reason": _STR}, ["reason"]),
    "grid": ({"find": {"type": "array", "items": _STR}}, ["find"]),
    "route": ({"to": _STR, "me": _STR, "avoid": {"type": "array", "items": _STR}}, ["to"]),
    "walk": ({"dir": _STR, "to": _STR, "turn": _STR, "max": {"type": "integer"}, "key": _STR}, []),
    "play_game": ({"rounds": {"type": "integer"}}, []),
    "video_brief": ({"path": _STR}, ["path"]),
    "video_edit": ({"path": _STR}, ["path"]),
    "video_download": ({"url": _STR, "series": _STR, "episode": {"type": "integer"}}, ["url"]),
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
                  "title": _STR, "note": _STR, "shots": {"type": "array", "items": {"type": "integer"}},
                  "video": {"type": "string", "description": "这组镜头是哪个视频的（几个视频放一起时写）"}}},
                  "description": "这一段没有就把 shots 写成空数组，卡片上放一张空图"},
              "rows": {"type": "array", "items": {"type": "object", "properties": {
                  "shot": {"type": "integer"},
                  "title": {"type": "string", "description": "这一行的标题，一短句（如「第1集 · 衣物被撩起」）"},
                  "time": {"type": "string", "description": "时间；带了 shot 就不用写，图上已经标了"},
                  "text": {"type": "string", "description": "标题下面的说明：这一段在干嘛、简介，一两句"}, "small": _STR,
                  "video": {"type": "string", "description": "带 shot：这个镜头是哪个视频的（几个视频放一起时写）；"
                            "不带 shot：这一行是某个下载的视频，带上它的封面。别的行有图、这一行没有，就放一张空图"},
                  "url": {"type": "string", "description": "这一行的网址（读到的、搜到的），显示在标题下面，点网址打开"}}}},
              "links": {"type": "string",
                        "description": "列抓到的清单（名字 + 链接）：last = 最近抓的那份，"
                                       "或「最近抓到的清单」里的编号；内容程序填"},
              "items": {"type": "array", "items": {"type": "integer"},
                        "description": "和 links 一起用：只要清单里的哪几条（编号），不写就是全部"},
              "videos": {"type": "array", "items": _STR,
                         "description": "列下载的视频：[\"all\"] 全部，[\"last\"] 刚才那张卡片上的那几个，或视频名；内容程序填"},
              "covers": {"type": "boolean", "description": "和 videos 一起用：每条带上视频封面"},
              "fields": {"type": "array", "items": {"type": "string", "enum": list(VIDEO_FIELDS)},
                         "description": "和 videos 一起用：每条带哪几样（名字 / 简介 / 时长），按用户要的挑，不写就是名字和简介"},
              "layout": {"type": "string", "enum": list(LIST_LAYOUTS),
                         "description": "list 怎么排，看内容和用户的话自己挑：rows 一行一条 / cards 两列大图卡片 / table 表格"},
              "columns": {"type": "array", "items": _STR},
              "cells": {"type": "array", "items": {"type": "array", "items": _STR}},
              "shots": {"type": "array", "items": {"type": "integer"}}, "captions": {"type": "array", "items": _STR},
              "answer": {"type": "string", "description": "给用户的最后回答（一两句）：写了就当 finish，这件事到此做完"},
              "suggest": _SUGGEST},
             ["kind"]),
    "web_search": ({"query": {"type": "string", "description": "要搜的词：只写要查的东西，不带用户的名字、聊天内容这类个人信息"},
                    "queries": {"type": "array", "items": _STR,
                                "description": f"另外几种搜法（一共最多 {QUERIES_MAX} 种，同时搜）：中英文各一种或换个说法"},
                    "allowed_domains": {"type": "array", "items": _STR}, "blocked_domains": {"type": "array", "items": _STR}},
                   ["query"]),
    "web_fetch": ({"url": {"type": "string", "description": "搜索结果里或用户给的网址"},
                   "focus": {"type": "string", "description": "这次在网页里要找什么（一句话）：只交回和它相关的段落"}},
                  ["url"]),
    "web_list": ({"url": {"type": "string", "description": "用户给的、搜到的、或前面抓到 / 读到的网址"},
                  "pages": {"type": "integer", "description": f"从这一页起往后抓几页，默认 1；超过 {LIST_PAGES} 页转成后台任务、"
                                                             "抓完存成表格；-1 = 抓到最后一页"}}, ["url"]),
    "calc": ({"expr": _STR, "numbers": {"type": "array", "items": {"type": "number"}},
              "op": {"type": "string", "enum": ["sum", "min", "max"]}}, []),
}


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


def _choosing(s: Situation) -> bool:
    """有下载在等用户挑视频（这时可以 app_do video.pick 照用户说的挑）。"""
    return any("等用户在卡片上勾选" in j for j in s.jobs or ())


def _first_sentence(text: str) -> str:
    """技能工具的第一句（做什么）：完整用法在加载了技能以后的「这一类还能用的工具」里。"""
    return re.split(r"[：。]", text, maxsplit=1)[0][:60]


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


def tool_specs(s: Situation) -> list[dict]:
    """全部工具，每一步都一样（顺序、字段都不变）：模型服务把工具定义排在提示词最前面，这一步多一个、少一个，
    后面两万多字的前缀缓存就全废了，要重读二三十秒。这一步能不能用某个工具由 check 拦（技能没加载、后台任务在跑），
    给模型看的说明在提示词和这一步的消息里。每个都要带 think（给用户看的一句话）。"""
    names = [t for t in _PARAMS if t != "use_skill" or s.catalog]  # 技能目录每次都一样：有就一直有
    out = []
    # think / note / reply / goal 怎么写在提示词里讲过一遍：每个工具都重复一遍说明太占地方
    talk = {"reply": {"type": "string"}, "goal": {"type": "string"}, "strategy": {"type": "string"},
            "parts": {"type": "array", "items": {"type": "string"}}, "part_done": {"type": "integer"}}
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
                    **{k: args.pop(k) for k in CARD_FIELDS if k in args}, "tool": name, "args": args}
    return ask_json(llm, messages, **kw)


def warm(llm: LLM, s: Situation) -> bool:
    """预热模型服务的前缀缓存：每一步都一样的那一大段（工具定义 + 通用提示词 + 技能目录）先送一遍、只要一个字，
    工作室刚启动后的第一件事就不用先等它读两万多字（实测重启后第一步常要想 60 秒以上）。服务不支持就什么都不做。"""
    warm_up = getattr(llm, "warm", None)
    if warm_up is None:
        return False
    return bool(warm_up([Message("system", system_prompt(s)), Message("user", WARM_ASK)], tool_specs(s)))


WARM_ASK = "（预热，不用回答）"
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
