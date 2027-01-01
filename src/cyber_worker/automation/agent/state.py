"""一件事和它的每一步：页面轮询拿到的就是这些数据。"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cyber_worker.automation.agent.base import (
    Rect,
)
from cyber_worker.automation.agent.paging import PageCount, wanted_pages
from cyber_worker.automation.agent.screen_cards import ScreenCards
from cyber_worker.automation.agent.screen_table import ScreenTable
from cyber_worker.engine import cite, planner
from cyber_worker.engine.links import find_links
from cyber_worker.engine.planner.compact import ResultStore
from cyber_worker.engine.quote_chain import without_quote
from cyber_worker.engine.shown import for_user

ACTIVE = ("running", "waiting")  # waiting：问了用户，在等回答


@dataclass
class Step:
    name: str
    think: str
    action: str = ""  # click：要按一下
    hit: bool = False  # 真的按下去了：页面这时才放波纹和音效
    failed: bool = False  # 这一步没成，任务还在继续（模型换个办法）
    typed: str = ""  # 这一步已经打出来的字：多一个字，页面就响一下键盘声、标签长一点
    caret: tuple[float, float, float] | None = None  # 打字时输入光标在画面上的位置（x、上、下，0–1）：打字标签放在它旁边
    keys: list[str] = field(default_factory=list)  # 工具一口气按的键（walk、route）：多一个，页面就响一下按键声
    at: tuple[float, float] | None = None  # 画面上的位置（0–1）
    glide: list[tuple[float, float, float]] | None = None  # 光标游过去的路线（x、y 0–1，t 秒）：页面照着播；没有就直接滑过去
    box: Rect | None = None  # 画面上的目标框（0–1）
    # 触屏（手机、平板）的画面在哪（x, y, 宽, 高，0–1）：光标进到里面画成手指的触点，外面是绿色光标
    touch: tuple[float, float, float, float] | None = None
    drag: tuple[float, float] | None = None  # 拖动从哪按下的（0–1）：页面画按住的圈和拖着的线，松手时淡出
    sec: float | None = None
    moment: str = ""  # 游戏字幕是哪个场合（got 得分 / died 输了 / perk 发现好处 / round 一局打完）：页面按人格加口气
    short: str = ""  # 同一句的精简版：话少、高冷的人格用
    facts: dict = field(default_factory=dict)  # 拆开的事实（what / verb / d / score / n）：页面换着句式说
    doing: str = ""  # 这一步正在做、但眼下主要在等模型：「思考中」（游戏控制器在等模型，游戏可能还在跑）；空 = 操作中
    progress: dict | None = None  # 后台任务（下载、分析视频）做到哪：{pct, text}，页面画成圆环 + 一行小字
    verb: str = ""     # 后台任务在做什么（聊天软件状态消息的第一行：⬇️ 正在下载 / 🎬 正在剪辑）
    subject: str = ""  # 对哪个视频（状态消息第二行）
    count: tuple[int, int] | None = None  # 几个一起做时：第几个、一共几个（状态消息第一行的 2/4）
    record: dict = field(default_factory=dict)  # 只进过程记录（trace.json），不发给页面：事后排查用的细节（描线的路标点等）


OBJECTIVE_MAX = planner.GOAL_MAX  # 卡片上的目标（模型还没给时用你的原话）最多几个字


TOUCH_SHOWN = 5.0  # 秒：手势的轨迹只随刚做的那几秒发给页面，不每次都带着
OPS_KEEP, OPS_SHOWN = 400, 60  # 操作记多少条、每次给页面最近多少条（页面按编号只放新的）


POST_WORDS = 60  # 一句话说清要发的那条时，正文最多写这么多字


def fallback_objective(text: str) -> str:
    """模型还没给目标时卡片上写的：你的原话去掉网址、压成一行、截短。"""
    text = without_quote(text)
    out, at = [], 0
    for start, end, _url in find_links(text):
        out.append(text[at:start])
        at = end
    out.append(text[at:])
    line = " ".join("".join(out).split()).strip(" ，,。")
    return line if len(line) <= OBJECTIVE_MAX else line[:OBJECTIVE_MAX - 1] + "…"


def post_words(post: dict | None) -> str:
    """要发的那条写成一句：发到哪、写了什么。"""
    if not post:
        return ""
    parts = [str(post.get("platform") or "")]
    if post.get("title"):
        parts.append(f"标题「{post['title']}」")
    text = " ".join(str(post.get("text") or "").split())
    if text:
        parts.append(f"正文「{text[:POST_WORDS]}{'…' if len(text) > POST_WORDS else ''}」")
    return "，".join(p for p in parts if p)


def history_words(run) -> str:
    """最近的对话里你说的那句：交给模型的长说明（分享、审核交过来的）换成聊天里显示的那句加上发的内容。
    说明里写着「先问我怎么登录」这类话，留在历史里会被当成你刚说的。"""
    if not run.shown:
        return run.text
    words = post_words(run.post)
    return f"{run.shown}（{words}）" if words else run.shown


def step_progress(p: dict | None) -> dict | None:
    """后台任务那一步的圆环小字（job_progress 的 {pct, text}）→ 卡片的进度行：「还要…」拆出来放中间。"""
    if not p:
        return None
    bits = [b for b in str(p.get("text") or "").split(" · ") if b]
    eta = next((b for b in bits if b.startswith("还要")), "")
    main = " · ".join(b for b in bits if b != eta)
    pct = p.get("pct")
    if not main and pct is None:
        return None
    return {"main": main, "pct": pct if isinstance(pct, int) else None, "eta": eta, "side": ""}


@dataclass
class Job:
    """后台任务（background job）：跑很久的工具（play_game）一开始就返回编号，主循环空出来接用户的话；
    结束时往收件箱发完成通知（completion notice）。模型用 wait_agent 等、job_kill 停。"""

    id: str
    title: str  # 在干什么：玩「贪吃蛇」3 局
    step: Step  # 链上那一步：字幕、胶囊跟着它
    stop: threading.Event = field(default_factory=threading.Event)
    status: str = "running"  # running / done / failed / stopped
    scores: list[int] = field(default_factory=list)
    unit: str = "分"  # 每局成绩的单位：跑酷这类按坚持了几秒算
    playing: int = 0  # 正在打第几局；0 = 还没开打
    result: str = ""
    note: str = ""  # 给模型看的补充（比如网页里找到的几个视频，等用户挑）
    pid: int = 0  # 子进程（进程组组长）；0 = 没有子进程
    on_screen: bool = False  # 它在画面上按键、点鼠标（玩游戏）：你接手操作时要暂停它
    paused: bool = False  # 你在操作，进程组被暂停了（SIGSTOP）
    thread: threading.Thread | None = None

    def progress(self) -> str:
        """给模型看的一行：问进度时照这个答。"""
        f = self.step.facts or {}
        each = f"（每局 {'、'.join(map(str, self.scores))} {self.unit}）" if self.scores else ""
        bits = [f"已打完 {len(self.scores)} 局" + each]
        if self.playing > len(self.scores):
            bits.append(f"正在打第 {self.playing} 局" + (f"，这局现在 {f['score']} 分" if f.get("score") else ""))
        if self.step.think:
            bits.append(f"刚才：{self.step.think}")
        if self.note:
            bits.append(self.note)
        return f"{self.id}：{self.title}，" + "，".join(bits)


@dataclass
class Run:
    id: str
    text: str
    steps: list[Step] = field(default_factory=list)  # 只有做过的和正在做的：走到哪才知道下一步
    status: str = "running"  # running / done / stopped / failed
    began: float = field(default_factory=time.monotonic)
    ended: float | None = None
    result: str = ""
    note: str = ""  # 做完告诉你的话
    options: list[dict] = field(default_factory=list)  # 正在问你的问题的选项（{title, detail}，最可能的在前）
    fields: list[dict] = field(default_factory=list)  # 这次提问里要填的（engine/form.clean_fields）：开关、填字、挑几项
    offer: Any = None  # 工具刚给出来、等着问用户的（agent/offer.Offer）
    agreed: dict[str, dict] = field(default_factory=dict)  # 点过头、还没交上去的（停在登录）：哪一份 → 填了什么
    questions: list[dict] = field(default_factory=list)  # 一次问几道题时的那几道（choice.clean_questions），页面画成表单
    qr: dict | None = None  # 正在等你扫的登录二维码（{pic, state show / scanned, n}，换了新码 n 加一），页面画在问题下面
    returning: bool = False  # 你点了交还，窗口正在挪回去
    taken: bool = False  # 你接管了（take over）：窗口在你的屏幕上，你在操作；助手停着、不看画面，交还后接着做
    choices: list[dict] = field(default_factory=list)  # 问过的选择题：{question, options, picked（第几项，None = 没对上）}
    picks: list[tuple[str, str, str]] = field(default_factory=list)  # 选好的（情况, 选的那项, 原话）：这件事做完再学偏好
    sticker: dict | None = None  # 闲聊回答配的表情包（{src, alt}：图在后台换字，页面字发完再取）
    sources: cite.Sources = field(default_factory=cite.Sources)  # 这件事上网查到的来源（编号给模型标出处）
    facts: list = field(default_factory=list)  # 从来源里记下的证据表（engine/evidence.Fact）
    facts_refused: list = field(default_factory=list)  # 原文里对不上、没收的那几条和原因（只写进运行记录）
    cites: list[dict] = field(default_factory=list)  # 回答用到的出处（页面「N 个来源」）：{n, title, url, site, claims, quotes}
    intent: str = ""  # 聊天时读懂的要做什么（切过来干活时带着），当线索用
    careful: bool = False  # 答错了会伤身体、出危险、吃官司、亏钱：查过资料才能答
    source: str = ""  # 你这句从哪个聊天软件发来的（Telegram、飞书……），在这里打的是空
    hunch: str = ""  # 拿不准的事先凭印象回的那句（「好像是…我查一下」），接着真去查；页面放在你那句和卡片之间
    sent_back: str = ""  # 刚退回的那份回答，模型写的原样：finish 只写 edits 时改在它上面
    draft: Any = None  # 写好了、被退回重做的那份回答（automation/agent/draft.Draft）：后来没改成就交它
    checks: dict = field(default_factory=dict)  # 交差前定点修补：用了几秒、改了几处、注明几处
    urgent: str = ""  # 急症：一开始就让用户打 120 的那句，和 hunch 放同一个地方
    xp: dict | None = None  # 做成这件事给的修为 {points, first, …}：页面在做完那一行写「+N 修为」
    born: float = field(default_factory=time.time)  # 开始的时刻（墙上时间：和浏览器下载记录里的时间比）
    quiet: bool = False  # 不用人看着的事（下载、解析、抓数据，模型 open 时说的）：直播窗不自动弹出，想看自己点开
    files: dict | None = None  # 「下载的文件」卡片（也在 cards 里）：这件事里下的文件和视频，一行一个，进度跟着走
    links_told: set = field(default_factory=set)  # 告诉过模型的能下载的链接（同一个不说第二遍）
    sniffed: list = field(default_factory=list)  # 这件事里嗅探到的视频地址，按先后编号 s1、s2…（download_file 用编号）
    watch_told: set = field(default_factory=set)  # 写文案前提醒过先看的视频（路径）：一个只提一次
    file_dupes: dict = field(default_factory=dict)  # 同一个网址又下了一遍的下载 id → 先下的那一行的名字（多的那份不留）
    files_follow: Any = None  # 后台跟着下载进度更新卡片的那条线（threading.Thread）
    cards: list[dict] = field(default_factory=list)  # 回答后面跟着的结果卡片（视频分析：分镜、说的话、总结），聊天记录里也留着
    candidates: tuple[str, list[str]] = ("", [])  # 这件事里按用户的叫法对上的几个视频（叫法, 视频名）：挑了其中一个时说还有哪些
    which: dict[str, str] = field(default_factory=dict)  # 用户的说法对上好几个视频，列给模型去问的那几个（路径 → 名字）
    which_answers: int = 0  # 列出来那一刻已经问过几次：之后没再问就挑了一个，要退回去
    final: str = ""  # 后台任务已经把用户问的答出来了（视频里找到、看画面答了）：不再问模型，直接用它交差
    pushed: set[int] = field(default_factory=set)  # 干到一半已经推到聊天软件的卡片（id(卡片)）：结束时不再发一遍
    auto_show: dict | None = None  # 找到很多处、模型还没用 show 给用户看：做完时程序自动放这张（按出场分段的拼图）
    workflow_id: str = ""  # 用到的工作流，页面上能点开
    workflow: str = ""  # 点名要跑的工作流（起始窗口的例子）：不经过模型，直接在虚拟屏里回放
    inputs: dict[str, str] = field(default_factory=dict)  # 点名的工作流的变量填什么
    lead: list[str] = field(default_factory=list)  # 点名的工作流没登录、走完要看结果，交给模型：做到哪、接着干什么
    one_off: bool = False  # 发帖、评论、朋友圈：内容、配图、可见范围每次都不同，不存工作流也不复用工作流
    ordered: dict | None = None  # 你在聊天里直接让发的那条（平台、标题、正文）：交差前核对真发出去了没有
    chat: Any = None  # 连着聊天的计时和记录（tools/chat_along.ChatSession）
    removal_ok: list[str] = field(default_factory=list)  # 用户点过「删除」的命令：同一条不再问
    agent_card: tuple | None = None  # 这件事里派给别的智能体的活（tools/run_agent）：（智能体, 文件夹, 卡片, 问答）
    turned_down: bool = False  # 执行前问了用户，用户没同意：没做成是他的意思，照实交差就行
    unattended: bool = False  # 定时任务替你开口的：你不在跟前，不算你当场下的令
    shown: str = ""  # 聊天里显示成你说的哪句（交给模型的 text 太长时）；空 = 就是 text
    review_item: int = 0  # 待审队列交过来去发的是第几条：内容用户定好了，text 是程序写的指令；0 = 不是
    post: dict | None = None  # 正在去发的那条（engine.review.card_of）：填好了拿它问你发不发
    publish: str = ""  # 发布那一下要不要等你点：hold / ok / no / late（tools.publish）；空 = 不用等
    revise: dict | None = None  # 等发布时用户说要改：改之前那条的样子，对得出改动有没有记回审核里
    unfilled: bool = False  # 有一段长文字没能完整放进页面：先不许发布
    filled: bool = False  # 文件或文案已经填进平台的页面了
    staged: bool = False  # 文件放进了手机相册：要从手机发
    attached: list[str] = field(default_factory=list)  # 要交出去的文件（放进相册的、在选文件窗口里选的）
    wrong_files: int = 0  # 交之前核对出附件不对几次
    kept: bool = False  # 做完以后虚拟显示器留着（设置里「任务结束后保留虚拟显示器」）：直播窗也留着
    clipboard: str | None = None  # 这件事往剪贴板里放过字：用户原来剪贴板里的，做完放回去
    tables: list[Path] = field(default_factory=list)  # 这件事里读过的表格文件：存新表时对照，看丢没丢行
    screen_cards: ScreenCards = field(default_factory=ScreenCards)  # 滚着看过的一列卡片
    saved_files: dict[Path, tuple[int, int]] = field(default_factory=dict)  # 这件事里自己存的文件 → 存完时的（修改时间，大小）
    told_refs: frozenset[str] = frozenset()  # 最近一次给模型看的那屏有哪些编号
    screen_table: ScreenTable = field(default_factory=ScreenTable)  # 画面上的表格，翻过的页接在一起
    found: list[str] = field(default_factory=list)  # 最近一次 find 找到的每一段原文：finish 带 attach 时原样附在回答后面
    live: bool = False  # 虚拟屏开了：页面这时才出现直播窗，只是聊天、问问题不开
    recorded: float | None = None  # 录像开始的时刻（time.monotonic）：过程记录里每一步算成录像里第几秒
    exchanges: list = field(default_factory=list)  # 调试模式：每一问发给模型的完整内容和模型原话，和 asks 一一对应
    capture: Any = None  # 这件事的录像（broadcast.episode.EpisodeCapture）：虚拟屏一开就录，到最后的字幕打完，整件事一个文件
    told: int = 0  # 任务进行中用户插了几句话
    heard: int = 0  # 其中几句模型已经读到了
    talk: list[dict] = field(default_factory=list)  # 干活时插的话：you 说的，at 当时第几步，heard 读到没，reply 回的一句
    typing_at: float | None = None  # 你开始往空输入框里打字的那一刻（time.monotonic）：这句话发出去后，录像里标在这一刻
    chats: list[dict] = field(default_factory=list)  # 干活时总管直接回你的闲话：you 说的、text 回的（录像里照样显示）
    task: bool = False  # 确定是要动手的事（不是闲聊）：页面这时就显示「规划中」、上班中、亮小点
    phase: str = "think"  # think：在等模型想；act：在动手（点、打字、翻页）。页面据此显示「思考中」或「操作中」
    error: str = ""
    hint: str = ""
    said: list[str] = field(default_factory=list)  # 这次任务用户说的所有话：记忆只从这里记
    trace: list[str] = field(default_factory=list)  # 这次做过的每一步和结果：整理经验用
    looked: list = field(default_factory=list)  # 放大看过的几块（guards.scene.Looked）：动手后变了就是换场；不进页面快照
    retro: list[str] = field(default_factory=list)  # 复盘用：每一步当时怎么想的，夹在做了什么、结果怎样中间
    retro_at: int = 0  # trace 里已经抄进 retro 的条数
    asks: list[dict] = field(default_factory=list)  # 每问一次模型记一条：读画面、想、动手各用了几秒，好查慢在哪
    # 任务卡片（objective tracker：录像、直播左上角）
    objective: str = ""  # 模型把你的话缩成的一句目标；空 = 还没给，卡片上先写你的原话
    task_title: str = ""  # 模型给的短标题（任务名）：聊天软件里「规划中：」后面只放它；空 = 还没给
    objective_n: int = 0  # 第几次定目标：变大了（不是第一次）页面就播「目标更新」
    progress: dict | None = None  # 工具报的进度行（card_progress）；没有就看正在跑的后台任务那一步
    pages: PageCount = field(default_factory=PageCount)  # 一屏一页的内容翻过几个（刷视频、翻图），程序数的
    model: dict = field(default_factory=dict)  # 用的哪个模型 {name, icon}（卡片最底下一行）
    speed: dict = field(default_factory=dict)  # 模型速度 {state: read / out / idle, pre: 读提示, tps: 出字}（每秒词元数）
    attempt: int = 1  # 同一个地方第几次尝试（_Attempts）：卡片上「第 N 次尝试」
    page: Any = None  # 页面模型（automation/pagemodel：画面的结构 + 抓包的数据），show 的 page 积木用
    login_noted: float = 0.0  # 读的时候提醒过要登录的时刻（之后的拒绝才算登录后还被挡）
    feed: list[dict] = field(default_factory=list)  # 最近一次截长图读到的一条条（who / text / time / pics），show 的 read 积木用
    leaders: dict[str, str] = field(default_factory=dict)  # 要各查一样东西的前几名：名字 → 读到的那条
    results: ResultStore = field(default_factory=ResultStore)  # 太长存起来的结果（模型只看开头结尾，read_result 翻）
    strategies: list = field(default_factory=list)  # 用过的策略，按先后 [{name, why}]：最后一个是现在用的，why = 为什么换掉
    clipped: dict[str, list[tuple[float, float]]] = field(default_factory=dict)  # 这件事里剪好的几段：视频 → [(开始, 结束)]
    # 要剪成一条的「全部」找到了哪几处：视频的文件夹 → [(开始, 结束)]，剪的时候中间没找到的不带上
    found_pieces: dict[str, list[tuple[float, float]]] = field(default_factory=dict)
    parts: list[dict] = field(default_factory=list)  # 你一句话里的几件事：{text, done}
    part_step: int = 0  # 上次勾掉一件时做到第几步：隔太久没勾就提醒模型对一遍
    # 按看到的点过、点了画面有变化的地方：(x, y, 半径, 点完后那一块的样子)，屏幕上的点。那一块后来换了样子
    # （选错换了一批图、刷新了）这条就作废：同一个位置已经不是那张了
    pressed: list[tuple] = field(default_factory=list)
    marks: list[dict] = field(default_factory=list)  # 画面标注（callout）：{id, box 0–1, text, kind quote / box}
    window: Rect | None = None  # 正在用的程序窗口在画面里的范围（0–1）：卡片、便签避开它
    marked: int = 0  # 标注编号
    resumed: dict | None = None  # 重启后接着做的：上次存的那份（checkpoint.pack）；None = 从头做的
    restarts: int = 0  # 因为重启接着做过几次
    saved_point: bool = False  # 库里存着这件事做到哪
    at_end: list = field(default_factory=list)  # 交差、记进聊天记录以后再做的（清空聊天记录这类会动到这件事本身的）
    marker: Any = None  # 还在画面上一条条标挑中内容的那条线（threading.Thread）：下一步动手前等它标完
    ops: list[dict] = field(default_factory=list)  # 做过的每一个真实操作（点一下、按一个键、打一个字、滚轮一下）：
    ops_n: int = 0  # {n 第几个, kind click / key / type / scroll, t 什么时候, label / text / dy}；声音只按它出，不按步骤
    screen: Rect | None = None  # 这件事用的虚拟屏（屏幕上的点）：按着挪的位置换算成画面上的 0–1

    def card_progress(self) -> dict | None:
        """卡片上的进度：工具报的优先；不然是正在跑的那一步的后台进度（下载、视频分析）。"""
        if self.progress:
            return dict(self.progress)
        last = self.steps[-1] if self.steps else None
        if last is not None and self.status in ACTIVE and last.progress and not last.progress.get("step"):
            return step_progress(last.progress)
        if n := self.pages.most:
            total = wanted_pages(self.text)
            return {"main": f"翻到第 {n} / {total} 个" if total else f"翻到第 {n} 个",
                    "pct": min(100, n * 100 // total) if total else None, "eta": "", "side": ""}
        return None

    def snapshot(self) -> dict:
        end = self.ended if self.ended is not None else time.monotonic()
        return {
            "id": self.id, "text": self.shown or self.text, "publish": self.publish, "source": self.source,
            "status": self.status, "live": self.live, "phase": self.phase, "task": self.task,
            "told": self.told, "heard": self.heard,
            "talk": [{**t, **({"reply": for_user(t["reply"], strict=False)} if t.get("reply") else {})} for t in self.talk],
            "chats": [dict(c) for c in self.chats],
            "sec": round(end - self.began), "result": for_user(self.result, strict=False),
            "note": for_user(self.note, strict=False), "workflow_id": self.workflow_id,
            "kept": self.kept, "quiet": self.quiet, "error": for_user(self.error, strict=False), "hint": for_user(self.hint),
            "cards": [dict(c) for c in self.cards],
            "xp": self.xp, "cites": self.cites, "hunch": self.urgent or self.hunch, "sticker": self.sticker,
            "taken": self.taken, "qr": dict(self.qr) if self.qr else None,
            "options": [dict(o) for o in self.options], "questions": [dict(q) for q in self.questions],
            "fields": [dict(f) for f in self.fields],
            "choices": [dict(c) for c in self.choices],
            "objective": for_user(self.objective) or (fallback_objective(self.shown or self.text) if self.task else ""),
            "objective_n": self.objective_n, "progress": self.card_progress(),
            "strategy": ({"n": self.attempt, "name": for_user(self.strategies[-1]["name"]) if self.strategies else ""}
                         if self.attempt > 1 else {}),
            "model": dict(self.model), "speed": dict(self.speed),
            "parts": [{**x, "text": for_user(x.get("text", ""))} for x in self.parts],
            "marks": [dict(m) for m in self.marks], "window": self.window,
            "ops": [{**{k: v for k, v in o.items() if k != "t"}, "age": round(time.monotonic() - o["t"], 2)}
                    for o in self.ops[-OPS_SHOWN:]
                    if o["kind"] != "touch" or time.monotonic() - o["t"] < TOUCH_SHOWN],  # age：几秒前做的
            "steps": [_step_view(s) for s in self.steps],
        }


def _step_view(s: Step) -> dict:
    """一步给页面的样子：字里的内部参数去掉（engine.shown）。"""
    progress = dict(s.progress) if s.progress else s.progress
    if progress and progress.get("text"):
        progress["text"] = for_user(progress["text"])
    return {"name": for_user(s.name), "think": for_user(s.think), "action": s.action, "hit": s.hit, "failed": s.failed,
            "typed": s.typed, "caret": s.caret, "keys": list(s.keys), "at": s.at, "glide": s.glide, "touch": s.touch,
            "box": s.box, "drag": s.drag, "sec": s.sec,
            "doing": s.doing, "moment": s.moment, "short": for_user(s.short), "facts": s.facts, "progress": progress}


def retro(run: Run) -> list[str]:
    """复盘材料：按顺序「想：…」→ 做了什么、结果怎样，用户中途的纠正夹在当时那一步。"""
    return [*run.retro, *run.trace[run.retro_at:]] if run.retro else list(run.trace)


SAME_DAY_WORDS = {  # 写「昨天」当边界：朋友圈这类不写「昨天」写「1天前」「3天前」，也算过了今天
    "昨天": r"昨天|[1-9]\d*\s*天前",
}


def said(mark) -> str:
    """边界标记说给人和模型听的写法：「昨天」这类内部换成了一串规则，说的时候还原成原来那个词。"""
    pattern = mark.pattern if mark is not None else ""
    return next((word for word, rule in SAME_DAY_WORDS.items() if rule == pattern), pattern)


def marker(spec: str) -> re.Pattern | None:
    """范围的边界标记：写的是正则就按正则，不是就按原字找。「昨天」这类也认各家别的写法。"""
    spec = (spec or "").strip()
    if not spec:
        return None
    if spec in SAME_DAY_WORDS:
        return re.compile(SAME_DAY_WORDS[spec])
    try:
        return re.compile(spec)
    except re.error:
        return re.compile(re.escape(spec))
