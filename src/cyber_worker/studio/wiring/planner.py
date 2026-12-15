"""助手问模型：每一步的规划、总管分派、做完记录和学偏好。"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
from contextlib import nullcontext, suppress
from datetime import datetime
from pathlib import Path

from cyber_worker.adapters.skill_store import SkillStore
from cyber_worker.bootstrap import App
from cyber_worker.engine import choice
from cyber_worker.engine import grit as effort
from cyber_worker.engine.chat import Hunch, Said, quick_chat, reach_out, wanted_length
from cyber_worker.engine.coordinator import route
from cyber_worker.engine.lessons import LessonBook
from cyber_worker.engine.links import complete_links, site_of
from cyber_worker.engine.memory import InMemoryStore as MemoryStoreInMemory
from cyber_worker.engine.memory import MemoryBook, extract
from cyber_worker.engine.planner import (
    Conversation,
    Situation,
    classify_app,
    hurried,
    judge_outcome,
    only_input,
    plan,
    tidy_steps,
    warm,
)
from cyber_worker.engine.planner.compact import summarize
from cyber_worker.engine.planner_eval import record_miss
from cyber_worker.engine.ports.llm import LLMBusy, LLMError, LLMTooLong, LLMUnavailable, record_on
from cyber_worker.engine.schedule import describe as describe_rule
from cyber_worker.engine.sites import merge_by_site
from cyber_worker.engine.voice.humanize import Voice, humanize
from cyber_worker.engine.voice.rewrite import polish_answer
from cyber_worker.flow.live import LiveError, LiveModelDown
from cyber_worker.flow.media import library
from cyber_worker.infra.llm import providers
from cyber_worker.studio.wiring.lessons import lesson_hooks
from cyber_worker.studio.wiring.stickers import (
    StickerKit,
)

log = logging.getLogger(__name__)


CARRY_TASKS = 2  # 前面几件事用过的程序技能，接着问时还带着


LOAD_MAX = 3  # 一步里模型最多连着加载几项本事（再多就当没想出来）


BARE_INPUT_SKILLS = ("video",)  # 只发来链接或文件时总带上的技能：视频帮手（打开网页之外的另一种做法）


def _run_log(app):
    """助手每做完一件事存一行：每次问模型时读画面、想、动手各用了几秒。只存在本机 user_data/runs/，按天一个文件，
    和审计记录一样过了保留期就删。"""
    folder = app.config.paths.user_data / "runs"
    with suppress(OSError):
        for old in sorted(folder.glob("*.jsonl"))[:-max(1, app.config.audit.keep_days)]:
            old.unlink()

    def write(run: dict) -> None:
        now = datetime.now()
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{now:%Y-%m-%d}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now.isoformat(timespec="seconds"), **run}, ensure_ascii=False) + "\n")

    return write


PROGRAMS_FOR = 5.0  # 开着的程序每一步都要：几秒内问过就用上次的
_programs: dict = {"at": -PROGRAMS_FOR, "names": ()}


def open_programs() -> tuple[str, ...]:
    """用户电脑上开着的程序（只有 macOS 拿得到；终端、访达这些不能碰的不列）。"""
    if sys.platform != "darwin":
        return ()
    if time.monotonic() - _programs["at"] < PROGRAMS_FOR:
        return _programs["names"]
    names: tuple[str, ...] = ()
    with suppress(Exception):  # 拿不到就不给，不影响这一步
        from cyber_worker.flow.io.mac import programs
        from cyber_worker.flow.io.mac.app_windows import NEVER_OPEN
        names = tuple(programs.open_programs(frozenset(NEVER_OPEN)))
    _programs.update(at=time.monotonic(), names=names)
    return names


VIDEO_LINES = 120  # 认得的视频：分析过的都给（只给 20 个时，排在后面的被当成「没有这个视频」）


_COMMON = {"那个", "这个", "一个", "什么", "多少", "怎么", "为什么", "一共", "视频", "里面", "的是", "是什", "么时", "时候"}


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


def about_videos(app, task: str) -> bool:
    """这句话多半在问分析过的视频（说了「视频」，或者有两个以上的词出现在某个视频的名字、总结里）：先把视频帮手带上，
    省掉模型「先加载技能」那一问。只是提示，模型自己判断的那条路照旧。"""
    if "视频" in task:
        return True
    grams = {task[i:i + 2] for i in range(len(task) - 1)
             if all("\u4e00" <= c <= "\u9fff" for c in task[i:i + 2])} - _COMMON
    if len(grams) < 2:
        return False
    root = app.config.paths.user_data / "videos"
    for brief in library.briefs(root):
        text = brief.parent.name + library.about(brief.parent, 300)
        if sum(g in text for g in grams) >= 2:
            return True
    return False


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


def _on_hand(api_state) -> tuple[str, ...]:
    """手头的东西（聊天用）：清单只给名称，加上刚给看的卡片和在跑的后台任务。"""
    live = (api_state or {}).get("live")
    try:
        return live.on_hand(links=False) if live is not None else ()
    except Exception:  # noqa: BLE001 —— 拿不到就不给，照常聊
        return ()


def _video_lines(app, recent=None) -> tuple[str, ...]:
    """分析过的视频（名字 + 一句话讲什么）：闲聊时用户问到其中的内容，交给能去视频里查的那条路，不凭记忆答。
    recent：刚才在聊的那个视频（LiveRunner._last_brief）排第一并标出来：「那个视频」多半说的就是它，聊了别的事也记得。"""
    root = app.config.paths.user_data / "videos"
    briefs = sorted(library.briefs(root), key=lambda f: f.stat().st_mtime, reverse=True)[:VIDEO_LINES]
    folders = [b.parent for b in briefs]
    if recent is not None and Path(recent) in folders:
        folders = [Path(recent), *(f for f in folders if f != Path(recent))]
    return tuple(f"{f.name}" + ("（刚才在聊的就是这个）" if recent is not None and f == Path(recent) else "")
                 + ("（名字是下载时自动起的，不是真标题）" if library.auto_named(f.name) else "")
                 + (f"：{a}" if (a := library.about(f, 50)) else "") for f in folders)


def learn_choices(app, st, planner_state: dict) -> None:
    """选择题选完学偏好（同一种情况连着几次选同一项 → 记进记忆）；记忆一改就在聊天里告诉你。"""
    book, habits, live = planner_state["memory_book"], planner_state["habits"], st.live

    def chose(about: str, title: str, said: str) -> None:
        if app.config.assistant.remember and habits.vote(about, title):
            book.habit(f"{about}时：", choice.habit_line(about, title), said)

    def overruled(about: str, said: str) -> None:  # 几道题分开记的偏好一起作废
        for key in habits.keys(about) if app.config.assistant.remember else ():
            if habits.overrule(key, said):
                book.unhabit(f"{key}时：")

    live.chose = chose
    live.overruled = overruled
    book.on_change = live.remembered
    live.on_memo = lambda changes: st.hub.publish({"type": "memo", "changes": changes})
    live.on_aside = lambda shown: st.hub.publish({"type": "aside", **shown})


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
    convos: dict[str, Conversation] = {}  # 每件事的消息历史：只往后追加，本地模型服务的缓存才用得上
    last: dict[str, Situation] = {}  # 最近一问的情况：做完一件事照它预热不变的那段

    def _warm(s: Situation) -> None:
        """本地服务器：后台把每件事开头都一样的那段（工具 + 不变的系统提示）读进缓存，下一件事第一步接着用。
        云端按量收钱，不预热。"""
        if (app.llm is None or not getattr(app.llm, "model", "") or not hasattr(app.llm, "warm")
                or providers.get(app.config.llm.provider).kind != "local"):
            return

        def run():
            try:
                warm(app.llm, s)
            except (LLMUnavailable, LLMError, LLMTooLong) as e:
                log.warning("%s", e)  # 连不上只说一句，不打整串调用栈

        threading.Thread(target=run, name="llm-warm", daemon=True).start()

    _warm(Situation(task="", catalog=catalog))
    api_state["rewarm"] = lambda: last.get("s") and _warm(last["s"])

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
             groups=None, fresh=frozenset(), thoughts=(), new_words=(), jobs=(), notices=(), secrets=(), goal="", parts=(),
             tried=(), zooms=None, source=""):
        llm = app.llm  # 设置里换了模型，下一步就用新的
        task, steers = complete_links(task), tuple(complete_links(s) for s in steers)  # 丢了 https:// 的链接补上再给模型
        if llm is None or not llm.model:
            raise LiveError("还没选模型", "到 ⚙ 设置 › 模型服务 里选一个，再试一次。")
        why: list[str] = []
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
        carried = tuple(k for t, keys in recent.items() if t != task for k in keys)
        text = " ".join([task, *steers, building or ""])
        own = {e.key for e in skills.layers(text, programs, classes, also).entries if e.key in app_keys}
        recent[task] = tuple(dict.fromkeys([*recent.pop(task, ()), *own]))
        while len(recent) > CARRY_TASKS + 1:  # 这件 + 前面 CARRY_TASKS 件
            recent.pop(next(iter(recent)))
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
                persona=persona, model=model_name(llm), source=source,
                grit=getattr(api_state.get("live"), "grit", None) or effort.DEFAULT,
                memory=book.lines() if app.config.assistant.remember else (),
                habit=habits.held_all(choice.situation_of(task), (i["content"] for i in book.items()))
                if app.config.assistant.remember else "",
                skills=(*layers.texts(), *learned, *taught_block),
                allowed_tools=layers.tools, tolerant=tolerant, turn_based=turn_based,
                catalog=catalog, loaded=tuple(e.key for e in layers.entries),
                groups=groups or {}, fresh=fresh, thoughts=tuple(thoughts), new_words=tuple(new_words),
                jobs=tuple(jobs), notices=tuple(notices), secrets=tuple(secrets), goal=goal, parts=tuple(parts),
                tried=tuple(tried), zooms=zooms,
                schedules=_schedule_lines(api_state),
                actions=_action_list(api_state),
                videos=_video_lines(app, getattr((api_state or {}).get("live"), "_last_brief", None)),
                programs=open_programs(),
                glance_ok=live.glance_ok() if (live := (api_state or {}).get("live")) is not None else (),
                mcp=tuple(hub.tools()) if (hub := getattr(app, "mcp", None)) is not None else (),
                lists=_list_lines(api_state), shown=_shown_lines(api_state))

        layers, situation = build()
        # 最近用的放最后：多了就丢最早的。「已做」放不下时请模型把较早的写成小结（用当时设置里的模型）
        convo = convos.pop(task, None) or Conversation(write=lambda t, before, lines: summarize(app.llm, t, before, lines))
        convos[task] = convo
        while len(convos) > CARRY_TASKS + 1:
            convos.pop(next(iter(convos)))
        last["s"] = situation
        try:
            if task not in slow:
                slow.clear()
            rushed = hurried(situation, slow.get(task, 0))
            # 这一步走的哪一档，记进运行记录：催（不等它想）、想、不想（错了能重来又赶时间的）
            step.gear = "催" if rushed else "想" if not situation.tolerant or situation.turn_based else "不想"
            # 调试模式：录像旁边存这一问完整的提示词和模型原话
            sink = [] if getattr(getattr(app.config, "studio", None), "debug_mode", False) else None
            step.prompts = sink
            with record_on(sink) if sink is not None else nullcontext():
                for _ in range(LOAD_MAX + 1):
                    try:
                        decided = plan(llm, situation, why=why, hurry=rushed, convo=convo)
                    except (LLMUnavailable, LLMTooLong) as e:  # 可能正忙，也可能这一步想太久：催一下再问一次
                        if isinstance(e, LLMTooLong):
                            _too_long(task, e, retry=rushed)
                            slow[task] = slow.get(task, 0) + 1
                        try:
                            decided = plan(llm, situation, why=why, hurry=True, convo=convo)
                        except LLMTooLong as again:
                            _too_long(task, again, retry=True)
                            raise
                    if decided is not None and decided.load:
                        # 用了一项本事的工具、没先加载：替它加载（这件事记下用了它，下一步的消息里带上它的说明），这一步照常做
                        recent[task] = (*recent.get(task, ()), decided.load)
                    if decided is None or decided.tool != "use_skill":
                        break
                    # 模型要加载一项本事：这件事记下用了它（接着问也还带着），搭好新的技能再问它下一步
                    recent[task] = (*recent.get(task, ()), decided.args["name"])
                    layers, situation = build()
                else:
                    decided = None
            if why:  # 被硬规矩拦过：存成一道题，以后改说明书先跑它
                category = next((e.key for e in layers.entries if e.group), "")
                record_miss(app.config.paths.user_data / "eval" / "auto_cases.jsonl", situation, why, category)
            if decided is None:
                # 拦下的原因是写给模型看的规矩，不给用户看：照实记进日志（也存进了 auto_cases），对用户说人话
                log.warning("planner gave up on %r: %s", task, " | ".join(why) if why else "unreadable answer")
                latest = situation.done[-1] if situation.done else ""
                blocked = latest if " 失败：" in latest else ""  # 早先失败过、后来绕过去了的不算原因
                if blocked:  # 卡在一个做不成的地方、模型又只会原样再试：把真正的原因告诉用户，不说「没想出来」
                    raise LiveError(f"做不下去了：{blocked.split(' 失败：', 1)[1]}", "换个办法跟我说，或者等它能用了再叫我。")
                raise LiveError("下一步该怎么做没想出来", "换个说法再试一次。")
            step.stats = dict(getattr(llm, "stats", None) or {})  # 这一问的用时（读提示多久、缓存命中多少），进运行记录
            # 干活路上交差的回答也去 AI 味（只在查出毛病时多问一次；有排版的排版不动）
            key = {"finish": "result", "show": "answer"}.get(decided.tool)
            if key and isinstance(ans := decided.args.get(key), str) and ans.strip():
                decided.args[key] = polish_answer(app.llm, ans, said=task)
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
        except LLMError as e:
            log.warning("model error: %s", e)
            raise LiveError("模型出了点问题，没给回答", "过一会儿再试；一直这样的话，到 ⚙ 设置 › 模型服务 看看。") from e

    def judge(goal, answer):
        try:
            return judge_outcome(app.llm, goal, answer)
        except (LLMUnavailable, LLMError, LLMTooLong):
            return "unknown"  # 判不了不算没办成

    stickers = StickerKit(app)
    if api_state is not None:
        api_state["stickers"] = stickers

    acts: list[str] = []  # 最近几次聊天用的接法：同一种连着用、老是一问一答，就提醒它换

    def chat(text, history, persona):
        """闲聊的短路：连不上、读不懂都回到完整的规划，不当成没回答。"""
        if app.llm is None or not app.llm.model:
            return None
        try:
            find = stickers.finder()
            answer = quick_chat(app.llm, text, history, persona, book.lines() if app.config.assistant.remember else (),
                                model=model_name(app.llm),
                                videos=_video_lines(app, getattr((api_state or {}).get("live"), "_last_brief", None)),
                                stickers=find, on_hand=_on_hand(api_state), acts=acts,
                                abilities=_abilities(api_state or {}))
            del acts[:-ACTS_KEPT]
            if isinstance(answer, Hunch):
                return Hunch(humanize(answer.text, _voice(app)) if answer.text else "", answer.intent)
            sticker = stickers.send(answer.sticker) if isinstance(answer, Said) and answer.sticker else None
            if not sticker and find is None and answer and stickers.ask_first():  # 页面在这句后面问要不要下模型
                sticker = {"ask": "stickers"}
            words = humanize(answer, _voice(app)) if answer and not wanted_length(text) else answer  # 点名要的长文照原样
            tip = getattr(answer, "suggest", "")
            return Said(str(words or ""), sticker, tip) if sticker or tip else words
        except (LLMUnavailable, LLMError, LLMTooLong):
            return None

    def reach(why, history, persona):
        """主动开口：连不上、读不懂、模型觉得不该打扰都不说。"""
        if app.llm is None or not app.llm.model:
            return None
        try:
            said = reach_out(app.llm, why, history, persona, book.lines() if app.config.assistant.remember else (),
                             before=_reached(app))
            if said:
                _reached(app, said)
            return humanize(said, _voice(app)) if said else said
        except (LLMUnavailable, LLMError, LLMTooLong):
            return None

    def learn(said):
        if not app.config.assistant.remember:
            return
        try:
            extract(app.llm, book, said)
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


def after_run(app, planner_state):
    """一件事做完：存运行记录，再给用过的经验记一笔。"""
    log = _run_log(app)

    def write(run: dict) -> None:
        log(run)
        with suppress(Exception):  # 记不上不影响这件事本身
            planner_state["used"](run)
        with suppress(Exception):  # 做完一件：后台把下一件开头都一样的那段读进缓存
            planner_state["rewarm"]()

    return write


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


def _voice(app: App) -> Voice:
    """聊天的节奏和标点习惯跟着个性走：话量、活泼、勤奋三档（1–10）。"""
    p = (app.persona_store.load() or [{}])[0] if app.persona_store is not None else {}

    def tier(key: str) -> int:
        try:
            return max(1, min(10, int(p.get(key) or 5)))
        except (TypeError, ValueError):
            return 5
    return Voice(talk=tier("talk"), lively=tier("lively"), grit=tier("grit"))


def _action_list(api_state: dict) -> tuple[tuple[str, str, str], ...]:
    """软件操作清单给模型看：（名字, 说明, 风险档）。"""
    reg = api_state.get("actions")
    return tuple((a.name, a.title, a.risk) for a in reg.actions.values() if a.agent) if reg is not None else ()


ABILITY_MAX = 24  # 一条能做的事的短名最多几个字


def _abilities(api_state: dict) -> tuple[str, ...]:
    """聊天那一路用的：助手能直接做的事，只要短名（说明里冒号、句号、括号前面那段）。"""
    names = (re.split(r"[：；。（(]", title, maxsplit=1)[0].strip()[:ABILITY_MAX] for _, title, _ in _action_list(api_state))
    return tuple(dict.fromkeys(n for n in names if n))


def _schedule_lines(api_state: dict) -> tuple[tuple[int, str], ...]:
    """已有的定时任务给模型看：（编号, 「名字」规则：到点说的话）。"""
    sched = api_state.get("schedule")
    if sched is None:
        return ()
    return tuple((j.id, f"「{j.name}」{describe_rule(j)}{'' if j.on else '（暂停中）'}：{j.say}") for j in sched.store.all())
