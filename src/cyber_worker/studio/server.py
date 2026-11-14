"""studio：唯一的 FastAPI 实例。前端是 static/ 下的原生 HTML + JS + Canvas。"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
import threading
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from cyber_worker.adapters.skill_store import SkillStore
from cyber_worker.bootstrap import App
from cyber_worker.engine import grit as effort
from cyber_worker.engine.chat import quick_chat, reach_out
from cyber_worker.engine.lessons import LessonBook, shared
from cyber_worker.engine.lessons import extract as extract_lessons
from cyber_worker.engine.lessons import known as lesson_known
from cyber_worker.engine.lessons import owner as lesson_owner
from cyber_worker.engine.memory import InMemoryStore as MemoryStoreInMemory
from cyber_worker.engine.memory import MemoryBook, extract
from cyber_worker.engine.planner import Situation, classify_app, hurried, judge_outcome, plan, tidy_steps
from cyber_worker.engine.planner_eval import record_miss
from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.engine.review import Review
from cyber_worker.flow.live import LiveError, LiveRunner
from cyber_worker.flow.runner import Cancelled
from cyber_worker.infra.llm import providers
from cyber_worker.studio.guard import LocalOnly
from cyber_worker.studio.library import StudioLibrary
from cyber_worker.studio.routes import (
    apps,
    assistant,
    audit,
    edit,
    hotkeys,
    llm,
    memory,
    monitors,
    packs,
    preview,
    record,
    review,
    run,
    settings,
)
from cyber_worker.studio.state import Studio

STATIC = Path(__file__).parent / "static"
FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><text x="50" y="54" text-anchor="middle" '
    'dominant-baseline="central" font-size="86" '
    "font-family=\"'Segoe UI Emoji','Apple Color Emoji','Noto Color Emoji',sans-serif\">🤖</text></svg>"
)

log = logging.getLogger(__name__)


def build_id(static: Path = STATIC) -> str:
    """前端文件的指纹（文件名 + 修改时间 + 大小）。页面拿它和自己加载时的比，不一样就是旧页面，该刷新了。
    每次请求现算：改了 JS / CSS 不用重启 studio 也认得出来。"""
    h = hashlib.sha1()
    for f in sorted(static.rglob("*")):
        if f.is_file():
            st = f.stat()
            h.update(f"{f.relative_to(static).as_posix()}|{st.st_mtime_ns}|{st.st_size}\n".encode())
    return h.hexdigest()[:12]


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


def _planner(app, api_state: dict | None = None):
    """助手问模型下一步。连不上、没选模型都说清楚，不当成模型的回答。api_state：后面才建好的东西（待审队列）放这里。"""
    api_state = api_state if api_state is not None else {}

    book = MemoryBook(app.memory_store or MemoryStoreInMemory())
    skills = SkillStore()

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
             groups=None, fresh=frozenset(), thoughts=(), new_words=(), jobs=(), notices=()):
        llm = app.llm  # 设置里换了模型，下一步就用新的
        if llm is None or not llm.model:
            raise LiveError("还没选模型", "到 ⚙ 设置 › 模型服务 里选一个，再试一次。")
        why: list[str] = []
        programs = tuple(x[3:] for x in done if x.startswith("打开 ") and "失败" not in x)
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
        layers = skills.layers(" ".join([task, *steers, building or ""]), programs, classes)
        review = api_state.get("review")
        taught = review.feedback() if review else ""  # 审核里用户怎么改你写的回复：写回复时照着学
        taught_block = (f"【你以前拟的回复，用户是怎么处理的】\n{taught}",) if taught else ()
        context = " ".join([task, *(t for _, t in screen)])
        learn_on = app.config.assistant.learn  # 人格页 › 记忆里能关掉
        kinds = [e for e in layers.entries if e.group]
        # 大类的经验在前（你在人格页点过「留下」的），再是具体程序的
        sources = [(f"@{c.key}", f"{c.name}类软件") for c in kinds] + [(p, p) for p in programs]
        given = api_state.setdefault("given", {}).setdefault(task, {})  # 这件事给过模型哪些经验：办完按结果算
        learned = tuple(f"【{title} 的经验（以前走过的弯路）】\n" + "\n".join(f"- {x}" for x in got)
                        for key, title in sources
                        if learn_on and (got := lesson_book.pick(key, context, given.setdefault(key, set()))))
        situation = Situation(task=task, operations=operations, building=building, variables=variables,
                              done=done, viewed=viewed, screen=screen, screen_note=note, history=history, steers=steers,
                              persona=persona, model=model_name(llm),
                              grit=getattr(api_state.get("live"), "grit", None) or effort.DEFAULT,
                              memory=book.lines() if app.config.assistant.remember else (),
                              skills=(*layers.texts(), *learned, *taught_block),
                              allowed_tools=layers.tools, tolerant=layers.tolerant, turn_based=layers.turn_based,
                              groups=groups or {}, fresh=fresh, thoughts=tuple(thoughts), new_words=tuple(new_words),
                              jobs=tuple(jobs), notices=tuple(notices))
        try:
            if task not in slow:
                slow.clear()
            rushed = hurried(situation, slow.get(task, 0))
            # 这一步走的哪一档，记进运行记录：催（不等它想）、想、不想（错了能重来又赶时间的）
            step.gear = "催" if rushed else "想" if not situation.tolerant or situation.turn_based else "不想"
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
            if why:  # 被硬规矩拦过：存成一道题，以后改说明书先跑它
                category = next((e.key for e in layers.entries if e.group), "")
                record_miss(app.config.paths.user_data / "eval" / "auto_cases.jsonl", situation, why, category)
            if decided is None:
                # 拦下的原因是写给模型看的规矩，不给用户看：照实记进日志（也存进了 auto_cases），对用户说人话
                log.warning("planner gave up on %r: %s", task, " | ".join(why) if why else "unreadable answer")
                raise LiveError("下一步该怎么做没想出来", "换个说法再试一次。")
            return decided
        except LLMTooLong as e:
            raise LiveError("这一步太难了，模型想了很久也没想出下一步", "把这件事拆小一点，或者换个说法再试。") from e
        except LLMUnavailable as e:
            raise LiveError(f"连不上模型服务：{e}", "看看那台机器开着没有、网络通不通，再试一次。") from e
        except LLMError as e:
            raise LiveError(f"模型服务报错：{e}", "到 ⚙ 设置 › 模型服务 里看看。") from e

    def judge(goal, answer):
        try:
            return judge_outcome(app.llm, goal, answer)
        except (LLMUnavailable, LLMError, LLMTooLong):
            return "unknown"  # 判不了不算没办成

    def chat(text, history, persona):
        """闲聊的短路：连不上、读不懂都回到完整的规划，不当成没回答。"""
        if app.llm is None or not app.llm.model:
            return None
        try:
            return quick_chat(app.llm, text, history, persona, book.lines() if app.config.assistant.remember else (),
                              model=model_name(app.llm))
        except (LLMUnavailable, LLMError, LLMTooLong):
            return None

    def reach(why, history, persona):
        """主动开口：连不上、读不懂、模型觉得不该打扰都不说。"""
        if app.llm is None or not app.llm.model:
            return None
        try:
            return reach_out(app.llm, why, history, persona, book.lines() if app.config.assistant.remember else ())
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
    proposal_store = app.proposal_store or MemoryStoreInMemory()  # 提议升级到大类技能的经验，等用户点头

    def lessons(goal, trace):
        programs = {x[3:] for x in trace if x.startswith("打开 ") and "失败" not in x}
        if not programs or not app.config.assistant.learn:
            return
        layers = skills.layers(goal, tuple(programs))
        fields = next((e.lesson_fields for e in layers.entries if e.lesson_fields), ())
        names = tuple(sorted(programs))
        try:
            got = extract_lessons(app.llm, goal, trace, fields, names)
        except (LLMUnavailable, LLMError, LLMTooLong):
            return  # 这次没整理上，不影响什么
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


def create_app(app: App, *, run_idle_sec: float | None = None) -> FastAPI:
    """run_idle_sec：点执行后等鼠标和键盘停几秒才开始；不给就用配置里的（测试传 0）。"""

    @asynccontextmanager
    async def lifespan(_):
        if app.monitor is not None:  # 监控：每读一次推给页面（读到新内容、读失败）
            app.monitor.on_run = lambda key, run: api.state.studio.hub.publish(
                {"type": "monitor_run", "key": key, "ok": run.ok, "new": len(run.new), "reason": run.reason})
            # 在等你停手 / 在读：页面上要说清楚在等什么，能取消
            app.monitor.on_state = lambda key, state: api.state.studio.hub.publish(
                {"type": "monitor_state", "key": key, "state": state})
            app.monitor.start()
        if app.sweep_leftovers is not None:  # 上次工作室没正常退出：助手开过的程序还开着，现在关掉
            threading.Thread(target=app.sweep_leftovers, daemon=True).start()
        yield
        api.state.studio.live.release()  # 留着的虚拟显示器和程序：程序放回原处再关
        if app.monitor is not None:
            app.monitor.stop()
        app.hotkeys.stop()

    api = FastAPI(title="赛博打工人 Studio", lifespan=lifespan)
    studio_cfg = app.config.studio
    api.state.studio = Studio(app, run_idle_sec=studio_cfg.run_idle_sec if run_idle_sec is None else run_idle_sec,
                              record_delays=studio_cfg.record_delays, record_append=studio_cfg.record_append)
    planner_state: dict = {}
    step, judge, learn, tidy, lessons, chat, reach = _planner(app, planner_state)
    holder: dict = {}  # 待审队列要先建好才能交给助手，助手又要它去发：先占个位
    service = None
    if app.review is not None:
        service = Review(app.review, lambda text: holder["live"].start(text), lambda: holder["live"].state())
    api.state.studio.live = LiveRunner(app.live, StudioLibrary(api.state.studio), cancel_error=Cancelled,
                                       agent=app.live_agent, plan=step, judge=judge, learn=learn, tidy=tidy, lessons=lessons,
                                       chat=chat, reach=reach, record=_after_run(app, planner_state),
                                       read_text=_reader(app), review=service.add if service else None,
                                       motion=lambda: bool(app.effects and app.effects.enabled),
                                       game=_game_env(app) if sys.platform == "darwin" else None)
    api.state.studio.live.keep_display = app.config.assistant.keep_virtual_display
    holder["live"] = planner_state["live"] = api.state.studio.live
    api.state.studio.review = service
    planner_state["review"] = service
    if service is not None and app.live is not None:  # 用户点了「确认发送」的，后台排着交给助手去发
        threading.Thread(target=service.run_forever, daemon=True, name="review-send").start()
    app.prune_audit(date.today())  # 保留期以前的审计记录和截图
    api.state.studio.migrate_layout()  # 以前的 templates/ 挪成 flows/
    api.state.studio.collect_garbage()  # 流程目录里没人用的旧图（重新录制、换画面留下的，过了几天撤销也用不上了）
    hotkeys.bind(api.state.studio)  # 全局快捷键：配置的键被占用时自动换一个，界面上会提示
    _warm_ocr(app)

    for r in (apps.router, edit.router, record.router, run.router, preview.router, audit.router, hotkeys.router, review.router,
              memory.router,
              settings.router, packs.router, monitors.router, llm.router, assistant.router):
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
