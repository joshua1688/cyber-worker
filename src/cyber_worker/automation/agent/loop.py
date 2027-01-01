"""主循环：一件事从头到尾，每一步问模型、过守卫、交给工具、核对交差"""

from __future__ import annotations

import queue
import re
import threading
import time
import traceback
from contextlib import suppress

from cyber_worker.automation import crash as crashes
from cyber_worker.automation import run_trace
from cyber_worker.automation import walk as walking
from cyber_worker.automation.agent import flip_pages, keep_scrolling, listed_refs, named_app, registry
from cyber_worker.automation.agent.base import (
    Display,
    LiveCancelled,
    LiveError,
    Rect,
    WindowGone,
)
from cyber_worker.automation.agent.capture import (
    record_title,
)
from cyber_worker.automation.agent.clock_seek import seek_instead
from cyber_worker.automation.agent.common import (
    HOLD_NOTE,
    device_used,
    remember_viewed,
    submits,
    window_share,
)
from cyber_worker.automation.agent.context import TaskState, Turn
from cyber_worker.automation.agent.draft import hand_draft
from cyber_worker.automation.agent.guards import consent, scene
from cyber_worker.automation.agent.guards.chain import Guards
from cyber_worker.automation.agent.guards.progress import came_to_nothing
from cyber_worker.automation.agent.guards.screen import REREAD
from cyber_worker.automation.agent.guards.typing import (
    typed_stale,
    typed_unseen,
)
from cyber_worker.automation.agent.jobs import (
    THOUGHT_CHARS,
)
from cyber_worker.automation.agent.notice_cards import body_of, buttons_of
from cyber_worker.automation.agent.recording import (
    Recording,
)
from cyber_worker.automation.agent.rethink import second_opinion
from cyber_worker.automation.agent.shown_cards import shown_cards
from cyber_worker.automation.agent.state import (
    Run,
    fallback_objective,
    history_words,
    retro,
)
from cyber_worker.automation.agent.tools import ask_form, attachment, console, publish, qr_login, run_agent, touch_gestures
from cyber_worker.automation.agent.tools import control as _control  # noqa: F401  登记交差、提问、交给审核这几个工具
from cyber_worker.automation.agent.tools.workflows import (  # noqa: F401
    MOVE_KEYS,
    MOVES_ONLY,
    WORKFLOW_NAME,
    just_moves,
    replay_note,
    uses,
)
from cyber_worker.automation.agent.whole_list import read_instead
from cyber_worker.automation.io.android import mirror
from cyber_worker.engine import choice, evidence, growth, planner
from cyber_worker.engine import grit as effort
from cyber_worker.engine.chat import Hunch, wanted_length
from cyber_worker.engine.links import complete_links
from cyber_worker.engine.planner.tools import traits
from cyber_worker.engine.ports.llm import LLMError, cancel_on, meter_on
from cyber_worker.engine.voice import left_out, urgent
from cyber_worker.engine.voice.health_figures import drug_question
from cyber_worker.engine.voice.humanize import STICKER_MARK, plain, without_mark

LINGER = 0.5  # 做完以后虚拟屏再留多久，让最后一帧是结果


WARM_WAIT = 15.0  # 要开程序时，先建的虚拟屏最多再等它多久


# 一句话里有这些字，多半要动手：先把虚拟屏建上（问问题、聊天不建）
_HANDS = re.compile(r"打开|启动|玩|点击|点开|点一下|按一下|发(?:给|送|一条|消息)|回复|搜|填|输入|算一下|计算"
                    r"|查一下|关掉|关闭|删掉|删除|改成|下载|上传|播放|登录|拼好|下棋|用.{1,8}(?:算|搜|发|打开|填|写)")


SINGLE_PRESSES = 4  # 连着单按这么多下（多是游戏），提醒一次可以一次规划几步


BATCH_HINT = ("已经一下一下做了好几次。接下来几步都确定时（要点哪、要按什么、要输入什么都已经看得到、想好了），"
              "用 steps 一次连着做完，做到下一个要看结果才能定的地方为止；拿不准、上一步没起作用时一步一步来，"
              "先弄清为什么没起作用，别换着键乱按")


HISTORY = 6  # 记住最近几轮对话，「再来一个」才听得懂


IDLE_WAIT_MAX = 120.0  # 没开程序时一次最多等几秒
AGENT_STEPS = 60  # 模型一次任务问到这么多次以后，要一直有进展才接着问：读长评论要翻很多次；原地打转由 _Stuck 拦


AGENT_STEPS_MAX = 200  # 有进展也到此为止


PROGRESS_WITHIN = 10  # 最近这么多次里看到过新东西（新的字、新走到的格子）就算还有进展


SLOW_READ = 5.0  # 读一次画面超过这么多秒，就在运行记录里记下慢在哪一段


ANSWER_WAIT = 600.0  # 问了用户，最多等多久


_EXPR = re.compile(r"(\d+(?:\.\d+)?)\s*([+\-*/×÷xX])\s*(\d+(?:\.\d+)?)")


# 一看就要动手的：不走闲聊的短路，直接按完整流程想
_INPUT = re.compile(r"(?i:https?://)|(?i:\.(?:mp4|mov|mkv|webm|avi|m4v))\b")  # 链接、视频文件：格式上就看得出要动手


# 接着上一件事说的：「再算21~50」「接着做」「然后发给张三」「那换成 B 口」
_GO_ON = re.compile(r"^\s*(?:再|接着|继续|然后|还|顺便|那|也|又)|再(?:来|做|算|查|发|开|点|试|弄|搞|跑)")


# 上一件事留着的画面和这件事无关：不读它（一大页网页要读二十多秒，还会把无关的字混进来）
KEPT_NOTE = ("屏上还开着上一件事留下的画面，和这件事无关，没有给你看。要用网页、程序就直接 open；"
             "真要看留着的那个画面就用 read，看到了再动手")


def goes_on(text: str, last_was_task: bool) -> bool:
    """上一件是动手干活的，这句又像接着说的：交给完整的规划接着做，不走闲聊短路（短路会直接心算、编个结果给你）。"""
    return last_was_task and bool(_GO_ON.search(text))


OFF_SCREEN = traits.having(screen=False)  # 不用虚拟显示器的：后台、聊天、查询


def tasky(text: str, operations=()) -> bool:
    """格式上就看得出要动手：带链接、视频文件，或者点了现成工作流的名字。别的（打开、算、记住、改设置……）
    交给闲聊短路按意思判断，它判断要动手会转回来；关键词会误判（「几点开始」里有「点开」）。"""
    if wanted_length(text):  # 要写长文（「1500字的故事」）：内容里提到程序、软件也是写作，先走闲聊短路
        return False
    if _INPUT.search(complete_links(text)) or "附图：截图编号 " in text or "（附件：" in text:  # 发来了图、文件：要先看
        return True
    return any(op.name and op.name in text for op in operations)


