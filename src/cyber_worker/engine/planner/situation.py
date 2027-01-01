"""规划器的输入输出：这一步的情况（Situation）、模型的决定（Decision）、被硬规矩拦下（Rejected）。"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass, field

from cyber_worker.engine import grit as effort
from cyber_worker.engine.ports.agents import AgentInfo
from cyber_worker.engine.ports.mcp import ToolInfo
from cyber_worker.engine.ports.platform import Operation
from cyber_worker.engine.quote_marks import unquoted
from cyber_worker.engine.taste import NO_TASTE, Taste

STRATEGY_MAX = 12  # 策略名最多几个字（模型报的办法名，卡片上悬停看得到）


@dataclass(frozen=True)
class Situation:
    """问模型时它能看到的全部。只放必要的内容：画面只给控件和文字，不给整段聊天记录。"""

    task: str
    operations: tuple[Operation, ...] = ()
    building: str | None = None  # 正在新建的工作流名
    variables: dict[str, str] = field(default_factory=dict)  # 正在新建的工作流的变量 → 这次的内容
    done: tuple[str, ...] = ()  # 已经做过的步骤（含失败的）
    viewed: tuple[str, ...] = ()  # 这件事里看过、现在不在画面上的内容：翻走的也不用回头看
    screen: tuple[tuple[str, str], ...] = ()  # 当前画面：（编号, 文字）
    listed: dict = field(default_factory=dict)  # 这件事里列过的控件（编号 → 当时的字）：翻过去的也能直接用编号
    screen_note: str = ""  # 当前画面没列全时的说明
    groups: dict = field(default_factory=dict)  # 编号 → 第几组（同一条帖子、同一行）
    same_name: dict = field(default_factory=dict)  # 编号 → 同名的有几处、这是哪一处（没有同名的不带）
    reply_optional: bool = False  # 提醒过要回插话了，还是没带：这一步不再要求
    draft: str = ""  # 交差被退回的那份原稿：finish 只写 edits 时改在它上面
    read_enough: bool = False  # 为没读到底退回过几次了：放行，回答里写明只看了一部分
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
    memory_new: tuple[str, ...] = ()  # 刚记下、还没并进固定提示的几条：跟着这件事的消息走
    persona: str = ""  # 用户设定的个性
    taste: Taste = NO_TASTE  # 用户爱看什么、不看什么：浏览和推荐时用
    model: str = ""  # 设置 › 模型服务 里接的模型（问到时照实说）
    source: str = ""  # 这句话从哪个聊天软件发来的（Telegram、飞书……）；空 = 在电脑上的助手窗里说的
    grit: int = effort.DEFAULT  # 用户设定的勤奋（1–10）：出错后自己试几次才问
    now: datetime.datetime | None = None  # 现在几点（测试用；None = 真的现在）
    habit: str = ""  # 这种情况（只发来一个链接这类）用户连着几次都选的那项：照做，不再问
    schedules: tuple[tuple[int, str], ...] = ()  # 已有的定时任务：（编号, 一行说明），改、停、删时用编号
    # 软件操作清单（app_do 用）：（名字, 说明, 风险档 change / delete / send / public, 参数的 JSON Schema）；
    # opened：参数用法已经加载的几类（按需加载，见 app_actions.py）
    actions: tuple[tuple, ...] = ()
    opened: tuple[str, ...] = ()
    requests: tuple[str, ...] = ()  # 起了名字存下来的请求（net_replay 的 name）：要做的事对得上就直接重放
    mcp: tuple[ToolInfo, ...] = ()  # 接上的 MCP 服务器的工具（设置 › MCP 里开着、连上了的）：mcp_call 用
    agents: tuple[AgentInfo, ...] = ()  # 能派活的智能体（设置 › 智能体 里装好、登录了的）：run_agent 用
    agent_folders: tuple[str, ...] = ()  # 最近让智能体干过活的文件夹：用户只说名字时从这里认
    programs: tuple[str, ...] = ()  # 用户电脑上开着的程序（名字）：说「把某某搬进直播窗」时对照
    devices: tuple[str, ...] = ()  # 接着的手机 / 平板，一台一条：「手机（Pixel 6）：微信、QQ」
    glance_ok: tuple[str, ...] = ()  # 用户同意过直接看一眼的程序（glance）
    videos: tuple[str, ...] = ()  # 分析过的视频（名字：一句话）：用户提到的人和事先对一下是不是在说其中一个
    recent_video: str = ""  # 刚才在聊的那个视频的名字：「那个视频」多半是它
    shown: tuple[str, ...] = ()  # 最近给用户看过的卡片，一张一行（只放名称）：用户只看得到回答和卡片
    lists: tuple[str, ...] = ()  # 最近抓到的清单（web_list），一份一段：追问「下第 3 个」「下他的」从这里拿链接
    secrets: tuple[tuple[str, str], ...] = ()  # 用户给的保密内容：（代号, 是什么、能在哪填），真值不给模型
    goal: str = ""  # 卡片上现在写的任务目标（objective）：空 = 还没定，这一步要给 goal
    parts: tuple[str, ...] = ()  # 卡片上的小清单，每件一行「序号. 内容」，做完的标「（已做完）」
    parts_quiet: int = 0  # 小清单上几步没勾过新的了
    zooms: int | None = None  # 上次有进展以来放大看了几次（程序数）；None = 没数，按整件事算
    unattended: bool = False  # 定时任务替用户开口的：没人回答，不问
    tried: tuple[str, ...] = ()  # 这件事里用过的策略，按先后，每行「名字（为什么换掉）」；最后一行是现在用的


FILES_AT_ONCE = 12  # read_file 的 paths 一次最多几个文件


@dataclass(frozen=True)
class Decision:
    think: str
    tool: str
    args: dict
    note: str = ""  # 模型记下来以后要用的内容：画面翻走就看不到了
    reply: str = ""  # 用户干活时插了话：回他的一句（冒在头顶的气泡里）
    goal: str = ""  # 这件事的一句目标（objective）：第一步定，用户改了要求时重写；空 = 不变
    task_title: str = ""  # 和 goal 一起给的短标题（任务名，≤ TITLE_MAX 字）：聊天软件状态消息「规划中：」后面用；空 = 不变
    parts: tuple[str, ...] = ()  # 用户一句话里明确给的几件事（checklist）：只在第一步给
    part_done: tuple[int, ...] = ()  # 小清单里做完了第几件（从 1 数），可以一次报几件
    strategy: str = ""  # 这一步用的策略（整体的办法，不是下一步）；和现在的一样或空 = 没换
    facts: tuple[dict, ...] = ()  # 刚读完的网页里要用的几条（engine/evidence）：谁、说了什么、哪年、哪里、出处编号
    load: str = ""  # 用了某项本事的工具、却没先 use_skill：程序替它加载的那项（只属于一项时）
    refine: Callable[[str], str] | None = field(default=None, compare=False)  # 交差的回答过了核对以后再润色


class Rejected(ValueError):
    """模型的回答不能执行。message 会原样告诉模型，让它换一个。"""


class BadShape(Rejected):
    """参数的格式写坏了（不是决定错了）：退回时附上写好的例子，再不行就改成一步一步做。"""


class NoReply(Rejected):
    """用户插了话，这一步没带 reply。只提醒一次：再忘就照常做，不为一句回话让整件事停下。"""


class NotReadThrough(Rejected):
    """要的是全部，可还没读到底就交差。退回 NOT_READ_TIMES 次还是这样就放行，回答里写明没读到底。"""


def strategy(raw: dict) -> str:
    """模型报的策略名：一行、去引号、截到 STRATEGY_MAX 字。"""
    text = unquoted(" ".join(str(raw.get("strategy") or "").split()))
    return text if len(text) <= STRATEGY_MAX else text[:STRATEGY_MAX - 1] + "…"
