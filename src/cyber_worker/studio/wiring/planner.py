"""助手问模型：每一步的规划、总管分派、做完记录和学偏好。"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from cyber_worker.adapters.skill_store import SkillStore
from cyber_worker.automation.live import LiveError, LiveModelDown
from cyber_worker.automation.media import library
from cyber_worker.bootstrap import App
from cyber_worker.engine import choice
from cyber_worker.engine import grit as effort
from cyber_worker.engine.chat import NO_MEMES, SERIOUS, Hunch, Said, check_memes, is_piece, quick_chat, reach_out, wanted_length
from cyber_worker.engine.coordinator import route
from cyber_worker.engine.lessons import LessonBook
from cyber_worker.engine.links import complete_links, site_of
from cyber_worker.engine.llm import best_effort
from cyber_worker.engine.memory import InMemoryStore as MemoryStoreInMemory
from cyber_worker.engine.memory import MemoryBook, extract
from cyber_worker.engine.planner import (
    Conversation,
    Situation,
    answer_ready,
    classify_app,
    hurried,
    judge_outcome,
    only_input,
    plan,
    thinks_first,
    tidy_steps,
    warm,
)
from cyber_worker.engine.planner.app_actions import AppAction, short_title
from cyber_worker.engine.planner.compact import summarize
from cyber_worker.engine.planner.prompt import DATA_OPEN, recent_history
from cyber_worker.engine.planner_eval import record_miss
from cyber_worker.engine.ports.llm import (
    LLMBusy,
    LLMCancelled,
    LLMError,
    LLMOverflow,
    LLMQuota,
    LLMTooLong,
    LLMUnavailable,
    asking_for,
    record_on,
)
from cyber_worker.engine.right_now import first_step
from cyber_worker.engine.schedule import describe as describe_rule
from cyber_worker.engine.sites import merge_by_site
from cyber_worker.engine.taste import Taste, from_persona
from cyber_worker.engine.voice import acts as voice_acts
from cyber_worker.engine.voice import emoji, foreign_words
from cyber_worker.engine.voice.figures import stands_alone
from cyber_worker.engine.voice.health_figures import is_advice, label_dose, mend, rewriter
from cyber_worker.engine.voice.humanize import Voice, humanize
from cyber_worker.engine.voice.paragraphs import spread
from cyber_worker.engine.voice.repeat import freshen
from cyber_worker.engine.voice.rewrite import polish_answer
from cyber_worker.engine.work_gate import CAREFUL, COUNT, sort_out
from cyber_worker.infra.llm import providers
from cyber_worker.infra.llm.gate import gate_for, yielding
from cyber_worker.studio.task_log import FRAMES, drop_day
from cyber_worker.studio.wiring import video_index
from cyber_worker.studio.wiring.held_memory import HeldMemory
from cyber_worker.studio.wiring.lessons import lesson_hooks
from cyber_worker.studio.wiring.memes import MemeKit
from cyber_worker.studio.wiring.next_prompt import NextPromptWiring
from cyber_worker.studio.wiring.prefix_watch import PrefixWatch
from cyber_worker.studio.wiring.stickers import (
    StickerKit,
)
from cyber_worker.studio.wiring.video_talk import about_videos

log = logging.getLogger(__name__)
CHAT_TIMING_KEEP = 200  # 闲聊计时留最近多少行


CARRY_TASKS = 2  # 前面几件事用过的程序技能，接着问时还带着


LOAD_MAX = 3  # 一步里模型最多连着加载几项本事（再多就当没想出来）


BARE_INPUT_SKILLS = ("video",)  # 只发来链接或文件时总带上的技能：视频帮手（打开网页之外的另一种做法）


def _run_log(app):
    """助手每做完一件事存一行：短标题、每次问模型时想了什么、做了什么、各用了几秒。只存在本机 user_data/runs/，按天一个文件，
    没做成时的画面另存成图；和审计记录一样过了保留期就删。"""
    folder = app.config.paths.user_data / "runs"
    with suppress(OSError):
        for old in sorted(folder.glob("*.jsonl"))[:-max(1, app.config.audit.keep_days)]:
            drop_day(folder, old.stem)

    def write(run: dict) -> None:
        now = datetime.now()
        folder.mkdir(parents=True, exist_ok=True)
        frame = run.pop("frame", None)
        if "asks" in run and (model := getattr(getattr(app, "llm", None), "model", "")):
            run["model"] = model
        if frame:
            with suppress(OSError):  # 图存不上，文字照样记
                (folder / FRAMES).mkdir(exist_ok=True)
                name = f"{now:%Y-%m-%d}-{run['id']}.jpg"
                (folder / FRAMES / name).write_bytes(frame)
                run["shot"] = name
        with (folder / f"{now:%Y-%m-%d}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now.isoformat(timespec="seconds"), **run}, ensure_ascii=False) + "\n")

    return write


PROGRAMS_FOR = 5.0  # 开着的程序每一步都要：几秒内问过就用上次的
_programs: dict = {"at": -PROGRAMS_FOR, "names": ()}


def open_programs() -> tuple[str, ...]:
    """用户电脑上开着的程序（只有 macOS 拿得到）。"""
    if sys.platform != "darwin":
        return ()
    if time.monotonic() - _programs["at"] < PROGRAMS_FOR:
        return _programs["names"]
    names: tuple[str, ...] = ()
    with suppress(Exception):  # 拿不到就不给，不影响这一步
        from cyber_worker.automation.io.mac import programs
        names = tuple(programs.open_programs())
    _programs.update(at=time.monotonic(), names=names)
    return names


VIDEO_LINES = 120  # 认得的视频：分析过的都给（只给 20 个时，排在后面的被当成「没有这个视频」）


def pace(skills: SkillStore, text: str, programs: tuple[str, ...], classes: dict[str, str],
         own: tuple[str, ...]) -> tuple[bool, bool]:
    """（错了能重来、回合制）：只看这件事自己认出来、用过的技能。前面几件事带过来的只给工具，
    不决定想不想：玩过贪吃蛇再给一个网址，第一步照常想，不会凭带过来的游戏技能直接开玩。"""
    mine = skills.layers(text, programs, classes, own)
    return mine.tolerant, mine.turn_based


ACTS_KEPT = 6  # 记最近几次的接法
CHAT = "social-chat"  # 社交通讯这一类（微信、QQ、飞书、Telegram……）：风控严，照真人的速度打字


def chatty(skills: SkillStore, program: str) -> bool:
    """这个程序属于社交通讯这一类吗（它自己的技能往上数，或者按名字认出的大类）。认不出是哪类：不是。"""
    return any(e.key == CHAT for e in skills.layers("", (program,)).entries)


def _list_lines(api_state) -> tuple[str, ...]:
    """最近抓到的清单（web_list）：追问「下第 3 个」从这里拿链接。"""
    live = (api_state or {}).get("live")
    try:
        return live.list_lines() if live is not None else ()
    except Exception:  # noqa: BLE001 —— 拿不到就不给，不挡规划
        return ()


def _shown_lines(api_state) -> tuple[str, ...]:
    """最近给用户看过的卡片（只放名称）：接着问「第 3 个」「有没有某某」从这里认。"""
    live = (api_state or {}).get("live")
    try:
        return live.shown_lines() if live is not None else ()
    except Exception:  # noqa: BLE001 —— 拿不到就不给，不挡规划
        return ()


def _chat_timing(app: App, began: float, asked: list[dict]) -> None:
    """闲聊快路每回一句记一行：一共几秒、问了模型几次、每次提示词多长、排队和读提示各多久。只记数字，不记说了什么。"""
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "sec": round(time.monotonic() - began, 1),
           "before": round(asked[0].get("began", began) - began, 1) if asked else None,  # 问之前的准备（找表情包、梗库）
           "asks": [{"chars": sum(len(str(m.get("content") or "")) for m in a["messages"]), **a["stats"]} for a in asked]}
    try:
        folder = app.config.paths.user_data / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "chat_timing.jsonl"
        old = path.read_text(encoding="utf-8").splitlines()[-CHAT_TIMING_KEEP:] if path.is_file() else []
        path.write_text("\n".join([*old, json.dumps(row, ensure_ascii=False)]) + "\n", encoding="utf-8")
    except OSError as e:
        log.warning("闲聊计时没记上：%s", e)


def _on_hand(api_state) -> tuple[str, ...]:
    """手头的东西（聊天用）：清单只给名称，加上刚给看的卡片和在跑的后台任务。"""
    live = (api_state or {}).get("live")
    try:
        return live.on_hand(links=False) if live is not None else ()
    except Exception:  # noqa: BLE001 —— 拿不到就不给，照常聊
        return ()


def _video_lines(app) -> tuple[str, ...]:
    """分析过的视频（名字 + 一句话讲什么）：闲聊时用户问到其中的内容，交给能去视频里查的那条路，不凭记忆答。
    新的排最后：前面的字不变，模型缓存着的就不用重读。"""
    root = app.config.paths.user_data / "videos"
    briefs = sorted(library.briefs(root), key=lambda f: f.stat().st_mtime)[-VIDEO_LINES:]
    return tuple(f.name + ("（名字是下载时自动起的，不是真标题）" if library.auto_named(f.name) else "")
                 + (f"：{a}" if (a := library.about(f, 50)) else "") for f in (b.parent for b in briefs))


def _recent_video(api_state: dict) -> str:
    """刚才在聊的那个视频（LiveRunner._last_brief）的名字：聊了别的事也记得。"""
    last = getattr((api_state or {}).get("live"), "_last_brief", None)
    return Path(last).name if last is not None and Path(last).is_dir() else ""


def learn_choices(app, st, planner_state: dict) -> None:
    """选择题选完学偏好（同一种情况连着几次选同一项 → 记进记忆）；记忆一改就在聊天里告诉你。"""
    book, habits, live = planner_state["memory_book"], planner_state["habits"], st.live

    def chose(about: str, title: str, said: str) -> None:
        if not app.config.assistant.remember:
            return
        habits.held(about, (i["content"] for i in book.items()))  # 记忆里那句被删了：以前的次数清掉，重新数
        if habits.vote(about, title):
            book.habit(f"{about}时：", choice.habit_line(about, title), said)

    def overruled(about: str, said: str) -> None:  # 几道题分开记的偏好一起作废
        for key in habits.keys(about) if app.config.assistant.remember else ():
            if habits.overrule(key, said):
                book.unhabit(f"{key}时：")

    live.chose = chose
    live.overruled = overruled
    book.on_change = live.remembered
    live.on_kept = lambda kind: st.hub.publish({"type": "transcript", "kind": kind})
    live.on_memo = lambda changes, entry: st.hub.publish({"type": "memo", "changes": changes, "entry": entry})
    guesses = NextPromptWiring(lambda: app.llm, live, lambda: _abilities({"actions": live.actions}),
                               app.config.paths.user_data / "runs", getattr(app, "next_prompt_store", None))
    live.predict_next = guesses.predict

    def offered(offer: dict) -> None:
        guesses.shown()
        st.hub.publish({"type": "next", **offer})

    live.on_next = offered
    live.on_aside = lambda shown: st.hub.publish({"type": "aside", **shown})
    live.on_mention = lambda text, entry, action: st.hub.publish(
        {"type": "mention", "text": text, "entry": entry, "action": action})


def planner(app, api_state: dict | None = None):
    """助手问模型下一步。连不上、没选模型都说清楚，不当成模型的回答。api_state：后面才建好的东西（待审队列）放这里。"""
    api_state = api_state if api_state is not None else {}

    book = MemoryBook(app.memory_store or MemoryStoreInMemory())
    habits = choice.Habits(getattr(app, "choice_store", None) or MemoryStoreInMemory())
    api_state["memory_book"], api_state["habits"] = book, habits  # 助手建好后接上：选了什么学偏好、记忆改了告诉你
    skills = SkillStore()
    app_keys = {a.key for a in skills.apps}
    # 技能目录（渐进加载）：每项名字和一句说明都给模型，要用哪项它自己 use_skill，不靠话里有没有某个词
    catalog = skills.catalog()
    recent: dict[str, tuple[str, ...]] = {}  # 最近几件事（按先后）各用了哪些程序技能
    opened: dict[str, tuple[str, ...]] = {}  # 最近几件事（按先后）各加载了软件操作的哪几类
    convos: dict[str, Conversation] = {}  # 每件事的消息历史：只往后追加，本地模型服务的缓存才用得上
    last: dict[str, Situation] = {}  # 最近一问的情况：做完一件事照它预热不变的那段

    def _warm(s: Situation, now: bool = False) -> threading.Thread | None:
        """本地服务器：后台把每件事开头都一样的那段（工具 + 不变的系统提示）读进缓存，下一件事第一步接着用。
        云端按量收钱，不预热。now：这件事正在收尾，还算在干活也照做。"""
        if (app.llm is None or not getattr(app.llm, "model", "") or not hasattr(app.llm, "warm")
                or providers.get(app.config.llm.provider).kind != "local"):
            return None

        def wanted() -> bool:  # 等的时候又做过别的事：手上这份开头旧了（记忆、口味变过），拿它预热会顶掉新的
            return (last.get("s") or s) is s and (now or not api_state.get("working", lambda: False)())

        watch.note(s)

        def run():
            try:
                warm(app.llm, s, wanted, now)
            except (LLMUnavailable, LLMError, LLMTooLong) as e:
                log.warning("%s", e)  # 连不上只说一句，不打整串调用栈

        gate_for(getattr(app.llm, "base_url", "")).refresh = lambda: rewarm(now=True)
        reading = threading.Thread(target=run, name="llm-warm", daemon=True)
        reading.start()
        return reading

    held = HeldMemory()

    def remembered() -> dict[str, tuple[str, ...]]:
        """关于用户的几条：固定提示里的那份，和刚记下、跟着消息走的。"""
        if not app.config.assistant.remember:
            return {"memory": (), "memory_new": ()}
        old, new = held.split(book.lines(), [i["content"] for i in book.items()])
        return {"memory": old, "memory_new": new}

    def steady(s: Situation) -> Situation:
        """每件事开头都一样的那几层换成现在的：刚做完的事会记下新东西，照旧的预热，下一件事开头对不上又要重读。"""
        live = api_state.get("live")
        return replace(s, actions=_action_list(api_state), videos=_video_lines(app), taste=taste_of(app),
                       model=model_name(app.llm), persona=getattr(live, "_persona", "") or s.persona,
                       grit=getattr(live, "grit", None) or s.grit,
                       **remembered())

    def rewarm(now: bool = False) -> threading.Thread | None:
        """预热下一件事的开头；刚启动还没做过事，也照现在的人格、记忆拼好。"""
        if app.llm is None:  # 还没接模型：没什么可预热的
            return None
        s = current()
        if "s" in last:
            last["s"] = s
        return _warm(s, now)

    def current() -> Situation:
        return steady(last.get("s") or Situation(task="", catalog=catalog))
    # 空闲时那段变了（改了人格、记了新东西）就趁空重新读好；线程由 server 开
    watch = api_state["prefix_watch"] = PrefixWatch(
        lambda: current() if app.llm is not None else None, lambda: api_state.get("working", lambda: False)(), rewarm)
    # 和 step 里 asking_for 报的是同一个名字
    api_state["turn_over"] = lambda task: gate_for(getattr(app.llm, "base_url", "")).hand_over(complete_links(task))
    api_state["rewarm"] = rewarm  # 启动时由 server 在操作清单建好以后叫第一次

    def _too_long(task, e, *, retry):
        """记下来：打转的样子（tail 是空的说明一个字没写出来，一直在想），好查原因。retry：催过、不想了还超时。"""
        with suppress(OSError):
            log = app.config.paths.user_data / "eval" / "too_long.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "task": task, "retry": retry,
                                    "why": str(e), "tail": e.partial}, ensure_ascii=False) + "\n")

    def model_name(llm) -> str:
        """设置 › 模型服务 里接的：服务商 + 模型名（问它用什么模型时照实说）。"""
        conf = getattr(app.config, "llm", None)
        return f"{providers.get(conf.provider).name} 的 {llm.model}" if conf else llm.model

    slow: dict[str, int] = {}  # 这件事里想超时了几次（只记当前这件事）
    reached: dict[str, bool] = {}  # 这件事里模型答过：之后再连不上多半是服务在重启，等它恢复

    def step(task, building, variables, done, screen, operations=(), history=(), steers=(), persona="", note="", viewed=(),
             groups=None, same_name=None, listed=None, fresh=frozenset(), thoughts=(), new_words=(), jobs=(), notices=(),
             secrets=(), goal="", parts=(), parts_quiet=0, tried=(), zooms=None, source="", unattended=False, draft=""):
        llm = app.llm  # 设置里换了模型，下一步就用新的
        task, steers = complete_links(task), tuple(complete_links(s) for s in steers)  # 丢了 https:// 的链接补上再给模型
        if llm is None or not llm.model:
            raise LiveError("还没选模型", "到 ⚙ 设置 › 模型服务 里选一个，再试一次。")
        why: list[str] = []
        refused: list[dict] = []  # 被拦下的回答原样留着，好查是模型写错还是程序没读懂
        programs = tuple(dict.fromkeys(site_of(x[3:]) for x in done if x.startswith("打开 ") and "失败" not in x))
        classes = {p: c for p in programs if (c := (class_store.load(p) or [{}])[0].get("category"))}
        for p in skills.unknown(programs):  # 没见过的程序：问模型一次是哪一类，存下来，以后不再问
            if p in classes:
                continue
            try:
                options = {k: f"{skills.title_of(k)}：{c.description}" for k, c in skills.categories.items()}
                got = classify_app(llm, p, task, options)
            except (LLMUnavailable, LLMError, LLMTooLong):
                got = ""
            class_store.save([{"category": got or "none"}], p)
            classes[p] = got
        # 只发来一个链接 / 本机文件：能拿它做事的工具都要在手上（问你选哪种时列的就是这些，你选了也接得住）
        also = BARE_INPUT_SKILLS if only_input(task) or about_videos(app, task) else ()
        # 接着问（「他一共出现了几次？」）：话里不一定有那类词，前面几件事用过的程序技能接着带上（上下文延续）。
        # 这件事自己认出来的、或者真用了它的工具的，才算这件用过（换了话题就不会一直带下去）
        # 自己说得很完整的新一件事不带：上一件用的整本说明书（一万多词元）用不上，每件白读十几秒；真要用时它自己会加载
        carried = () if stands_alone(task) else tuple(k for t, keys in recent.items() if t != task for k in keys)
        text = " ".join([task, *steers, building or ""])
        own = {e.key for e in skills.layers(text, programs, classes, also).entries if e.key in app_keys}
        recent[task] = tuple(dict.fromkeys([*recent.pop(task, ()), *own]))
        while len(recent) > CARRY_TASKS + 1:  # 这件 + 前面 CARRY_TASKS 件
            recent.pop(next(iter(recent)))
        # 接着改（「再低一点」）不用重新加载
        carried_open = () if stands_alone(task) else tuple(k for t, keys in opened.items() if t != task for k in keys)
        opened[task] = opened.pop(task, ())
        while len(opened) > CARRY_TASKS + 1:
            opened.pop(next(iter(opened)))
        review = api_state.get("review")
        taught = review.feedback() if review else ""  # 审核里用户怎么改你写的回复：写回复时照着学
        taught_block = (f"【你以前拟的回复，用户是怎么处理的】\n{taught}",) if taught else ()
        context = " ".join([task, *(t for _, t in screen)])
        learn_on = app.config.assistant.learn  # 人格页 › 记忆里能关掉
        given = api_state.setdefault("given", {}).setdefault(task, {})  # 这件事给过模型哪些经验：办完按结果算

        def build():
            """这一步的技能和要给模型看的全部；模型 use_skill 加载了新的，再搭一遍。"""
            layers = skills.layers(text, programs, classes, (*also, *carried, *recent.get(task, ())))
            tolerant, turn_based = pace(skills, text, programs, classes, (*also, *recent.get(task, ())))
            kinds = [e for e in layers.entries if e.group]
            # 大类的经验在前（你在人格页点过「留下」的），再是具体程序的
            sources = [(f"@{c.key}", f"{c.name}类软件") for c in kinds] + [(p, p) for p in programs]
            learned = tuple(f"【{title} 的经验（以前走过的弯路）】\n" + "\n".join(f"- {x}" for x in got)
                            for key, title in sources
                            if learn_on and (got := lesson_book.pick(key, context, given.setdefault(key, set()))))
            return layers, Situation(
                task=task, operations=operations, building=building, variables=variables,
                done=done, viewed=viewed, screen=screen, screen_note=note, history=history, steers=steers,
                persona=persona, taste=taste_of(app), model=model_name(llm), source=source,
                grit=getattr(api_state.get("live"), "grit", None) or effort.DEFAULT,
                **remembered(),
                habit=habits.held_all(choice.situation_of(task), (i["content"] for i in book.items()))
                if app.config.assistant.remember else "",
                skills=(*layers.texts(), *learned, *taught_block),
                allowed_tools=layers.tools, tolerant=tolerant, turn_based=turn_based,
                catalog=catalog, loaded=tuple(e.key for e in layers.entries),
                groups=groups or {}, same_name=same_name or {},
                listed=listed or {}, fresh=fresh, thoughts=tuple(thoughts), new_words=tuple(new_words),
                jobs=tuple(jobs), notices=tuple(notices), secrets=tuple(secrets), goal=goal, parts=tuple(parts),
                parts_quiet=parts_quiet, tried=tuple(tried), zooms=zooms, unattended=unattended, draft=draft,
                schedules=_schedule_lines(api_state),
                actions=_action_list(api_state), opened=tuple(dict.fromkeys([*carried_open, *opened[task]])),
                videos=_video_lines(app), recent_video=_recent_video(api_state),
                programs=open_programs(),
                devices=read() if (read := getattr((api_state or {}).get("live"), "device_apps", None)) else (),
                glance_ok=live.glance_ok() if (live := (api_state or {}).get("live")) is not None else (),
                mcp=tuple(hub.tools()) if (hub := getattr(app, "mcp", None)) is not None else (),
                agents=tuple(host.ready()) if (host := getattr(app, "agents", None)) is not None else (),
                agent_folders=tuple(host.recent()) if host is not None else (),
                requests=tuple(cap.saved.names()) if (cap := getattr(app, "netcap", None)) is not None else (),
                lists=_list_lines(api_state), shown=_shown_lines(api_state))

        layers, situation = build()
        # 最近用的放最后：多了就丢最早的。「已做」放不下时请模型把较早的写成小结（用当时设置里的模型）
        if task not in convos:
            watch.note(situation)
        convo = convos.pop(task, None) or Conversation(write=lambda t, before, lines: summarize(app.llm, t, before, lines))
        convos[task] = convo
        while len(convos) > CARRY_TASKS + 1:
            convos.pop(next(iter(convos)))
        last["s"] = situation
        held.asked()
        try:
            if task not in slow:
                slow.clear()
            rushed = hurried(situation, slow.get(task, 0))
            # 这一步走的哪一档，记进运行记录：催（不等它想）、想、不想（错了能重来又赶时间的）
            step.gear = "催" if rushed else "想" if thinks_first(situation) and not answer_ready(situation) else "不想"
            sink: list[dict] = []  # 这一步问了几次模型（加载技能后重问、被退回重答都算）
            # 调试模式：录像旁边存这一问完整的提示词和模型原话
            step.prompts = sink if getattr(getattr(app.config, "studio", None), "debug_mode", False) else None
            with asking_for(task), record_on(sink):
                for _ in range(LOAD_MAX + 1):
                    try:
                        decided = plan(llm, situation, why=why, hurry=rushed, convo=convo, refused=refused)
                    except (LLMUnavailable, LLMTooLong) as e:  # 可能正忙，也可能这一步想太久：催一下再问一次
                        if isinstance(e, LLMTooLong):
                            _too_long(task, e, retry=rushed)
                            slow[task] = slow.get(task, 0) + 1
                        try:
                            decided = plan(llm, situation, why=why, hurry=True, plain=getattr(e, "looped", False),
                                           brisk=isinstance(e, LLMTooLong), thought=getattr(e, "thought", ""),
                                           convo=convo, refused=refused)
                        except LLMTooLong as again:
                            _too_long(task, again, retry=True)
                            raise
                    except LLMOverflow:  # 腾过地方还装不下：这件事自己的来回太长了，收成小结从头发一次
                        if len(convo.messages) <= 2:
                            raise
                        convo.messages.clear()
                        decided = plan(llm, situation, why=why, hurry=rushed, convo=convo, refused=refused)
                    if decided is not None and decided.load:
                        # 用了一项本事的工具、没先加载：替它加载（这件事记下用了它，下一步的消息里带上它的说明），这一步照常做
                        recent[task] = (*recent.get(task, ()), decided.load)
                    if decided is None or decided.tool != "use_skill":
                        break
                    # 模型要加载一项本事：这件事记下用了它（接着问也还带着），搭好新的技能再问它下一步
                    if kinds := decided.args.get("open"):  # 软件操作的几类：给它参数用法
                        opened[task] = (*opened[task], *kinds)
                    else:
                        recent[task] = (*recent.get(task, ()), decided.args["name"])
                    layers, situation = build()
                else:
                    decided = None
            step.sent_back = why
            if why:  # 被硬规矩拦过：存成一道题，以后改说明书先跑它
                category = next((e.key for e in layers.entries if e.group), "")
                record_miss(app.config.paths.user_data / "eval" / "auto_cases.jsonl", situation, why, category, refused)
            if decided is None:
                # 拦下的原因是写给模型看的规矩，不给用户看：照实记进日志（也存进了 auto_cases），对用户说人话
                log.warning("planner gave up on %r: %s", task, " | ".join(why) if why else "unreadable answer")
                latest = situation.done[-1] if situation.done else ""
                blocked = latest if " 失败：" in latest else ""  # 早先失败过、后来绕过去了的不算原因
                if blocked:  # 卡在一个做不成的地方、模型又只会原样再试：把真正的原因告诉用户，不说「没想出来」
                    raise LiveError(f"做不下去了：{blocked.split(' 失败：', 1)[1]}", "换个办法跟我说，或者等它能用了再叫我。")
                raise LiveError("下一步该怎么做没想出来", "换个说法再试一次。")
            step.stats = dict(getattr(llm, "stats", None) or {})  # 这一问的用时（读提示多久、缓存命中多少），进运行记录
            if len(sink) > 1:
                step.stats["earlier"] = [x.get("stats") or {} for x in sink[:-1]]  # 前几次的用时：不记就看不出时间花在哪
            said = " ".join([task, *steers])
            settled = time.monotonic()
            if decided.tool in ("finish", "show") and is_advice(said, any(DATA_OPEN in x for x in done)):
                own = f"{said} {label_dose(str(decided.args), done)}"  # 照用户自己那份说明书算的剂量不算自己给的
                decided = replace(decided, args=best_effort(lambda a: mend(a, own, rewriter(app.llm)), decided.args))
            # 干活路上交差的回答也去 AI 味（只在查出毛病时多问一次；有排版的排版不动）
            def refined(ans: str) -> str:
                # 每一项都是锦上添花：模型太慢、出错就跳过那一项，写好的回答照样交
                known = [said, *done, *viewed, *(x for p in history for x in p)]
                polished = best_effort(lambda t: polish_answer(app.llm, t, said=task), ans)
                polished = best_effort(lambda t: foreign_words.put_right(app.llm, t, known), polished)
                if NO_MEMES not in persona and "\n" not in polished:  # 用了流行梗就核对合不合语境；有排版的不动
                    polished = best_effort(lambda t: check_memes(app.llm, task, t), polished)
                polished = spread(polished)
                before = [a for _, a in history]
                # 最近说过的俏皮话不再说，用过的表情不再用
                return emoji.vary(best_effort(lambda t: freshen(app.llm, t, before, said=task), polished), before, said)
            if decided.tool == "finish":  # 核对过了才润色：被退回重写的不白问，也不把这件事的缓存挤走
                decided = replace(decided, refine=refined)
            elif decided.tool == "show" and isinstance(ans := decided.args.get("answer"), str) and ans.strip():
                decided.args["answer"] = refined(ans)
            if decided.tool in ("finish", "show"):  # 写完到交出去还花了几秒（润色、换词、改身体的数字）：记下来，慢了看得出慢在哪
                step.stats["polish"] = round(time.monotonic() - settled, 1)
            for e in layers.entries:  # 带上的技能真用上了：这件也算用过它，再接着问还带着
                if e.key in carried and decided.tool in e.tools and e.key not in recent.get(task, ()):
                    recent[task] = (*recent.get(task, ()), e.key)
            if task not in reached:
                reached.clear()
                reached[task] = True
            return decided
        except LLMTooLong as e:
            raise LiveError("这一步太难了，模型想了很久也没想出下一步", "把这件事拆小一点，或者换个说法再试。") from e
        except LLMUnavailable as e:
            log.warning("model unreachable: %s", e)  # 地址、错误码只进日志，聊天框里说人话
            if isinstance(e, LLMBusy) or reached.get(task):  # 正忙、在重启，或刚才还好好的：等它恢复再接着做
                raise LiveModelDown(*_unreachable(app, e)) from e
            raise LiveError(*_unreachable(app, e)) from e
        except LLMQuota as e:
            log.warning("model quota: %s", e)
            raise LiveError(str(e), e.hint) from e
        except LLMOverflow as e:
            log.warning("model overflow: %s", e)
            raise LiveError("模型一次装不下这么多内容，这一步没问成",
                            "过一两分钟再让我接着做；总这样的话，把模型服务的上下文调大，或者把这件事拆小一点。") from e
        except LLMError as e:
            log.warning("model error: %s", e)
            if fix := _setup_problem(e):
                raise LiveError(*fix) from e
            raise LiveError("模型出了点问题，没给回答", "过一会儿再试；一直这样的话，到 ⚙ 设置 › 模型服务 看看。") from e

    judge = outcome_judge(app)

    stickers = StickerKit(app)
    if api_state is not None:
        api_state["stickers"] = stickers

    memes = MemeKit(app, lambda: (api_state or {}).get("live"))
    if api_state is not None:
        api_state["memes"] = memes

    acts: list[str] = []  # 最近几次聊天用的接法：同一种连着用、老是一问一答，就提醒它换

    def chat(text, history, persona):
        """闲聊的短路：连不上、读不懂都回到完整的规划，不当成没回答。"""
        if app.llm is None or not app.llm.model:
            return None
        tones: list[str] = []
        try:
            find = stickers.finder()
            videos = app.config.paths.user_data / "videos"
            asked: list[dict] = []
            began = time.monotonic()
            kind = "" if wanted_length(text) else sort_out(app.llm, text)
            if kind and kind != COUNT:
                return Hunch(first_step(app.llm, text) if kind == CAREFUL else "", "", careful=kind == CAREFUL)
            with record_on(asked):
                answer = quick_chat(app.llm, text, recent_history(history, alone=stands_alone(text)), persona,
                                    book.lines() if app.config.assistant.remember else (),
                                    model=model_name(app.llm),
                                    videos=video_index.names(videos),
                                    related=video_index.related(videos, text, getattr((api_state or {}).get("live"),
                                                                                      "_last_brief", None)),
                                    stickers=find, on_hand=_on_hand(api_state), acts=acts,
                                    abilities=_abilities(api_state or {}), likes=taste_of(app),
                                    memes=memes.book, on_unknown=memes.unknown, tones=tones,
                                    solo=find is not None and stickers.solo(text), quirks=_quirks(app),
                                    work_out=kind == COUNT)
            _chat_timing(app, began, asked)
            played = acts[-1:] == [voice_acts.PLAY]
            del acts[:-ACTS_KEPT]
            if isinstance(answer, Hunch):
                return Hunch(humanize(answer.text, _voice(app)) if answer.text else "", answer.intent, answer.screen)
            if answer:
                stickers.answered(str(answer), getattr(answer, "sticker", None))
            sticker = stickers.send(answer.sticker) if isinstance(answer, Said) and answer.sticker else None
            if not sticker and find is None and answer and stickers.ask_first():  # 页面在这句后面问要不要下模型
                sticker = {"ask": "stickers"}
            as_is = not answer or getattr(answer, "as_is", False) or is_piece(text, str(answer))  # 写好的成稿照原样
            exact = played or tones == [SERIOUS]  # 接梗的台词、正经事不打错字
            words = answer if as_is else humanize(answer, _voice(app), typos=not exact)
            return Said(str(words or ""), sticker) if sticker else words
        except (LLMUnavailable, LLMError, LLMTooLong):
            return None

    def reach(why, history, persona):
        """主动开口：连不上、读不懂、模型觉得不该打扰都不说。"""
        if app.llm is None or not app.llm.model:
            return None
        try:
            said = reach_out(app.llm, why, history, persona, book.lines() if app.config.assistant.remember else (),
                             before=_reached(app), likes=taste_of(app))
            if said:
                _reached(app, said)
            return humanize(said, _voice(app)) if said else said
        except (LLMUnavailable, LLMError, LLMTooLong):
            return None

    def learn(said):
        if not app.config.assistant.remember:
            return
        try:
            with yielding():
                extract(app.llm, book, said)
        except LLMCancelled:
            raise  # 来了新的事：空下来再记
        except (LLMUnavailable, LLMError, LLMTooLong):
            pass  # 这次没记上不影响什么

    lesson_book = LessonBook(app.lesson_store or MemoryStoreInMemory())
    class_store = app.class_store or MemoryStoreInMemory()  # 程序 → 大类（问过模型的），用户以后可以改
    merge_by_site(class_store, app.lesson_store or MemoryStoreInMemory())  # 以前按整串网址记的：合并成按网站记
    lessons, used = lesson_hooks(app, skills, api_state)
    api_state["used"] = used

    def tidy(goal, labels, log):
        try:
            return tidy_steps(app.llm, goal, labels, log)
        except (LLMUnavailable, LLMError, LLMTooLong):
            return None  # 整理不了就不存，下次再学

    return step, judge, learn, tidy, lessons, chat, reach


def coordinator(app, workers, commands=lambda: ()):
    """总管：几个帮手在干活时，新说的一句交给谁。连不上、读不懂返回 None（照旧交给眼前的帮手）。
    commands()：能直接照做的命令（编号, 说明），比如「我来操作」「全屏」。"""
    def decide(words, roster, history):
        if app.llm is None or not app.llm.model:
            return None
        tries = 2  # 超时再问一次：判断不出来就会交给眼前的帮手（当插话、当回答），错了代价大
        for _ in range(tries):
            try:
                return route(app.llm, words, roster, workers.roster(), history, tuple(commands()))
            except LLMTooLong:
                continue
            except (LLMUnavailable, LLMError):
                return None
        return None
    return decide


def after_run(app, planner_state, saved=lambda: None):
    """一件事做完：存运行记录，再给用过的经验记一笔。saved()：存好了，叫审计页刷新。"""
    log = _run_log(app)

    def write(run: dict) -> None:
        log(run)
        with suppress(Exception):  # 页面刷新不了不影响这件事本身
            saved()
        if not run.get("text"):  # 事后补记的一行（办成没办成），不是又做完一件
            return
        with suppress(Exception):  # 记不上不影响这件事本身
            planner_state["used"](run)

    return write


def _setup_problem(error: LLMError) -> tuple[str, str] | None:
    """模型服务答了、但设置不对（等多久都没用）：说清是哪一样、去哪改。不是设置的问题返回 None。"""
    where = "到 ⚙ 设置 › 模型服务"
    if error.status in (401, 403):
        return ("模型服务没认现在填的密钥", f"{where} 把密钥重新贴一遍，再让我接着做。")
    if error.status == 404 or "还没选模型" in str(error):
        return ("现在选的模型用不了", f"{where} 重新选一个模型，再让我接着做。")
    return None


def _unreachable(app, error: Exception | None = None) -> tuple[str, str]:
    """连不上模型时的提示：服务正忙（在加载、卡住）说等一会儿；本地服务说那台电脑，云端服务说网络。"""
    if isinstance(error, LLMBusy):
        return ("模型服务正忙或者在重启，这一步没等到回答", "等一两分钟再试一次。")
    conf = getattr(app.config, "llm", None)
    if conf is not None and providers.get(conf.provider).kind == "cloud":
        return ("连不上模型", "看看网络通不通，再试一次。")
    return ("连不上放模型的那台电脑", "看看它开着没有、和这台电脑连在同一个网络没有，再试一次。")


REACHED = "reach_said.json"  # 它主动说过的话（带日期）：同一件事只跟进一次


REACHED_KEEP = 30


def _reached(app: App, said: str = "") -> tuple[str, ...]:
    """读它最近主动说过的话；给了 said 就记上一条。"""
    path = app.user_data / REACHED
    try:
        got = [str(x) for x in json.loads(path.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        got = []
    if said:
        got = [*got, f"{datetime.now():%Y-%m-%d}：{' '.join(said.split())}"][-REACHED_KEEP:]
        with suppress(OSError):
            path.write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
    return tuple(got)


def taste_of(app: App) -> Taste:
    """人格页设的兴趣和边界：每次现读，改了下一步就生效。"""
    return from_persona((app.persona_store.load() or [{}])[0] if app.persona_store is not None else {})


def _quirks(app: App) -> tuple[str, ...]:
    p = (app.persona_store.load() or [{}])[0] if app.persona_store is not None else {}
    return tuple(str(q) for q in p.get("quirks") or [])


def _voice(app: App) -> Voice:
    """聊天的节奏和标点习惯跟着个性走：话量、活泼、勤奋三档（1–10）。"""
    p = (app.persona_store.load() or [{}])[0] if app.persona_store is not None else {}

    def tier(key: str) -> int:
        try:
            return max(1, min(10, int(p.get(key) or 5)))
        except (TypeError, ValueError):
            return 5
    return Voice(talk=tier("talk"), lively=tier("lively"), grit=tier("grit"))


def _action_list(api_state: dict) -> tuple[AppAction, ...]:
    """软件操作清单给模型看。"""
    reg = api_state.get("actions")
    return tuple(AppAction(a.name, a.title, a.risk, a.params) for a in reg.actions.values() if a.agent) if reg is not None else ()


def _abilities(api_state: dict) -> tuple[str, ...]:
    """聊天那一路用的：助手能直接做的事，只要短名（说明里冒号、句号、括号前面那段）。"""
    names = (short_title(a.title) for a in _action_list(api_state))
    return tuple(dict.fromkeys(n for n in names if n))


def _schedule_lines(api_state: dict) -> tuple[tuple[int, str], ...]:
    """已有的定时任务给模型看：（编号, 「名字」规则：到点说的话）。"""
    sched = api_state.get("schedule")
    if sched is None:
        return ()
    return tuple((j.id, f"「{j.name}」{describe_rule(j)}{'' if j.on else '（暂停中）'}：{j.say}") for j in sched.store.all())


def outcome_judge(app, think: bool = True):
    """结果判定：(你要的, 回答) → done / partial / not_possible / unknown。模型换了、断了都按当时的来。"""
    def judge(goal: str, answer: str) -> str:
        if app.llm is None:
            return "unknown"
        try:
            return judge_outcome(app.llm, goal, answer, think)
        except (LLMUnavailable, LLMError, LLMTooLong):
            return "unknown"  # 判不了不算没办成
    return judge