LOOKING = frozenset({"see_image", "glance", "capture_desktop",
                     "finish", "fail", "ask_user", "show", "use_skill", "read_result", "wait_agent"})


def looks_only(text: str) -> bool:
    """发来了图：先当聊天看图（页面写「思考中」），模型要动手了才算干活（LOOKING 以外的工具）。"""
    return "附图：截图编号 " in text


def with_sticker(answer: str, sticker: dict | None) -> str:
    """最近的对话里记上发了哪张表情包（图上的字）、放在哪，模型下一句知道自己刚发过什么。"""
    if not sticker or not sticker.get("src"):  # 没发图（只是问要不要下模型）
        return without_mark(answer)
    said = f"（发了表情包「{sticker.get('alt', '')}」）"
    if STICKER_MARK in answer:
        return answer.replace(STICKER_MARK, said).strip()
    return f"{answer}{said}".strip()


def own_words(run: Run) -> list[str]:
    """这件事里用户自己说的话：审核交过来去发的，text 是程序写的指令，不算。"""
    said = run.said or [run.text]
    return [x for x in said if x != run.text] if run.review_item else said


def past(snapshot: dict) -> dict:
    """做完的任务留进聊天记录的样子：画卡片和回答用得上的，不要光标轨迹、框这些只给直播窗用的。"""
    keep = ("name", "think", "action", "hit", "failed")
    return {**snapshot, "live": False, "marks": [], "window": None, "ops": [],
            "steps": [{k: s[k] for k in keep} for s in snapshot["steps"]]}


def parse_sum(text: str) -> tuple[str, str, str] | None:
    """从一句话里认出算式：（第一个数, 运算符, 第二个数）。认不出返回 None。"""
    m = _EXPR.search(text)
    return (m.group(1), m.group(2), m.group(3)) if m else None


AUTO_WORKFLOW_TOOLS = (planner.STEP_TOOLS - {"open"}) | {"steps"}  # 在画面上动手的：第一次动手时还没工作流就自动开始记


def auto_workflow(tool: str, st: TaskState, run: Run) -> bool:
    """还没工作流就在画面上动手：开始新建一个（名字用卡片上的目标），返回 True。
    回放过、存过（接着当前画面做）或在浏览网页（看完就答，没有下次要回放的固定步骤）时不记。"""
    if st.building or tool not in AUTO_WORKFLOW_TOOLS or run.one_off:
        return False
    if any(x.startswith(("回放工作流", "保存工作流", "记下了步骤")) or (x.startswith("打开 http") and "失败" not in x)
           for x in st.done):
        return False
    st.building = (run.objective or fallback_objective(run.shown or run.text))[:planner.GOAL_MAX] or "新工作流"
    return True



def _stopped(run) -> dict:
    """叫停时的收尾：回答已经写好了就一起给，不让它白写。"""
    if run.draft:
        return {"status": "stopped", "note": f"已停下。这是停之前写好的：\n\n{hand_draft(run)['note']}"}
    did = "、".join(s.name for s in run.steps[-5:] if not s.failed)
    return {"status": "stopped", "note": f"已停下。停之前做了：{did}" if did else "已停下，还没做什么。"}


