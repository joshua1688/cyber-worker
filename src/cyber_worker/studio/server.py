"""studio：唯一的 FastAPI 实例。前端是 static/ 下的原生 HTML + JS + Canvas。"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager, nullcontext, suppress
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from cyber_worker.adapters.skill_store import SkillStore
from cyber_worker.adapters.worker_store import WorkerStore
from cyber_worker.bootstrap import App
from cyber_worker.engine import choice, speaker_fix, video_find, video_summary, zoom
from cyber_worker.engine import extract as page_extract
from cyber_worker.engine import grit as effort
from cyber_worker.engine.chat import Hunch, Said, quick_chat, reach_out, wanted_length
from cyber_worker.engine.coordinator import route
from cyber_worker.engine.humanize import Voice, humanize, without_mark
from cyber_worker.engine.lessons import LessonBook, shared
from cyber_worker.engine.lessons import known as lesson_known
from cyber_worker.engine.lessons import owner as lesson_owner
from cyber_worker.engine.lessons import reflect as reflect_lessons
from cyber_worker.engine.links import complete_links, site_of
from cyber_worker.engine.memory import InMemoryStore as MemoryStoreInMemory
from cyber_worker.engine.memory import MemoryBook, extract
from cyber_worker.engine.planner import Situation, classify_app, hurried, judge_outcome, only_input, plan, tidy_steps, warm
from cyber_worker.engine.planner_eval import record_miss
from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable, record_on
from cyber_worker.engine.review import Review
from cyber_worker.engine.schedule import Scheduler
from cyber_worker.engine.schedule import describe as describe_rule
from cyber_worker.engine.sites import merge_by_site
from cyber_worker.engine.stickers import StickerBook, offered
from cyber_worker.engine.tone.generator import Edit as ReplyEdit
from cyber_worker.engine.tone.generator import Persona as ReplyPersona
from cyber_worker.engine.workflow.reply import ReplyDrafter
from cyber_worker.flow.live import LiveError, LiveRunner
from cyber_worker.flow.media import browser_downloads, headless, library, page_list, page_read, parse_service
from cyber_worker.flow.runner import Cancelled
from cyber_worker.flow.schema import Flow
from cyber_worker.flow.vision import meme_caption
from cyber_worker.infra import models
from cyber_worker.infra.llm import providers
from cyber_worker.infra.text.bge import Bge
from cyber_worker.infra.vision import clip, dino
from cyber_worker.infra.web import HttpWebLookup
from cyber_worker.studio.actions import PersonaBook, Registry
from cyber_worker.studio.guard import LocalOnly
from cyber_worker.studio.library import StudioLibrary
from cyber_worker.studio.routes import (
    apps,
    assistant,
    audit,
    edit,
    edited_videos,
    files,
    hotkeys,
    llm,
    memory,
    monitors,
    notify,
    packs,
    parse,
    preview,
    record,
    recordings,
    review,
    run,
    schedule,
    settings,
    stickers,
    stream,
    videos,
)
from cyber_worker.studio.routes import (
    models as model_routes,
)
from cyber_worker.studio.routes import (
    persona as persona_routes,
)
from cyber_worker.studio.state import Studio

STATIC = Path(__file__).parent / "static"
FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><text x="50" y="54" text-anchor="middle" '
    'dominant-baseline="central" font-size="86" '
    "font-family=\"'Segoe UI Emoji','Apple Color Emoji','Noto Color Emoji',sans-serif\">🤖</text></svg>"
)

log = logging.getLogger(__name__)

CARRY_TASKS = 2  # 前面几件事用过的程序技能，接着问时还带着
LOAD_MAX = 3  # 一步里模型最多连着加载几项本事（再多就当没想出来）
BARE_INPUT_SKILLS = ("video",)  # 只发来链接或文件时总带上的技能：视频帮手（打开网页之外的另一种做法）


def build_id(static: Path = STATIC) -> str:
    """前端文件的指纹（文件名 + 修改时间 + 大小）。页面拿它和自己加载时的比，不一样就是旧页面，该刷新了。
    每次请求现算：改了 JS / CSS 不用重启 studio 也认得出来。"""
    h = hashlib.sha1()
    for f in sorted(static.rglob("*")):
        if f.is_file():
            st = f.stat()
            h.update(f"{f.relative_to(static).as_posix()}|{st.st_mtime_ns}|{st.st_size}\n".encode())
    return h.hexdigest()[:12]


def _model_of(app: App) -> dict:
    """现在用的模型（设置 › 模型服务）：名字和图标；没选模型就是空的，卡片上不显示这一行。"""
    cfg = app.config.llm
    model = getattr(app.llm, "model", "") or cfg.model or ""
    return {"name": model, "icon": providers.icon_of(model, cfg.provider)} if model else {}


def _warm_ocr(app: App) -> None:
    """后台先把文字识别加载好：录制一停就要用它挑「按文字找」，不能让停止录制等它。加载失败就算了，执行时会说怎么修。"""
    ocr = getattr(app.runner, "ocr", None)
    if ocr is None:
        return

    def load() -> None:
        try:
            ocr.load()
        except Exception:  # noqa: BLE001, S110 —— 用到时会再报一次（带怎么修）
            pass

    threading.Thread(target=load, name="ocr-warmup", daemon=True).start()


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


def _game_env(app):
    """交给游戏智能体（子进程）时它要的东西：学到的放哪、「画面上的东西」表、现在设置里的模型。没配模型就不交。"""
    def make() -> dict | None:
        llm = app.llm
        if llm is None or not llm.model:
            return None
        data = app.config.paths.user_data
        env = {"CW_GAME_DIR": str((data / "game").resolve()), "CW_STATE_DB": str((data / "state.db").resolve()),
               "CW_LLM_URL": llm.base_url, "CW_LLM_MODEL": llm.model, "CW_LLM_KEY": llm.api_key or ""}
        if app.config.studio.debug_mode:  # 设置 › 通用 › 开发者 › 调试模式：游戏控制器开调试窗口（每次开局按当时的设置）
            env["RP_SHOW"] = "1"
        return env
    return make


def _llm_env(app):
    """交给子进程用的模型（设置 › 模型服务 里配的那一个）；没配就不交。"""
    def make() -> dict | None:
        llm = app.llm
        if llm is None or not llm.model:
            return None
        return {"CW_LLM_URL": llm.base_url, "CW_LLM_MODEL": llm.model, "CW_LLM_KEY": llm.api_key or ""}
    return make


VIDEO_LINES = 120  # 认得的视频：分析过的都给（只给 20 个时，排在后面的被当成「没有这个视频」）


_COMMON = {"那个", "这个", "一个", "什么", "多少", "怎么", "为什么", "一共", "视频", "里面", "的是", "是什", "么时", "时候"}


def _about_videos(app, task: str) -> bool:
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


SHUTDOWN_STEP = 10.0  # 退出时每一步收尾最多等几秒


def _bounded(name: str, step) -> None:
    """在后台线程里做一步收尾，最多等 SHUTDOWN_STEP 秒；超时或出错记一笔就接着做下一步。"""
    box: dict = {}

    def run() -> None:
        try:
            step()
        except Exception as e:  # noqa: BLE001 —— 收尾出错不挡退出
            box["error"] = e
    t = threading.Thread(target=run, daemon=True, name=f"shutdown-{name}")
    t.start()
    t.join(SHUTDOWN_STEP)
    if t.is_alive():
        log.warning("退出时收尾「%s」%s 秒还没做完，跳过", name, SHUTDOWN_STEP)
    elif "error" in box:
        log.warning("退出时收尾「%s」出错：%s", name, box["error"])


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


def _learn_choices(app, st, planner_state: dict) -> None:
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


def _planner(app, api_state: dict | None = None):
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
    if (app.llm is not None and getattr(app.llm, "model", "") and hasattr(app.llm, "warm")
            and providers.get(app.config.llm.provider).kind == "local"):
        # 本地服务器：后台先把每一步都一样的那段读进缓存（云端按量收钱，不预热）
        def _warm():
            try:
                warm(app.llm, Situation(task="", catalog=catalog))
            except LLMUnavailable as e:
                log.warning("%s", e)  # 连不上只说一句，不打整串调用栈

        threading.Thread(target=_warm, name="llm-warm", daemon=True).start()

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

    def step(task, building, variables, done, screen, operations=(), history=(), steers=(), persona="", note="", viewed=(),
             groups=None, fresh=frozenset(), thoughts=(), new_words=(), jobs=(), notices=(), secrets=(), goal="", parts=(),
             tried=()):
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
        also = BARE_INPUT_SKILLS if only_input(task) or _about_videos(app, task) else ()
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
            kinds = [e for e in layers.entries if e.group]
            # 大类的经验在前（你在人格页点过「留下」的），再是具体程序的
            sources = [(f"@{c.key}", f"{c.name}类软件") for c in kinds] + [(p, p) for p in programs]
            learned = tuple(f"【{title} 的经验（以前走过的弯路）】\n" + "\n".join(f"- {x}" for x in got)
                            for key, title in sources
                            if learn_on and (got := lesson_book.pick(key, context, given.setdefault(key, set()))))
            return layers, Situation(
                task=task, operations=operations, building=building, variables=variables,
                done=done, viewed=viewed, screen=screen, screen_note=note, history=history, steers=steers,
                persona=persona, model=model_name(llm),
                grit=getattr(api_state.get("live"), "grit", None) or effort.DEFAULT,
                memory=book.lines() if app.config.assistant.remember else (),
                habit=habits.held_all(choice.situation_of(task), (i["content"] for i in book.items()))
                if app.config.assistant.remember else "",
                skills=(*layers.texts(), *learned, *taught_block),
                allowed_tools=layers.tools, tolerant=layers.tolerant, turn_based=layers.turn_based,
                catalog=catalog, loaded=tuple(e.key for e in layers.entries),
                groups=groups or {}, fresh=fresh, thoughts=tuple(thoughts), new_words=tuple(new_words),
                jobs=tuple(jobs), notices=tuple(notices), secrets=tuple(secrets), goal=goal, parts=tuple(parts),
                tried=tuple(tried),
                schedules=_schedule_lines(api_state),
                actions=_action_list(api_state),
                videos=_video_lines(app, getattr((api_state or {}).get("live"), "_last_brief", None)),
                lists=_list_lines(api_state), shown=_shown_lines(api_state))

        layers, situation = build()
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
                        decided = plan(llm, situation, why=why, hurry=rushed)
                    except (LLMUnavailable, LLMTooLong) as e:  # 可能正忙，也可能这一步想太久：催一下再问一次
                        if isinstance(e, LLMTooLong):
                            _too_long(task, e, retry=rushed)
                            slow[task] = slow.get(task, 0) + 1
                        try:
                            decided = plan(llm, situation, why=why, hurry=True)
                        except LLMTooLong as again:
                            _too_long(task, again, retry=True)
                            raise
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
                blocked = next((x for x in reversed(situation.done) if " 失败：" in x), "")
                if blocked:  # 卡在一个做不成的地方、模型又只会原样再试：把真正的原因告诉用户，不说「没想出来」
                    raise LiveError(f"做不下去了：{blocked.split(' 失败：', 1)[1]}", "换个办法跟我说，或者等它能用了再叫我。")
                raise LiveError("下一步该怎么做没想出来", "换个说法再试一次。")
            step.stats = dict(getattr(llm, "stats", None) or {})  # 这一问的用时（读提示多久、缓存命中多少），进运行记录
            for e in layers.entries:  # 带上的技能真用上了：这件也算用过它，再接着问还带着
                if e.key in carried and decided.tool in e.tools and e.key not in recent.get(task, ()):
                    recent[task] = (*recent.get(task, ()), e.key)
            return decided
        except LLMTooLong as e:
            raise LiveError("这一步太难了，模型想了很久也没想出下一步", "把这件事拆小一点，或者换个说法再试。") from e
        except LLMUnavailable as e:
            log.warning("model unreachable: %s", e)  # 地址、错误码只进日志，聊天框里说人话
            raise LiveError(*_unreachable(app)) from e
        except LLMError as e:
            log.warning("model error: %s", e)
            raise LiveError("模型出了点问题，没给回答", "过一会儿再试；一直这样的话，到 ⚙ 设置 › 模型服务 看看。") from e

    def judge(goal, answer):
        try:
            return judge_outcome(app.llm, goal, answer)
        except (LLMUnavailable, LLMError, LLMTooLong):
            return "unknown"  # 判不了不算没办成

    stickers = _StickerKit(app)
    if api_state is not None:
        api_state["stickers"] = stickers

    def chat(text, history, persona):
        """闲聊的短路：连不上、读不懂都回到完整的规划，不当成没回答。"""
        if app.llm is None or not app.llm.model:
            return None
        try:
            find = stickers.finder()
            answer = quick_chat(app.llm, text, history, persona, book.lines() if app.config.assistant.remember else (),
                                model=model_name(app.llm),
                                videos=_video_lines(app, getattr((api_state or {}).get("live"), "_last_brief", None)),
                                stickers=find, on_hand=_on_hand(api_state))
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
    proposal_store = app.proposal_store or MemoryStoreInMemory()  # 提议升级到大类技能的经验，等用户点头

    def lessons(goal, trace):
        reviewing = api_state.setdefault("reviewing", {})
        key = next((k for k in reversed(reviewing) if k == goal or k in goal), None)
        handed = reviewing.pop(key, {}) if key is not None else {}  # 这件事事先给过它的经验：复盘时一起查
        programs = {site_of(x[3:]) for x in trace if x.startswith("打开 ") and "失败" not in x}
        if not programs or not app.config.assistant.learn:
            return
        layers = skills.layers(goal, tuple(programs))
        fields = next((e.lesson_fields for e in layers.entries if e.lesson_fields), ())
        names = tuple(sorted(programs))
        given = [(program, x["situation"], x["action"]) for program, cases in handed.items()
                 for x in lesson_book.items(program) if x["situation"] in cases]
        try:
            got, misled = reflect_lessons(app.llm, goal, trace, fields, names, [(c, a) for _, c, a in given])
        except (LLMUnavailable, LLMError, LLMTooLong):
            return  # 这次没整理上，不影响什么
        for i in misled:  # 照着做、紧接着就失败的经验：停用（办成了也不算它的功劳）
            lesson_book.disable(given[i][0], [given[i][1]])
        for program in names:  # 一条经验只记在发生它的那个程序下
            mine = [x for x in got if lesson_owner(x, names) == program]
            if mine:
                lesson_book.add(program, mine)
        for cat in {e.key for e in layers.entries if e.group}:  # 好几个同类程序都学到的：提议升级到大类
            same_kind = [p for p in lesson_book.store.names()
                         if cat in {e.key for e in skills.layers(p, (p,), {}).entries if e.group}]
            had = lesson_book.items(f"@{cat}")  # 已经留在大类里的，不再提议一遍
            proposals = [x for x in shared(lesson_book, same_kind) if not lesson_known(x, had)]
            if proposals:
                proposal_store.save(proposals, cat)

    def used(run: dict) -> None:
        """一件事做完：给过的经验按办没办成记一笔。停下的不算。"""
        given = api_state.get("given", {}).pop(run.get("text"), {})
        reviewing = api_state.setdefault("reviewing", {})  # 留给事后复盘：照着哪条做错了
        reviewing[run.get("text") or ""] = given
        while len(reviewing) > REVIEW_KEEP:
            reviewing.pop(next(iter(reviewing)))
        if run.get("status") in ("done", "failed"):
            for key, situations in given.items():
                lesson_book.outcome(key, situations, run["status"] == "done")

    api_state["used"] = used

    def tidy(goal, labels, log):
        try:
            return tidy_steps(app.llm, goal, labels, log)
        except (LLMUnavailable, LLMError, LLMTooLong):
            return None  # 整理不了就不存，下次再学

    return step, judge, learn, tidy, lessons, chat, reach


REVIEW_KEEP = 8  # 等着复盘的事最多留几件（复盘在后台、空闲时才做）


def _coordinator(app, workers):
    """总管：几个帮手在干活时，新说的一句交给谁。连不上、读不懂返回 None（照旧交给眼前的帮手）。"""
    def decide(words, roster, history):
        if app.llm is None or not app.llm.model:
            return None
        tries = 2  # 超时再问一次：判断不出来就会交给眼前的帮手（当插话、当回答），错了代价大
        for _ in range(tries):
            try:
                return route(app.llm, words, roster, workers.roster(), history)
            except LLMTooLong:
                continue
            except (LLMUnavailable, LLMError):
                return None
        return None
    return decide


def _after_run(app, planner_state):
    """一件事做完：存运行记录，再给用过的经验记一笔。"""
    log = _run_log(app)

    def write(run: dict) -> None:
        log(run)
        with suppress(Exception):  # 记不上不影响这件事本身
            planner_state["used"](run)

    return write


def _reader(app):
    """认画面上的字：控件读不到的程序（比如微信）靠它。"""

    def read(image):
        ocr = app.runner.ocr
        if not ocr:
            return ""
        try:  # 聊天、评论这类按头像整理成「谁：说了什么」，模型不用自己猜哪句是谁说的
            from cyber_worker.flow.vision.read import read_region
            h, w = image.shape[:2]
            blocks = read_region(image, 1.0, (0, 0, w, h), ocr.read, read_line=ocr.read_line)
        except Exception:  # noqa: BLE001 —— 整理不了就退回一行行的字，不能因此读不到
            blocks = []
        if blocks:
            return "\n".join(f"{b.who}：{b.text}" if b.who else b.text for b in blocks)
        return "\n".join(b.text for b in ocr.read(image))

    return read


def recording_of(app) -> dict:
    """设置 › 录像与直播 → 助手按局录像用的参数。"""
    r = app.config.recording
    return {"root": app.config.paths.user_data / "recordings", "enabled": r.enabled, "max_gb": r.max_gb}


def _prune_recordings(app) -> None:
    """启动时按保留天数和总大小清一次录像（每局录完也会清）。"""
    from cyber_worker.flow.broadcast.retention import prune
    r = app.config.recording
    with suppress(OSError):
        prune(app.config.paths.user_data / "recordings", int(r.max_gb * (1 << 30)))


def _unreachable(app) -> tuple[str, str]:
    """连不上模型时的提示：本地服务说那台电脑，云端服务说网络。"""
    conf = getattr(app.config, "llm", None)
    if conf is not None and providers.get(conf.provider).kind == "cloud":
        return ("连不上模型", "看看网络通不通，再试一次。")
    return ("连不上放模型的那台电脑", "看看它开着没有、和这台电脑连在同一个网络没有，再试一次。")


def _scene(st):
    """直播场景源：macOS 上开一块专用虚拟屏 + 只读场景窗口（/scene）；别的平台还没有（录像、推流退回原来的帧源）。"""
    from cyber_worker.flow.broadcast.scene import SceneFeed
    st.scene_view = {}
    st.base_url = getattr(st, "base_url", "http://127.0.0.1:9999")
    if sys.platform != "darwin" or st.app.live is None:
        return SceneFeed(None)

    def make():
        from cyber_worker.flow.io.mac_scene import MacSceneSource
        from cyber_worker.studio.cover import open_scene
        return MacSceneSource(lambda display_id: open_scene(
            st.user_data, display_id, f"{st.base_url}/scene", dict(st.scene_view.get("storage") or {})))

    return SceneFeed(make)


def _scene_for(st):
    """每个帮手录像用的直播场景：只显示这个帮手（/scene?worker=编号），和它干活的屏一样大。不是 macOS 就没有。"""
    if sys.platform != "darwin" or st.app.live is None:
        return None
    from urllib.parse import quote

    def make(worker: str, size):
        from cyber_worker.flow.io.mac_scene import MacSceneSource
        from cyber_worker.studio.cover import open_scene
        return MacSceneSource(lambda display_id: open_scene(
            st.user_data, display_id, f"{st.base_url}/scene?worker={quote(worker)}",
            dict(st.scene_view.get("storage") or {})), size=size, serial=None)

    return make


def _notifier(st, service):
    """推送分发器：助手、审核的事件推给各渠道；双向渠道收到的话交给助手 / 审核。"""
    from cyber_worker.engine.notify import Notifier

    def approve(item_id: int):
        item = service.queue.get(item_id)
        if item is None:
            raise KeyError(item_id)
        return service.approve(item_id, item.draft)

    st.notify_errors = {}
    st.notifier = Notifier(say=lambda text: st.live.say(text),
                           spoken=lambda: choice.as_text(without_mark(st.live.spoken), st.live.spoken_options),
                           approve=approve if service else None,
                           reject=(lambda item_id: service.reject(item_id, "跳过")) if service else None,
                           on_error=lambda bot_id, msg: st.notify_errors.__setitem__(bot_id, msg))
    st.live.notify = st.notifier.event
    notify.load_all(st)
    return st.notifier


def _stored_persona_line(app: App) -> str:
    """存着的人格里的名字和类型（页面每次说话会送更全的一句；这是还没送来时的底）。"""
    p = (app.persona_store.load() or [{}])[0] if app.persona_store is not None else {}
    if not p.get("name"):
        return ""
    return f"你叫「{p['name']}」" + (f"，人格是「{p['typeName']}」" if p.get("typeName") else "") \
        + (f"，{p['gender']}生" if p.get("gender") else "")


STICKERS = "stickers"  # 表情包库：user_data/stickers（图片 + index.json），做好的图在 .made 里


class _StickerKit:
    """表情包：库（按意思粗筛）+ 后台换字。库和按意思找的模型都在本机才发；缺了就只发字（模型要先问过用户再下）。"""

    def __init__(self, app: App) -> None:
        self.app = app
        self._book: StickerBook | None = None
        self._jobs: meme_caption.CaptionJobs | None = None

    @property
    def root(self) -> Path:
        return self.app.user_data / STICKERS

    @property
    def ocr(self):
        return getattr(getattr(self.app, "runner", None), "ocr", None)

    @property
    def jobs(self) -> meme_caption.CaptionJobs:
        if self._jobs is None:
            self._jobs = meme_caption.CaptionJobs(self.root / ".made", self.ocr)
        return self._jobs

    def book(self) -> StickerBook | None:
        if not (self.root / "index.json").is_file() or not models.ready(self.app.user_data / "models", "bge"):
            return None
        if self._book is None:
            self._book = StickerBook(self.root, Bge(models.folder(self.app.user_data / "models", "bge")), meme_caption.size,
                                     lambda path, boxes: meme_caption.editable(path, boxes, self.ocr))
        return self._book

    def wait(self, key: str, timeout: float) -> Path | None:
        return self.jobs.wait(key, timeout) if self._jobs is not None else None

    ASKED = "models_asked.json"  # 问过要不要下模型的功能：每个只在聊天里问一次

    def ask_first(self) -> bool:
        """有表情包库、这句本该带表情包，但按意思找的模型还没下：第一次在聊天里问一声（只问一次）。"""
        if not (self.root / "index.json").is_file() or models.ready(self.app.user_data / "models", "bge"):
            return False
        path = self.app.user_data / self.ASKED
        try:
            asked = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            asked = {}
        if asked.get("stickers") or not offered(_emoji(self.app)):
            return False
        with suppress(OSError):
            path.write_text(json.dumps({**asked, "stickers": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
        return True

    def finder(self) -> Callable[[str], list[dict]] | None:
        """这句回话能不能配表情包看「表情」一档；能配就给一个找图的：模型说要什么表情、写什么字，按这个意思在库里排。
        不按用户的话找：那样挑出来的图都在学用户说话（你说「懂个屁」，它配「你懂个卵」）。"""
        book = self.book()
        if book is None or not offered(_emoji(self.app)):
            return None
        return book.pool

    def send(self, pick: dict) -> dict:
        """在后台换字，页面去 /api/stickers/made/<key> 取。"""
        item = pick["item"]
        if self._book is not None:
            self._book.sent(item["file"])
        key = self.jobs.make(self.root / item["file"], pick["text"], item.get("boxes") or [], item.get("text") or "")
        return {"src": f"/api/stickers/made/{key}", "alt": pick["text"] or item.get("text") or "表情包"}


def _emoji(app: App) -> int:
    p = (app.persona_store.load() or [{}])[0] if app.persona_store is not None else {}
    try:
        return max(1, min(10, int(p.get("emoji") or 5)))
    except (TypeError, ValueError):
        return 5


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


def _reply_persona(app: App, live) -> ReplyPersona:
    """拟回复用的人格：页面送来的（名字、说话方式、兴趣、雷区、不理的人）；还没送来过就只用聊天时的说话方式。"""
    try:
        d = json.loads((app.user_data / review.REPLY_PERSONA).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    p = (app.persona_store.load() or [{}])[0] if app.persona_store is not None else {}
    if p:  # 名字、兴趣、雷区、不理的人以存着的人格为准（助手刚改的也算上）；说话方式用页面送来的那句
        talk = max(1, min(10, int(p.get("talk") or 5)))
        d = {**d, "name": p.get("name") or d.get("name"), "interests": "、".join(p.get("likes") or []),
             "boundaries": f"不聊{'、'.join(p['noTopics'])}" if p.get("noTopics") else "",
             "never": p.get("noPeople") or [], "max_chars": (15, 20, 30, 45, 60)[(talk - 1) // 2]}
    return ReplyPersona(name=str(d.get("name") or ""), style=str(d.get("style") or getattr(live, "persona", "") or ""),
                        interests=str(d.get("interests") or ""), boundaries=str(d.get("boundaries") or ""),
                        never_people=tuple(str(x) for x in d.get("never") or ()),
                        max_chars=int(d.get("max_chars") or 30))


def _recent_edits(service) -> tuple:
    """用户最近改过的草稿（原稿 → 改成的）：拟新回复时照着学。"""
    items = service.queue.items(("sent", "failed", "approved", "sending"), limit=60)
    return tuple(ReplyEdit(i.draft, i.final) for i in items if i.edited)[:8]


def _monitor_program(app: App, spec) -> str:
    """监控读的是哪个程序（发回复时要打开它）：读的那个流程的窗口所属程序；找不到就用应用名。"""
    try:
        flow = Flow.load(app.platforms_dir / spec.app / "flows" / f"{spec.flow}.yaml")
        return flow.window.app or spec.app
    except (OSError, ValueError):  # 流程挪走、读坏了：用应用名
        return spec.app


def _action_list(api_state: dict) -> tuple[tuple[str, str, str], ...]:
    """软件操作清单给模型看：（名字, 说明, 风险档）。"""
    reg = api_state.get("actions")
    return tuple((a.name, a.title, a.risk) for a in reg.actions.values()) if reg is not None else ()


def _schedule_lines(api_state: dict) -> tuple[tuple[int, str], ...]:
    """已有的定时任务给模型看：（编号, 「名字」规则：到点说的话）。"""
    sched = api_state.get("schedule")
    if sched is None:
        return ()
    return tuple((j.id, f"「{j.name}」{describe_rule(j)}{'' if j.on else '（暂停中）'}：{j.say}") for j in sched.store.all())


def create_app(app: App, *, run_idle_sec: float | None = None) -> FastAPI:
    """run_idle_sec：点执行后等鼠标和键盘停几秒才开始；不给就用配置里的（测试传 0）。"""

    @asynccontextmanager
    async def lifespan(_):
        if app.monitor is not None:  # 监控：每读一次推给页面（读到新内容、读失败）
            def on_run(key, run):
                api.state.studio.hub.publish(
                    {"type": "monitor_run", "key": key, "ok": run.ok, "new": len(run.new), "reason": run.reason})
                drafter = api.state.studio.drafter  # 读到新消息：值得回的拟好放进审核（问模型要几秒，不挡着监控）
                spec = next((m for m in app.monitor.watch.monitors() if m.key == key), None) if drafter else None
                if spec is not None and run.ok and run.new and not run.first:
                    threading.Thread(target=drafter.handle, args=(spec, run), daemon=True, name="reply-draft").start()

            app.monitor.on_run = on_run
            # 在等你停手 / 在读：页面上要说清楚在等什么，能取消
            app.monitor.on_state = lambda key, state: api.state.studio.hub.publish(
                {"type": "monitor_state", "key": key, "state": state})
            app.monitor.start()
        if app.sweep_leftovers is not None:  # 上次工作室没正常退出：助手开过的程序还开着，现在关掉
            threading.Thread(target=app.sweep_leftovers, daemon=True).start()
        yield
        st = api.state.studio
        # 收尾每一步限时：哪一步卡住（等模型回话、等子进程）就跳过，不让它拖住整个退出
        steps = [("推送", st.notifier.close)]
        if getattr(st, "downloads", None) is not None:
            steps.append(("下载", st.downloads.close))  # 没下完的视频：子进程一起结束
        if getattr(st, "stream", None) is not None:
            steps.append(("直播", st.stream.stop))  # 帧源释放前先结束推流
        steps += [("直播画面", st.scene.close), ("助手", st.live.release)]  # 留着的虚拟显示器和程序：程序放回原处再关
        if app.monitor is not None:
            steps.append(("监控", app.monitor.stop))
        if st.scheduler is not None:
            steps.append(("定时", st.scheduler.stop))
        steps.append(("快捷键", app.hotkeys.stop))
        for name, step in steps:
            _bounded(name, step)

    api = FastAPI(title="赛博打工人 Studio", lifespan=lifespan)
    studio_cfg = app.config.studio
    api.state.studio = Studio(app, run_idle_sec=studio_cfg.run_idle_sec if run_idle_sec is None else run_idle_sec,
                              record_delays=studio_cfg.record_delays, record_append=studio_cfg.record_append)
    planner_state: dict = {}
    step, judge, learn, tidy, lessons, chat, reach = _planner(app, planner_state)
    api.state.studio.sticker_jobs = planner_state["stickers"]  # 表情包换好字的图：routes/stickers 从这里取
    workers = WorkerStore()
    holder: dict = {}  # 待审队列要先建好才能交给助手，助手又要它去发：先占个位
    service = None
    if app.review is not None:
        service = Review(app.review, lambda text: holder["live"].start(text), lambda: holder["live"].state())
        queue_add = service.add

        def review_add(**kw) -> int:  # 进审核队列后通知推送渠道、刷新页面
            item_id = queue_add(**kw)
            with suppress(Exception):
                api.state.studio.hub.publish({"type": "review", "id": item_id})
            with suppress(Exception):
                holder["notifier"].review_added(item_id, kw.get("to", ""), kw.get("draft", ""))
            return item_id

        service.add = review_add
    api.state.studio.live = LiveRunner(app.live, StudioLibrary(api.state.studio), cancel_error=Cancelled,
                                       agent=app.live_agent, plan=step, judge=judge, learn=learn, tidy=tidy, lessons=lessons,
                                       chat=chat, reach=reach, record=_after_run(app, planner_state),
                                       read_text=_reader(app), review=service.add if service else None,
                                       motion=lambda: bool(app.effects and app.effects.enabled),
                                       game=_game_env(app) if sys.platform == "darwin" else None,
                                       route=_coordinator(app, workers), icons={k: w.icon for k, w in workers.kinds.items()})
    api.state.studio.live.keep_display = app.config.assistant.keep_virtual_display
    if sys.platform == "darwin":  # 剪贴板：读用户复制的字、放长文字进去粘贴
        from cyber_worker.flow.io import mac_live
        api.state.studio.live.clipboard = (mac_live.read_clipboard, mac_live.write_clipboard)
    api.state.studio.live.persona = _stored_persona_line(app)  # 页面还没说过话（定时任务、聊天软件发来的）：也认得自己叫什么
    # 操作音效不再从页面放的那一份送进声音总线：录像、直播都按帮手的步骤自己合成（broadcast.cursor），
    # 页面开着直播窗时再送一份会响两遍
    api.state.studio.live.recording = recording_of(app)
    api.state.studio.live.speech_models = app.config.paths.user_data / "models" / "speech"  # 视频帮手分析视频时的语音识别模型
    api.state.studio.live.llm_env = _llm_env(app)  # 自动剪辑的子进程问说错重来用
    api.state.studio.live.model_of = lambda: _model_of(app)  # 卡片最底下一行：用的哪个模型
    api.state.studio.live.on_edit = lambda: api.state.studio.hub.publish({"type": "edits"})  # 视频页「剪好的视频」刷新
    api.state.studio.live.sound_on = lambda: bool(getattr(app.effects, "sound_enabled", False))  # 录像里的操作音效跟着开关
    api.state.studio.live.video_dir = app.config.paths.user_data / "videos"  # 视频帮手下载、分析的视频放这里（和视频页同一处）
    api.state.studio.live.parse_file = app.config.paths.user_data / parse_service.FILE  # 下载找不到视频时用的解析地址
    api.state.studio.live.downloads = lambda: videos.queue_for(api.state.studio)  # 助手下的视频排进视频页的下载队列
    api.state.studio.live.inbox = browser_downloads.Inbox(app.config.paths.user_data)  # 助手的浏览器下载下来的文件
    api.state.studio.live.summarize = (  # 视频分析的总结
        lambda title, shots, seconds=0: video_summary.summarize(app.llm, title, shots, seconds))
    api.state.studio.live.look = lambda png, ask: zoom.look(app.llm, png, ask) if app.llm is not None else ""
    api.state.studio.live.ocr = app.runner.ocr.read if app.runner.ocr else None  # 放大后认字：先用认字的小模型
    api.state.studio.live.extract = (  # 抽取内容：整页文字交给模型按一句要求挑
        lambda text, query, **kw: page_extract.extract(app.llm, text, query, **kw) if app.llm is not None else ("", True))
    api.state.studio.live.locate = lambda png, ask: zoom.locate(app.llm, png, ask) if app.llm is not None else None
    api.state.studio.live.locate_many = (
        lambda png, names: zoom.locate_many(app.llm, png, list(names)) if app.llm is not None else [None] * len(names))
    api.state.studio.live.solve = (  # 看图做题：题目原文和图一起给模型，按点的先后给出每一处
        lambda png, task, skip=(): zoom.solve(app.llm, png, task, list(skip)) if app.llm is not None else [])
    api.state.studio.live.same_cell = (  # 点过的格子是选上了还是换了新图：程序拿不准时问模型
        lambda before, after: zoom.same_cell(app.llm, before, after) if app.llm is not None else None)
    api.state.studio.live.pick_cells = (  # 格子题按格子判断：回含有题目要的东西（哪怕一部分）的格子编号
        lambda png, what, n, only=(), skip=(): zoom.pick_cells(app.llm, png, what, n, list(only), list(skip))
        if app.llm is not None else None)
    api.state.studio.live.locate_all = (
        lambda png, what, skip=(): zoom.locate_all(app.llm, png, what, list(skip)) if app.llm is not None else [])
    api.state.studio.live.fix_speakers = lambda said: speaker_fix.fix(app.llm, said) if app.llm is not None else ({}, {}, set())
    api.state.studio.live.name_speakers = lambda said, names, lyrics, shots: speaker_fix.finish(
        app.llm, said, names, lyrics, shots)
    api.state.studio.live.find_moment = (  # 在分析过的视频里找片段
        lambda query, shots, grids, read, progress, stop, vectors=None, found=None, context="": video_find.find(
            app.llm, query, shots, grids, read, progress, stop, vectors, api.state.studio.live.embed, found, context))
    shelf = models.Shelf(app.config.paths.user_data / "models")  # 本机小模型：用到时先问用户，再下
    api.state.studio.live.models = api.state.studio.models = shelf  # 设置 › 功能组件也看这一个
    api.state.studio.live.make_embed = lambda: clip.Clip(models.folder(shelf.root, "clip"))
    if models.ready(shelf.root, "clip"):  # 画面搜索模型已经在本机：按画面找人找物先用它挑候选
        api.state.studio.live.embed = api.state.studio.live.make_embed()
    api.state.studio.live.make_see = lambda: dino.Dino(models.folder(shelf.root, "dino"))  # 下好了才用（_seer）
    shell = str(headless.helper(app.config.paths.user_data))  # 后台网页窗口：直接读不到的网页用它再读（只读）
    api.state.studio.live.web = HttpWebLookup(render=lambda url: page_read.read(url, path=shell),
                                               lister=lambda url: page_list.read(url, path=shell))
    if app.llm is not None:  # 以前分析的视频补写总结：没事干时在后台一个个补（按内容找视频靠它）
        threading.Thread(target=api.state.studio.live.backfill_summaries, args=(threading.Event(),), daemon=True,
                         name="backfill-summaries").start()
    _learn_choices(app, api.state.studio, planner_state)
    api.state.studio.scene = api.state.studio.live.scene = _scene(api.state.studio)
    api.state.studio.live.scene_for = _scene_for(api.state.studio)
    holder["live"] = planner_state["live"] = api.state.studio.live
    api.state.studio.review = service
    planner_state["review"] = service
    holder["notifier"] = _notifier(api.state.studio, service)
    if service is not None and app.live is not None:  # 用户点了「确认发送」的，后台排着交给助手去发
        threading.Thread(target=service.run_forever, daemon=True, name="review-send").start()
    # 监控读到新消息 → 模型拟回复 → 进审核（只拟不发）
    api.state.studio.drafter = ReplyDrafter(
        lambda: app.llm, lambda: _reply_persona(app, api.state.studio.live), service.add,
        edits=lambda: _recent_edits(service), program=lambda spec: _monitor_program(app, spec)) if service else None
    api.state.studio.scheduler = None
    # 人格存在 state.db：人格页和助手都改它（助手改了推 persona 事件，页面重新拉）
    api.state.studio.persona = PersonaBook(app.persona_store, api.state.studio.hub.publish)
    if app.schedule is not None:  # 定时任务：到点把那句话交给助手，和你自己说一句一样
        live = api.state.studio.live
        api.state.studio.scheduler = Scheduler(
            app.schedule, lambda text: live.start(text, live.persona), live.run_status, live.busy,
            on_change=lambda: api.state.studio.hub.publish({"type": "schedule"}))
        planner_state["schedule"] = api.state.studio.scheduler
        if app.live is not None:
            threading.Thread(target=api.state.studio.scheduler.run_forever, daemon=True, name="schedule").start()
    # 软件操作清单：助手的「查 / 做」，改人格、设置、记忆、定时
    api.state.studio.actions = planner_state["actions"] = api.state.studio.live.actions = Registry(
        api.state.studio, api.state.studio.persona)
    app.prune_audit(date.today())  # 保留期以前的审计记录和截图
    _prune_recordings(app)
    api.state.studio.migrate_layout()  # 以前的 templates/ 挪成 flows/
    library.migrate(app.config.paths.user_data / "videos")  # 以前平铺的视频：每个搬进自己的文件夹
    library.group_numbered(app.config.paths.user_data / "videos")  # 以前一次挑了几个下的「标题 (1)」「(2)」：归成一部剧
    library.tidy_series(app.config.paths.user_data / "videos")  # 剧名里还带着分类标签、[完結] 这类的：改干净
    api.state.studio.collect_garbage()  # 流程目录里没人用的旧图（重新录制、换画面留下的，过了几天撤销也用不上了）
    hotkeys.bind(api.state.studio)  # 全局快捷键：配置的键被占用时自动换一个，界面上会提示
    _warm_ocr(app)

    for r in (apps.router, edit.router, record.router, run.router, preview.router, audit.router, hotkeys.router, review.router,
              schedule.router, persona_routes.router,
              memory.router, parse.router,
              settings.router, packs.router, monitors.router, llm.router, assistant.router, recordings.router, stream.router,
              notify.router, videos.router, edited_videos.router, stickers.router, model_routes.router, files.router):
        api.include_router(r)

    @api.websocket("/ws")
    async def ws(socket: WebSocket):
        await api.state.studio.hub.serve(socket)

    @api.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @api.get("/audit")
    def audit_page():
        return FileResponse(STATIC / "audit.html")

    @api.get("/apps")
    def apps_page():
        return FileResponse(STATIC / "apps.html")

    @api.get("/schedule")
    def schedule_page():
        return FileResponse(STATIC / "schedule.html")

    @api.get("/persona")
    def persona_page():
        return FileResponse(STATIC / "persona.html")

    @api.get("/init")
    def init_page():
        return FileResponse(STATIC / "persona.html")

    @api.get("/videos")
    def videos_page():
        return FileResponse(STATIC / "videos.html")

    @api.get("/recordings")
    def recordings_page(request: Request):
        query = request.url.query
        return RedirectResponse("/videos" + (f"?{query}" if query else ""), status_code=301)

    @api.get("/scene")
    def scene_page():
        return FileResponse(STATIC / "scene.html")

    @api.get("/review")
    def review_page():
        return FileResponse(STATIC / "review.html")

    @api.get("/api/build")
    def build():
        return {"build": build_id()}

    @api.get("/favicon.ico", include_in_schema=False)
    def favicon():
        # 页面里用的是内联的 🤖 图标；浏览器打开非 HTML 页面时仍会默认请求这个地址
        return Response(FAVICON_SVG, media_type="image/svg+xml", headers={"Cache-Control": "max-age=86400"})

    @api.middleware("http")
    async def no_stale_frontend(request, call_next):
        # 本地工具：前端文件每次都向服务端确认（ETag 未变则 304），升级后不会用到旧的 JS
        response = await call_next(request)
        pages = ("/", "/audit", "/apps", "/persona", "/init", "/schedule", "/review")
        if request.url.path in pages or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    api.mount("/static", StaticFiles(directory=STATIC), name="static")
    api.add_middleware(LocalOnly)  # 只接受本机 studio 页面发来的请求（防别的网页、DNS 重绑定）
    return api