class AgentLoop:
    """LiveRunner 的一部分（mixin）：主循环：一件事从头到尾，每一步问模型、过守卫、交给工具、核对交差"""

    def _end(self, run: Run, status: str, **fields: str) -> None:
        self._w.secrets.clear()  # 保密内容只在这件事里用：做完（停下、出错）就扔掉
        if run.clipboard is not None and self.clipboard is not None:  # 这件事动过剪贴板：用户原来的放回去
            with suppress(Exception):
                self.clipboard[1](run.clipboard)
            run.clipboard = None
        with self._lock:
            self._finish_step(run)
            run.status = status
            for k, v in fields.items():
                setattr(run, k, v)
            run.ended = time.monotonic()
            me = self._w
            me.ended_at = run.ended
            self.version += 1
            picks, run.picks = run.picks, []
        for about, title, said in picks if self.chose is not None else ():  # 做完了才学偏好（记忆更新跟在回答后面）
            try:
                self.chose(about, title, said)
            except Exception:  # noqa: BLE001 —— 学不到偏好不影响这件事
                traceback.print_exc()
        said = [t["you"] for t in run.talk if not t.get("answer")]
        about = choice.situation_of(run.text) if not picks and said else ""
        if about and self.overruled is not None:  # 只发来链接、照偏好做了没问，你中途又改了：这个偏好作废，下次重新问
            try:
                self.overruled(about, "；".join(said))
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _earn_if_done(self, run: Run, workflow_id: str, outcome: str | None, answer: str) -> None:
        """交了差不等于办成了（「打不开，没有标题」也是交差）：结果判定（outcome judge）说办不成的不给修为。
        交差时没判过就在后台判一次，不耽误回答；判不了照给。"""
        judge = self.quick_judge or self._judge
        if outcome is not None or judge is None:
            if outcome != "not_possible":
                self._earn(run, workflow_id)
            return
        goal = "；".join(run.said or [run.text])

        def go():
            got = self._ask_aside(judge, goal, answer)
            if got != "not_possible":
                self._earn(run, workflow_id)
            elif self._record:  # 审计页把它列成「没办成」
                self._record({"outcome_of": run.id, "outcome": got})
        self._background("live-earn", go, otherwise=lambda: self._earn(run, workflow_id))  # 一直没空判：照给

    def _earn(self, run: Run, workflow_id: str) -> None:
        """做成了：把这件事做了什么交给 growth 算修为（按难度、防刷），给了多少记在 run.xp 上。"""
        work = growth.Work(
            asks=[{k: a.get(k) for k in ("tool", "args", "steps", "failed", "idle")} for a in run.asks],
            job_seconds=sum(s.sec or 0 for s in run.steps if s.progress is not None),
            asked_user=any(a.get("tool") == "ask_user" for a in run.asks),
            corrected=any(not t.get("answer") for t in run.talk),
            used={workflow_id.split("/")[0]} if workflow_id else set())  # 用了的工作流：「应用/workflows/名字」
        try:
            run.xp = self.growth(work, run.text, run.id)
        except Exception:  # noqa: BLE001 —— 记不上修为不影响这件事本身
            traceback.print_exc()

    def _warm(self, run: Run, held: dict) -> None:
        """要动手的事：模型想第一步的同时先把虚拟屏建好（建屏要一两秒），它一决定打开程序就能开，直播窗早点出来。
        只是聊天、问问题的不建（_HANDS 认不出要动手就不建）。"""
        if self._agent_tools is None or not _HANDS.search(run.text) or "display" in held:
            return

        def go():
            try:
                display, driver = self._agent_tools()
                held["display"] = display  # 收尾照样关掉：没用上也不会留着
                held["warm"] = (display, driver, display.start())
            except Exception:  # noqa: BLE001 —— 先建没建成，打开程序时照原样再建
                held.pop("warm", None)

        held["warming"] = threading.Thread(target=go, daemon=True, name="live-warm")
        held["warming"].start()

    def _tools(self, held: dict):
        """要开程序了：上一件事留下的虚拟显示器、先建好的就用它，没有再现建。"""
        if "display" in held and "target" in held:
            return held["display"], held["target"]
        if "warming" in held:
            held.pop("warming").join(WARM_WAIT)
        warm = held.pop("warm", None)
        if warm:
            held["warm_for"], held["warm_screen"] = warm[0], warm[2]
            return warm[0], warm[1]
        return self._agent_tools()

    def _show(self, run: Run, held: dict, stop: threading.Event, display: Display, target) -> Rect:
        """开虚拟屏、开始往页面送画面。先建好了、上一件事留下的就不再建。"""
        if held.get("display") is display and "screen" in held:  # 留着的屏：位置重新问（别的屏开关时系统可能挪了它）
            screen = held["screen"] = display.bounds() if hasattr(display, "bounds") else held["screen"]
        else:
            held.update(display=display, target=target)
            screen = held.pop("warm_screen", None) if held.get("warm_for") is display else None
            screen = held["screen"] = screen or display.start()
            held["owner"] = self._w
            held["pump"] = threading.Thread(target=self._pump, args=(display, stop, held), daemon=True, name="live-frames")
            held["pump"].start()
        with self._lock:
            run.live = True
            run.screen = screen
            self._w.driver = target
            self._w.shows = True  # 先做过后台任务（下载）、现在上屏动手了：画面又要送给它，不然直播窗一直空着
            self.version += 1
        self._record_task(run, display)  # 从头录：第一步「打开……」和它的字幕也在里面
        return screen

    def _work(self, run: Run) -> None:
        with self._lock:  # 用到才开的虚拟屏、程序、取画面的线程；上一件事留下的接着用
            held, self._kept = self._kept or {}, None
        held["owner"] = self._w  # 留着的屏：画面从现在起送给这个帮手
        self._w.driver = held.get("target")
        stop_frames = held.setdefault("stop", threading.Event())
        ending: dict = {"status": "done"}
        crash = ""
        hang_up = cancel_on(self._cancel)  # 叫停了：正在等的模型回答马上断开，不等它把这一步想完
        hang_up.__enter__()
        metered = meter_on(lambda state, tps: self._speed(run, state, tps))  # 这件事里问模型的出字速度：卡片最底下一行
        metered.__enter__()
        try:
            parts = parse_sum(run.text)
            if run.workflow and self._agent_tools is not None:  # 点名的工作流：照存好的步骤做，不经过模型
                ending.update(self._named(run, held, stop_frames))
            elif self._plan is not None and self._agent_tools is not None:  # 做什么、开什么程序都由模型按这句话决定
                ending.update(self._agent(run, held, stop_frames))
            elif parts is None:
                raise LiveError("现在还没接模型，只会用计算器做算术", "试试：打开计算器算一下 1+1")
            else:
                step = self._begin(run, "查找现成工作流", "先看看有没有能复用的工作流")
                workflow_id = self._library.find(WORKFLOW_NAME)
                step.name = f"找到现成工作流「{WORKFLOW_NAME}」" if workflow_id else "没有现成工作流，要新建"
                self._touch()
                screen = self._show(run, held, stop_frames, *self._make())
                ending.update(self._reuse(run, screen, held["target"], workflow_id, parts) if workflow_id
                              else self._build(run, screen, held["target"], parts))
            if "display" in held:
                self._sleep(LINGER)
        except LiveCancelled:
            ending = _stopped(run)
        except LiveError as e:
            if self._cancel.is_set():  # 叫停时断开了模型请求：这是停下，不是出错
                ending = _stopped(run)
            elif run.draft:  # 回答写好了，改的时候模型超时、出错：交写好的那份
                ending = {"status": "done", **hand_draft(run)}
            else:
                ending = {"status": "failed", "error": str(e), "hint": e.hint}
        except Exception as e:  # noqa: BLE001 —— 后台线程，任何错误都要让页面知道，不能一直转圈
            crash = self._seal(crashes.summary(e))
            traceback.print_exc()  # 意外的错：完整的报错打到运行 studio 的终端里，好查是哪一行
            ending = {"status": "failed", "error": "程序出了点意外，这件事没做完",  # 原始报错只在终端里，聊天框说人话
                      "hint": "再试一次；还不行就告诉开发者，详细的出错信息在运行工作室的终端窗口里。"}
        hang_up.__exit__(None, None, None)
        metered.__exit__(None, None, None)
        self._stop_jobs()  # 这件事结束：后台任务一律停掉，不留孤儿进程
        run_agent.leave(self.agents, run)
        self._quiet_programs()  # 程序的声音不再往录像里送（程序本身照常放声音）
        if run.capture is not None and ending["status"] != "stopped":  # 正在念的那句接着录进去；叫停的不念了
            self.closing[run.id] = run.capture
        capture, run.capture = run.capture, None  # 这件事的录像：等最后的字幕打完再停（见下面 _tail）
        reason = None if ending["status"] == "done" else "停掉了"
        # 没做成时的最后一帧：没有录像、录像被清掉以后，审计页和反馈还看得到。用过保密内容的不留
        unsolved = ending["status"] == "failed" or ending.get("outcome") == "not_possible"
        frame = self._w.frame if unsolved and "display" in held and not self._w.secrets else None
        window = window_share(held.get("target"), held.get("screen")) if frame else None
        used = device_used(held.get("target"))
        if capture is None:
            self._drop_scene(self._w)  # 它的直播场景：没在录就直接关
        with self._lock:
            slot_free = self._kept is None  # 几个帮手同时做完：只留一块（下一件事接着用），别的关掉
        if self.keep_display and "screen" in held and slot_free:  # 设置里要保留：虚拟显示器和上面的程序都留着，下一件事接着用
            ending["kept"] = True
            with suppress(Exception):  # 启动了却没接上窗口的程序留着没用：关掉（收尾出错不盖住结果）
                getattr(held.get("target"), "drop_strays", lambda **_: None)(keep_borrowed=True)  # 借来的窗口留在直播窗里
                getattr(held.get("target"), "tidy_pages", lambda: None)()  # 浏览器只留正在看的一页
            with self._lock:
                self._kept = held
        elif capture is None:
            self._close(held)
        self._close_ask(run)
        self._last_was_task = run.task
        if self._w.secrets:  # 留下的记录（日志、对话记录、事后总结经验）只剩代号；给你的回答里密码写成圆点
            run.trace, run.retro, run.asks = self._seal(run.trace), self._seal(run.retro), self._seal(run.asks)
            ending = {k: self._reveal(self._seal(v)) if isinstance(v, str) else v for k, v in ending.items()}
        # 页面照排版画（小标题、加粗、提示框），所以 note 原样交给页面；录像字幕、通知、记给模型的历史用去掉标记的纯文字
        answer = (plain(ending.get("note") or "") or ending.get("error")
                  or ("（这件事中途被停下了）" if ending["status"] == "stopped" else ""))
        if capture is not None:  # 录到最后的字幕（做完了、回答）打完再停，场景和不留的屏也等录完再关
            close_after = None if ending.get("kept") else held
            shown = answer if ending["status"] != "failed" else "。".join(  # 和页面字幕打的一样：没做成 = 原因 + 怎么办
                x for x in (str(ending.get("error") or "").rstrip("。."), ending.get("hint")) if x)
            title = self._seal(record_title(run.shown or run.text, run.objective or self._w.title))  # 录像名：先用模型定的目标
            prompts = any(run.exchanges)
            trace = (run_trace.build(run, run.recorded, ending["status"], answer, prompts),
                     run.exchanges if prompts else [])
            threading.Thread(target=self._bound(self._w, self._tail, capture, reason, shown, close_after, title, trace,
                                                run.id),
                             daemon=True, name="record-tail").start()
        if self._record and run.asks:
            with suppress(Exception):  # 记不上不影响这件事本身
                self._record({"id": run.id, "text": run.text, "status": ending["status"],
                              "title": self._seal(run.objective or self._w.title or ""),
                              # 录像比这件事晚开始几秒：每一步的时刻减去它就是录像里第几秒
                              **({"recorded": round(run.recorded - run.began, 1)} if run.recorded is not None else {}),
                              **({"frame": frame} if frame else {}), **({"window": window} if window else {}),
                              **({"crash": crash} if crash else {}), **used,
                              "sec": round(time.monotonic() - run.began, 1),
                              "answer": answer, "asks": run.asks, "checks": run.checks,
                              **{k: ending[k] for k in ("outcome", "hint") if ending.get(k)},
                              "facts": [vars(f) for f in run.facts], "facts_refused": run.facts_refused,
                              # 问过的选择题（推荐的是哪项、你挑了哪项）：事后看猜得准不准
                              **({"choices": run.choices} if run.choices else {})})
        said = with_sticker(answer, ending.get("sticker")) + shown_cards(run.cards)
        if ending["status"] == "failed":  # 只记原因的话，模型读历史会当成这件事已经交出去、还在做
            said = f"（没做成：{said.rstrip('。.')}）"
        self._history = [*self._history, (history_words(run), said)][-HISTORY:]
        if run.asks:
            self._free_context(run.text)
        if self._learn and ending["status"] == "done" and (words := own_words(run)):
            self._background("live-learn", self._learn, words)
        if self._lessons and ending["status"] in ("done", "failed"):  # 复盘不复盘由它看（走了弯路、或者给过经验要查对不对）
            goal = "；".join(run.said or [run.text])
            self._background("live-lessons", self._lessons, goal, retro(run))
        self._drop_point(run)  # 先删再发结果：断在这中间也不会把做完的事又做一遍
        outcome = ending.pop("outcome", None)
        if ending["status"] == "done" and outcome != "not_possible":
            self._tick_parts(run)
        earns = ending["status"] == "done" and run.task and self.growth is not None
        workflow_id = str(ending.get("workflow_id") or run.workflow_id or "")  # 工作流编号收尾时才写进 run
        stopped = ending["status"] == "stopped"
        shown = without_mark(answer)
        with self._lock:
            cards = [*(c for c in run.cards if id(c) not in run.pushed),  # 问你时已经发过去的不再发
                     *([run.auto_show] if run.auto_show is not None else [])]
        snap = getattr(self, "card_snap", None)  # 有图形积木的卡片截成图（和助手窗口一模一样）
        # 推到聊天软件：卡片也转过去
        body, images, videos, attached = body_of(shown, cards, self.video_dir, self.capture_dir, snap=snap)
        reply_body = body_of(shown, cards, self.video_dir, self.capture_dir, sent=True, snap=snap)[0]
        self._emit("end", run_id=run.id, task=run.task, status=ending["status"],
                   title=run.objective or fallback_objective(run.shown or run.text), text=shown,
                   body=body, reply_body=reply_body, images=images, videos=videos, attachments=attached,
                   buttons=buttons_of(cards), seconds=round(time.monotonic() - run.began),
                   **({"sticker": ending["sticker"]} if ending.get("sticker") else {}))
        if run.auto_show is not None:  # 找到很多处、模型没给用户看：自动放按出场分段的拼图
            with self._lock:
                run.cards.append(run.auto_show)
                run.auto_show = None
        self._end(run, ending.pop("status"), **ending)  # 收尾干净了才告诉页面结束
        if earns:  # 页面先画出「做完」那一行，经验珠才有地方飞
            self._name_worker(run, ended=True)
            self._earn_if_done(run, workflow_id, outcome, answer + shown_cards(run.cards))  # 内容在卡片里也算给了
        # 按开始排；end = 做完的时候：页面重画时结果放在它真正结束的位置（几件同时干，先做完的排前面）
        self._keep({"kind": "run", "run": past(run.snapshot()), "end": run.ended or time.monotonic()}, at=run.began)
        for fn in run.at_end:
            with suppress(Exception):  # 这件事已经交差了，收尾动作出错不影响下一件
                fn()
        self._next(stopped)
        if run.status == "done" and not run.one_off:
            self._offer_next(run.id, run.text, run.trace)
        self._after_run(bool(run.asks))

    def _close_ask(self, run: Run) -> None:
        """上一次问完模型以后动手用了多久、做了什么，补进那一条。"""
        if self._acting is None or not run.asks:
            return
        began, had, stepped = self._acting
        self._acting = None
        made = run.steps[stepped:]
        did = run.trace[had:]
        run.asks[-1].update(act=round(time.monotonic() - began, 1), did=[x[:200] for x in did],
                            steps=[x.name for x in made], failed=any(x.failed for x in made),
                            # 没做成的几步（失败的、按了画面没变的）：修为和「什么都没做成」只算其余的
                            idle=sum(x.failed for x in made) + sum(map(came_to_nothing, did)))
        record = [x.record for x in made if x.record]
        if record:
            run.asks[-1]["record"] = record

    @staticmethod
    def _close(held: dict) -> None:
        """关掉虚拟显示器和这次自己开的程序（程序先放回原处）。"""
        for quiet in (lambda: "target" in held and held["target"].close(), lambda: "stop" in held and held["stop"].set(),
                      lambda: "pump" in held and held["pump"].join(1), lambda: "display" in held and held["display"].stop()):
            try:
                quiet()
            except Exception:  # noqa: BLE001, S110 —— 收尾出错不能盖住任务本身的结果
                pass

    def return_borrowed(self) -> list[str]:
        """借来的窗口放回用户的屏幕：留着的屏上的，和各帮手手上的。返回放回去的程序名。"""
        with self._lock:
            drivers = [(self._kept or {}).get("target"), *(w.driver for w in self._workers.values())]
        names: list[str] = []
        for d in {id(d): d for d in drivers if d is not None and hasattr(d, "return_borrowed")}.values():
            names += d.return_borrowed()
        return names

    def sounding_pids(self) -> set[int]:
        """助手手上所有可能出声的程序：各帮手开的、借的、在玩的游戏，投着屏的手机，还有留着给下一件事用的。"""
        with self._lock:
            workers = list(self._workers.values())
            drivers = [(self._kept or {}).get("target"), *(w.driver for w in workers)]
        pids = mirror.own_pids() | {int(p) for w in workers for p in w.own_sound}
        for d in drivers:
            pids |= getattr(d, "held_pids", set)()
        return pids

    def has_borrowed(self) -> bool:
        with self._lock:
            drivers = [(self._kept or {}).get("target"), *(w.driver for w in self._workers.values())]
        return any(getattr(d, "borrowed", lambda: [])() for d in drivers if d is not None)

    def release(self) -> None:
        """不再保留了（设置关掉、工作室退出）：上一件事留下的虚拟显示器和程序现在就关。正在做的那件做完会照设置收尾。"""
        with self._lock:
            kept, self._kept = self._kept, None
        if kept:
            self._close(kept)

    def _agent(self, run: Run, held: dict, stop: threading.Event) -> dict:
        """模型一步一步决定，这里照做并把结果（含失败）告诉它：走一步看一步，错了它换办法。
        步数和重复次数的上限在这里，不靠模型自觉。"""
        st = TaskState(held, stop, run.trace)  # 这件事的状态：主循环和工具都改它
        done, viewed = st.done, st.viewed  # 同一份：收尾时整理经验；看过的字翻走了也还记得
        before: set[str] = set()  # 上一步画面上的编号：这一步新出现的要标出来
        st.driver, st.screen = held.get("target"), held.get("screen")
        # 留着的屏：等第一次真要在屏上动手时才打开直播窗、开始录像（下载、视频分析这类后台活从头到尾不开，免得窗口闪一下）
        st.unshown = st.driver is not None and "display" in held and st.screen is not None
        self._warm(run, held)
        if run.resumed is not None:
            st.pick_up(run.resumed)
            self._begin(run, "接着做", "刚才程序重启了，从断的地方接着做")
        if run.lead:  # 点名的工作流做到一半交过来的：从它停下的地方接着做
            done.extend(run.lead)
        if (not (run.unattended or run.one_off or run.hunch or run.resumed)
                and (now := urgent.first_words(run.text, self.is_urgent))):
            with self._lock:  # 急症等不了查资料：这句马上出现在页面上，然后照常往下做
                run.urgent, self.version = now, self.version + 1
            self._emit("reach", text=now, sticker=None, to_chat=self._from_chat)  # 从聊天软件来的，那边也马上说
        operations = () if run.one_off else tuple(self._library.operations(run.text))  # 一次性的活：不给它看、不让它挑现成工作流
        careful = False
        if (self._chat is not None and not (run.resumed or run.hunch or run.intent or run.post or run.lead)
                and not tasky(run.text, operations) and not goes_on(run.text, self._last_was_task)):  # 看着像闲聊、提问：先走短路
            answer = self._chat(run.text, tuple(self._history), self._persona)
            if isinstance(answer, Hunch):  # 要动手（拿不准的先把印象说出来）：切去干活，读懂的意思一起带过去
                careful = answer.careful
                with self._lock:
                    run.hunch, run.intent = "" if run.urgent else answer.text, answer.intent
                    self.version += 1
                if st.unshown and not answer.screen:
                    st.skip_kept = True
                    done.append(KEPT_NOTE)
            elif answer:
                done.append("直接回答（不用操作电脑）")
                sticker = getattr(answer, "sticker", None)
                return {"note": str(answer), **({"sticker": sticker} if sticker else {})}
        if not (run.intent or run.resumed) and left_out.picks_again(run.text, [said for _, said in self._history[-3:]]):
            done.append(left_out.LOOK_BACK)  # 没经过闲聊那条路的，也提醒它回原来的材料里看
        if run.urgent:
            done.append(f"已经先告诉用户：「{run.urgent}」。尽快交差：开头还是打 120，后面只写等救护车时做什么、"
                        "带什么去，最多查一次")
        run.careful = run.careful or careful or drug_question(run.text)
        if careful and not run.urgent:
            done.append(planner.CAREFUL)
        if run.intent and run.resumed is None:
            done.append(f"{planner.READ_AS}{run.intent}（当线索：对照用户原话和手头的东西，对得上就直接做，不再问一遍）")
        if run.hunch and run.resumed is None:
            done.append(f"{planner.SAID_FIRST}「{run.hunch}" + (planner.DO_NOW if careful else (
                "」（还没查）。现在就去查，查清楚再回答，不要再问用户要不要查；"
                "刚才说了印象、和查到的不一样就直说刚才记错了")))
        if not looks_only(run.text):
            with self._lock:  # 走到这里就是要认真做的事（一看就要动手，或者闲聊短路交回来了）：告诉页面
                run.task = True
                self.version += 1
            self._working(run)
        looked = False  # 「查工作流」这一步：真要动手才显示，打个招呼不用
        st.rec = Recording()  # 这次新建走过的每一步：存下来就是用户在应用页看到的工作流
        guards = Guards(effort.tries(self.grit))  # 打转、卡住、第几次尝试、题目变了……
        steers = st.steers
        st.ready = st.driver is not None  # 留着的程序：开着就能接着做
        doubted: set[str] = set()  # 提醒过「这个数没读到」的：再坚持就照做
        singles = 0  # 连着几次「问一次、做一下」
        thoughts: list[str] = []  # 前几步模型自己想的（换场时清掉：上一题的想法不带到新题）
        self._map = walking.Map()  # 只看得到眼前的画面时，程序替模型记地图

        def made_up(one: dict) -> bool:
            old = typed_stale(one, st.variables, run.text, steers)
            if old and old not in doubted:
                doubted.add(old)
                done.append(f"用户后来说了「{steers[-1]}」，要输入的「{old}」还是改之前的内容，这一步先没做。"
                            "按用户新说的输入；用了变量就在 type 里带 inputs 把它改掉")
                return True
            read = [run.text, *steers, *done, *viewed, *(x for p in self._history for x in p)]
            new = [] if console.active(st.driver) else [n for n in typed_unseen(one, st.variables, read) if n not in doubted]
            if new:
                doubted.update(new)
                done.append(f"要输入的 {'、'.join(new)} 在这次读到的内容里没有，这一步先没做。"
                            "回到画面看清楚真实的内容再输入；还在加载就等一等（wait_for）")
            return bool(new)

        news = (0, 0)  # 上次有进展时：看过多少字、走过多少格
        fresh_at = 0
        for asked_times in range(AGENT_STEPS_MAX):
            self._check()
            now = (len(viewed), len(self._map.visited))
            if now[0] > news[0] or now[1] > news[1]:
                news, fresh_at = (max(now[0], news[0]), max(now[1], news[1])), asked_times
            if asked_times >= AGENT_STEPS and asked_times - fresh_at > PROGRESS_WITHIN and not self._running_jobs():
                break  # 问了很多次，最近又一直没有新东西：不是还在往前走，是在耗
            if self._quiet_job():  # 后台在跑、你没说话、也没有完成通知：程序自己等，不问模型「要不要等」（每次省一问）
                waited = self._wait_agent(run, None)
                if waited.startswith("等了"):  # 等满了还没做完：把进度告诉模型，它决定接着等还是怎样
                    done.append(waited)
            new_words = self._take_steers()
            steers += new_words
            done.extend(f"用户刚补充：{w}" for w in new_words)  # 中途纠正也是弯路：做完复盘时看得到在哪一步说的
            run.said = [run.text, *steers]
            self._close_ask(run)
            self._save_point(run, st)
            looking = time.monotonic()
            # 后台任务在跑（游戏）：画面归它，模型这时只等、回话、叫停，不给它看画面上的字（窗口里的局数、分数常是旧的）
            self._wire(run, st.driver)
            reads = st.driver and st.ready and not self._running_jobs() and not (st.skip_kept and st.unshown)
            lost = False
            try:
                seen = tuple(st.driver.elements()) if reads else ()
                if seen and (table := getattr(st.driver, "table_rows", list)()):
                    run.screen_table.add(table, run.steps[-1].name if run.steps else "")
            except WindowGone as e:  # 窗口没了：告诉模型，由它问用户要不要重新借，不把这句话原样甩给用户
                seen, lost = (), True
                self._window_gone(run, st, e)
            if st.driver is not None and st.screen is not None and not st.unshown and not lost:
                self._window_box(run, st.driver, st.screen)
            remember_viewed(viewed, seen)
            self._note_downloads(run, done, seen, st.driver)
            moved = guards.acted_on_screen()
            run.screen_cards.look(seen, getattr(st.driver, "groups", dict)(), run.steps[-1].name if run.steps else "", moved)
            look = self._look_now(st.driver) if moved and seen else None  # 刚动过手：截一张，打转和换场都按它比
            guards.after_look(done, seen, (self._map.pos, self._map.head) if self._map.on else None,
                              run.steps[-1].name if run.steps else "", look)
            if guards.attempts.n != run.attempt:  # 刚才那下有进展：卡片上的尝试次数马上回到 1
                with self._lock:
                    run.attempt = guards.attempts.n
                    self.version += 1
            self._scene_change(run, st.driver, done, thoughts, guards, moved, look)
            refs = {r for r, _ in seen}
            fresh = frozenset(refs - before) if before else frozenset()  # 第一眼全是新的，不用标
            before = run.told_refs = frozenset(refs)
            if not self._running_jobs():  # 后台任务在跑：那一步还在做（页面照旧显示游戏），回插话的「思考中」在头像气泡上
                self._phase(run, "think")
            thinking = time.monotonic()
            jobs = self._job_situation(done)
            if run.final and not new_words and not self._running_jobs():
                # 后台的视频搜索已经把你问的答出来了：直接交差（卡片照常放），省一问（十几到几十秒）
                d, run.final = planner.Decision("", "finish", {"result": run.final}), ""
            elif not new_words and (sure := named_app.next_step(run.text, self._apps_here(), done)
                                        or consent.agree(seen, st.driver, done)):
                d = sure
            else:
                d = self._plan_or_wait(run, st.building, st.variables, done, guards.mark(seen), operations, steers, st.driver,
                                       viewed, fresh, thoughts, new_words, jobs, guards.zooms)
            decided = time.monotonic()
            run.asks.append({"at": round(decided - run.began, 1), "read": round(thinking - looking, 1),
                             "think": round(decided - thinking, 1), "gear": getattr(self._plan, "gear", ""),
                             "llm": getattr(self._plan, "stats", None) or {},
                             **({"sent_back": [x[:200] for x in why]} if (why := getattr(self._plan, "sent_back", None)) else {}),
                             "tool": d.tool if d else "", "thought": (d.think if d else "")[:200],
                             "args": run_trace.brief_args(d.args) if d else {},
                             **({"window": at} if (at := window_share(st.driver, held.get("screen"))) else {})})
            if thinking - looking > SLOW_READ:  # 读画面太慢：记下慢在哪一段（合计减去这些就是读完以后的收尾）
                run.asks[-1]["slow"] = dict(getattr(st.driver, "read_parts", None) or {})
            run.exchanges.append(getattr(self._plan, "prompts", None) or [])
            with suppress(AttributeError):  # 用过就清：下一回没问模型（等后台任务）时不会把这一问的又记一遍
                self._plan.prompts = None
            self._acting = (decided, len(done), len(run.steps))
            self._check()
            run.retro += done[run.retro_at:]
            run.retro_at = len(done)
            if d is not None:
                run.retro.append(f"想：{d.think}" + (f"（回用户：{d.reply}）" if getattr(d, "reply", "") else ""))
            if new_words and d is not None:  # 模型想完了这几句插话：回了就给最后一句（页面冒在头顶），都标上有结果了
                self._settle_talk(run, getattr(d, "reply", ""), new_words[-1])
            self._phase(run, "act")
            if d is None:
                raise LiveError("模型没有给出能做的下一步", "换个说法再试一次。")
            seen = listed_refs.with_listed(d.args, seen, st.driver)
            self._objective(run, d)
            renamed = self._strategy(run, d, done)
            if run.publish == publish.HOLD and self.review_card:  # 改过的话，卡片上摆的是审核里现在的样子
                run.post = self.review_card(run.review_item) or run.post
            d = publish.gate(run, d, seen)  # 分享窗口里点的：按发布之前先问用户
            if publish.wanted(d.args.get("options") or []) and (unsaved := publish.unsaved(run)):
                done.append(unsaved)
                continue
            if wrong := attachment.before_submit(self, run, d, seen, st.driver):
                done.append(wrong)
                continue
            tries, hold = guards.before_act(d, done, renamed, seen)
            if tries != run.attempt:
                with self._lock:
                    run.attempt = tries
                    self.version += 1
            if hold:  # 题目变了还原样再做一遍：先不做，让它看清现在的题目
                done.append(hold)
                continue
            self._await_marks(run)  # 模型想下一步的时候标注还在走：标完再动手、再交差
            a = d.args
            if not run.task and d.tool not in LOOKING:  # 看完图真要动手了：这才算干活（页面换成「规划中」，做成才有修为）
                with self._lock:
                    run.task = True
                    self.version += 1
                self._working(run)
            if d.tool == "open" and a.get("background") and not run.quiet:
                with self._lock:
                    run.quiet = True
                    self.version += 1
            advice = guards.advice(d, done)
            if getattr(d, "note", ""):  # 画面翻走就看不到了：记在这里，后面每一步都看得到
                done.append(f"记下：{d.note}")
            if getattr(d, "facts", ()):
                kept, refused = evidence.read_facts(list(d.facts), run.sources)
                run.facts += kept
                run.facts_refused += refused
                if said := evidence.noted(kept, refused, run.sources):
                    done.append(said)
            if advice == Guards.STOP:
                raise LiveError("试了很多次还是没有进展", "打开这个程序看看卡在哪，或者换个说法。")
            if advice and guards.wants_rethink(advice) and (other := second_opinion(self, run, done, seen)):
                guards.rethought_once()  # 卡住了、快要去问用户：先开个新对话换个思路，照着再试一次
                advice = other
            done.extend(x for x in (advice, guards.overtime(run.asks)) if x)
            if st.unshown and d.tool not in OFF_SCREEN:  # 第一次要在屏上动手：接着用留着的屏，重新问位置、开始录像
                st.unshown = False
                st.screen = self._show(run, held, stop, held["display"], st.driver)
                getattr(st.driver, "darken_device", lambda: None)()
            if not looked and d.tool in ("reuse_workflow", "create_workflow") and not run.one_off:
                looked = True
                self._begin(run,
                            f"找到能用的工作流「{a.get('workflow')}」"
                            if d.tool == "reuse_workflow" else "没有能用的工作流，要新建",
                            "先看现有的工作流，有能用的就不用重新操作")
            d = read_instead(seek_instead(d, seen, st, run.text), seen, st, run.text)
            d = named_app.on_device(d, st.driver, run.text, self._apps_here(), done)
            handler = registry.get(d.tool)
            needs_window = handler is None or handler.window
            if d.tool == "wait" and st.driver is None and not a.get("until"):  # 没开程序也能等：过一会儿再试
                stop.wait(sec := min(float(a.get("seconds") or 1), IDLE_WAIT_MAX))
                done.append(f"等了 {sec:g} 秒")
                continue
            if needs_window and (st.driver is None or not st.ready):  # 没打开成功就没有窗口可操作
                hint = ("先用 open 带 borrow: true 借手机 / 平板，再做这一步" if d.tool in {"swipe", *touch_gestures.NAMES}
                        else "上一个打不开就换一个，或者用 fail 说明")
                done.append(f"{d.tool} 失败：还没有打开任何程序。{hint}")
                continue
            if auto_workflow(d.tool, st, run):  # 没复用也没新建就在画面上动手：程序替它开始记，不退回去让它补一步
                done.append(f"开始记下步骤（新建工作流「{st.building}」，做完会自己存）")
            if st.rec is not None and not traits.of(d.tool).replayable:
                st.rec.unreplayable = True  # 当场看画面定的位置、描线：存成工作流回放不了
            if handler is not None:  # 注册表里的工具：交给它，结果写进 done；要收尾的设 result
                turn = Turn(run, d, st, seen, typed_check=made_up)
                self._save_point(run, st, (d.tool, d.args))
                try:
                    handler.run(self, turn)
                except WindowGone as e:
                    self._window_gone(run, st, e)
                    continue
                if turn.redo is not None:  # 给看卡片、改软件时顺手写好了回答：当成交差再走一遍
                    d = turn.redo
                    turn = Turn(run, d, st, seen, typed_check=made_up)
                    if (again := registry.get(d.tool)) is None:
                        raise LiveError(f"换成的工具 {d.tool} 没登记", "这是程序的问题，换个说法再试一次。")
                    again.run(self, turn)
                if turn.result is not None:
                    return turn.result
                continue
            if made_up({"tool": d.tool, "args": a}):
                continue
            if d.think and d.tool not in ("finish", "fail"):
                thoughts.append(d.think[:THOUGHT_CHARS])
            singles = singles + 1 if d.tool in ("press_key", "click") else 0
            if singles == SINGLE_PRESSES:  # 只提醒一次：探路时一下一下按也是正常的
                done.append(BATCH_HINT)
            if submits({"tool": d.tool, "args": a}, dict(seen)) and not self._inbox.empty():
                done.append(HOLD_NOTE)  # 发出去之前用户又说话了：先听他说，可能是要改内容
                continue
            try:
                self._act(run, d, st.driver, st.screen, st.variables, done, dict(seen), st.rec if st.building else None)
                keep_scrolling.go_on(self, run, d, st.driver, done, viewed, st.rec if st.building else None)
                flip_pages.go_on(self, run, d, st.driver, done, viewed, st.rec if st.building else None)
            except WindowGone as e:
                self._window_gone(run, st, e)
        raise LiveError(f"走了 {asked_times} 步还没做完", "这件事可能太复杂，拆小一点再试。")

    def _window_gone(self, run: Run, st: TaskState, why: WindowGone) -> None:
        """正在用的窗口没了：这一步算没做成，不再读画面，直到重新打开或重新借。"""
        st.ready = False
        with self._lock:
            if run.steps and self._acting and len(run.steps) > self._acting[2]:
                run.steps[-1].failed = True
            self.version += 1
        st.done.append(str(why))

    @staticmethod
    def _look_now(driver):
        """窗口现在的截图；截不了是 None。"""
        if driver is None:
            return None
        try:
            return driver.capture()
        except (LiveError, OSError, ValueError, TypeError):
            return None

    @staticmethod
    def _scene_change(run: Run, driver, done: list[str], thoughts: list[str], guards, moved: bool,
                      img=None) -> None:
        """换场（新题、新的一页内容）：放大看过的那块变了，或题目的字换了。记录末尾插分界线，前面的想法不再带着，
        放大次数重新数。只在刚在画面上动过手之后看。img：刚截的窗口（没给就自己截）。"""
        if run.looked and moved and driver is not None:
            if img is None:
                img = AgentLoop._look_now(driver)
            if img is not None and (changed := scene.moved_on(run.looked, img)):
                done.append(scene.SCENE_NOTE.format(what="」「".join(changed)))
                run.looked.clear()
                thoughts.clear()
                guards.zooms = 0
                return
        if done and done[-1].startswith(REREAD[:REREAD.index('：')]):  # 题目的字换了（screen.Reread 认出来的）：同样不带旧想法
            run.looked.clear()
            thoughts.clear()

    def _settle_talk(self, run: Run, reply: str, said: str) -> None:
        """插话有结果了：回的那句（配表情包的话在后台配好再一起给，活照常往下干）放到最后一句插话上，都标上 settled。"""
        with self._lock:
            heard_now = [t for t in run.talk if t["heard"] and not t["answer"] and not t.get("settled")]

        def put(text: str, sticker: dict | None) -> None:
            with self._lock:
                if heard_now and text:
                    heard_now[-1]["reply"] = text
                    if sticker:
                        heard_now[-1]["sticker"] = sticker
                for t in heard_now:
                    t["settled"] = True  # 页面等这个，不靠「在操作中」去猜：刚读到、还没开始想时也是操作中
                self.version += 1
            if heard_now and text:  # 聊天软件里插的话：回的这句也回到那里
                self._emit("talk", run_id=run.id, you=heard_now[-1]["you"], text=text, sticker=sticker)

        if not (reply and heard_now and self.react is not None):
            put(reply, None)
            return
        react = self.react

        def dress() -> None:
            try:
                text, sticker = react(reply, said, self._persona)
            except (LLMError, OSError, ValueError, KeyError, TypeError):  # 配图是顺带的：出错就照原样回
                text, sticker = reply, None
            put(text or reply, sticker)
        threading.Thread(target=dress, daemon=True, name="react").start()

    def _take_steers(self) -> list[str]:
        got = []
        while True:
            try:
                got.append(self._inbox.get_nowait())
            except queue.Empty:
                break
        if got:
            self._heard(len(got))
        return got

    def _heard(self, n: int) -> None:
        """插的话交给模型了：页面这时才说「已收到」。"""
        with self._lock:
            if self._run:
                self._run.heard += n
                for t in [t for t in self._run.talk if not t["heard"]][:n]:
                    t["heard"] = True
                self.version += 1

    def _picked(self, run: Run, question: str, options: list[dict], reply: str, about: str) -> str:
        """选择题的回答：对上第几项（序号、名字、点的按钮）就记下，交给 chose 学偏好；交给模型的话带上选的是哪项。"""
        got = choice.pick(reply, options)
        with self._lock:
            run.choices.append({"question": question, "options": options, "picked": got})
            self.version += 1
        if got is None:
            return reply
        title = options[got]["title"]
        if any(o.get("danger") for o in options):  # 删东西前的确认：每次都要你亲口定，不学成习惯
            return reply if choice.same(reply, title) else f"{reply}（选的是：{title}）"
        with self._lock:
            run.picks.append((about, title, reply))  # 先记着：事情做完再学偏好、写记忆、告诉你，不插在干活中间
        return reply if choice.same(reply, title) else f"{reply}（选的是：{title}）"

    def _picked_many(self, run: Run, question: str, questions: list[dict], reply: str, about: str) -> str:
        """几道题一起问的回答：每道题对上第几项就分开记（每道题各学各的偏好）；交给模型的话写清每道题选了什么。"""
        picks = choice.pick_many(reply, questions)
        with self._lock:
            run.choices.append({"question": question, "questions": questions, "picked": picks})
            for q, k, on in zip(questions, picks, choice.active(questions, picks), strict=True):
                if on and k is not None:
                    run.picks.append((choice.question_key(about, q["header"]), q["options"][k]["title"], reply))
            self.version += 1
        got = choice.answer_text(questions, picks)
        return got or reply  # 对上了就只给按题写好的这一份：原话（「下载视频 · 只下载」）是同样几项，再带上就说了两遍

    def _unread(self, run: Run) -> bool:
        """问你之前，你已经又说了话、它还没读到：那不是这个问题的回答，先让它读。排着队的也一起交给它。"""
        with self._lock:
            early, self._queued = self._queued, []
            for text, _ in early:
                run.told += 1
                run.talk.append({"you": text, "at": len(run.steps), "heard": False, "reply": "", "answer": False, "q": ""})
                self._inbox.put(text)
            if early:
                self.version += 1
        return not self._inbox.empty()

    def _wait_answer(self, run: Run, question: str, options: list[dict] | None = None,
                     questions: list[dict] | None = None, qr=None, wait: float = ANSWER_WAIT,
                     fields: list[dict] | None = None) -> str | None:
        """问了用户：任务不结束，等他回答。等太久（wait 秒）就算了（返回 None）。
        它还在想的时候你已经又说了一句（排着队的）：那就是回答，不让你对着问题干等到超时。"""
        with self._lock:
            early, self._queued = self._queued, []
            if early:
                for text, _ in early:
                    run.told += 1
                    run.heard += 1
                    run.talk.append({"you": text, "at": len(run.steps), "heard": True, "reply": "", "answer": True,
                                     "q": question})
                self.version += 1
                return "\n".join(text for text, _ in early)
            run.status, run.note = "waiting", question  # 画面不换过来：页面用橙点和气泡提醒，用户点了才换
            run.options, run.questions, run.fields = list(options or []), list(questions or []), list(fields or [])
            for card in run.cards:  # 在第几次回答之前就摆出来的：回看时照原来的先后
                card.setdefault("asked", sum(bool(t.get("answer")) for t in run.talk))
            self.version += 1
        # 要登录的提问：聊天软件里要知道是哪个帮手、哪个网站（局域网输密码的链接用）；扫码的码跟着问题发过去
        driver = getattr(self._w, "driver", None)
        try:
            site = driver.where()[1] if driver is not None and hasattr(driver, "where") else ""
        except Exception:  # noqa: BLE001 - 读不到网址就不写
            site = ""
        told = ask_form.in_words(question, fields) if fields else question  # 聊天软件里没有开关、输入框：写成字
        self._emit("ask", run_id=run.id, title=run.shown or run.text, text=told, options=list(options or []),
                   questions=list(questions or []), worker=self._w.id, site=site, qr=qr.path if qr else "",
                   **self._push_cards(run))
        deadline = time.monotonic() + wait
        self._w.hold_until = 0.0
        reply = None
        while reply is None and time.monotonic() < max(deadline, self._w.hold_until):
            self._check()
            if qr is not None and (got := qr.tick()):  # 登录页上的码不见了：当成你答了「扫好了」
                with self._lock:
                    run.told += 1
                    run.talk.append({"you": qr_login.DONE_SHOWN, "at": len(run.steps), "heard": False, "reply": "",
                                     "answer": True, "q": question})
                reply = got
                break
            try:
                reply = self._inbox.get(timeout=0.2)
            except queue.Empty:
                continue
        with self._lock:
            run.status, run.note, run.options, run.questions, run.fields, run.qr = "running", "", [], [], [], None
            if reply is not None:
                run.heard += 1
                for t in [t for t in run.talk if not t["heard"]][:1]:
                    t["heard"] = True
            self.version += 1
        return reply
