"""studio：唯一的 FastAPI 实例。前端是 static/ 下的原生 HTML + JS + Canvas。"""

from __future__ import annotations

import hashlib
import threading
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from cyber_worker.adapters.knowledge_store import KnowledgeStore
from cyber_worker.bootstrap import App
from cyber_worker.engine.memory import MemoryBook, extract
from cyber_worker.engine.planner import Situation, judge_outcome, plan
from cyber_worker.engine.ports.llm import LLMError, LLMUnavailable
from cyber_worker.flow.live import LiveError, LiveRunner
from cyber_worker.flow.runner import Cancelled
from cyber_worker.studio.guard import LocalOnly
from cyber_worker.studio.library import StudioLibrary
from cyber_worker.studio.routes import (
    apps,
    assistant,
    audit,
    edit,
    hotkeys,
    llm,
    monitors,
    packs,
    preview,
    record,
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


def _planner(app):
    """助手问模型下一步。连不上、没选模型都说清楚，不当成模型的回答。"""

    book = MemoryBook(app.config.paths.user_data / "memory.json")
    knowledge = KnowledgeStore()

    def step(task, building, variables, done, screen, operations=(), history=(), steers=(), persona="", note=""):
        llm = app.llm  # 设置里换了模型，下一步就用新的
        if llm is None or not llm.model:
            raise LiveError("还没选模型", "到 ⚙ 设置 › 模型服务 里选一个，再试一次。")
        try:
            return plan(llm, Situation(task=task, operations=operations, building=building, variables=variables,
                                           done=done, screen=screen, screen_note=note, history=history, steers=steers,
                                           persona=persona,
                                           memory=book.lines(),
                                           knowledge=tuple(f"【{e.display}】{e.body}" for e in knowledge.match(
                                               " ".join([task, *steers, building or "", *done])))))
        except LLMUnavailable as e:
            raise LiveError(f"连不上模型服务：{e}", "看看那台机器开着没有、网络通不通，再试一次。") from e
        except LLMError as e:
            raise LiveError(f"模型服务报错：{e}", "到 ⚙ 设置 › 模型服务 里看看。") from e

    def judge(goal, answer):
        try:
            return judge_outcome(app.llm, goal, answer)
        except (LLMUnavailable, LLMError):
            return "unknown"  # 判不了不算没办成

    def learn(said):
        try:
            extract(app.llm, book, said)
        except (LLMUnavailable, LLMError):
            pass  # 这次没记上不影响什么

    return step, judge, learn


def _reader(app):
    """认画面上的字：控件读不到的程序（比如微信）靠它。"""

    def read(image):
        ocr = app.runner.ocr
        return "\n".join(b.text for b in ocr.read(image)) if ocr else ""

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
        yield
        if app.monitor is not None:
            app.monitor.stop()
        app.hotkeys.stop()

    api = FastAPI(title="赛博打工人 Studio", lifespan=lifespan)
    studio_cfg = app.config.studio
    api.state.studio = Studio(app, run_idle_sec=studio_cfg.run_idle_sec if run_idle_sec is None else run_idle_sec,
                              record_delays=studio_cfg.record_delays, record_append=studio_cfg.record_append)
    step, judge, learn = _planner(app)
    api.state.studio.live = LiveRunner(app.live, StudioLibrary(api.state.studio), cancel_error=Cancelled,
                                       agent=app.live_agent, plan=step, judge=judge, learn=learn,
                                       read_text=_reader(app))
    app.prune_audit(date.today())  # 保留期以前的审计记录和截图
    api.state.studio.migrate_layout()  # 以前的 templates/ 挪成 flows/
    api.state.studio.collect_garbage()  # 流程目录里没人用的旧图（重新录制、换画面留下的，过了几天撤销也用不上了）
    hotkeys.bind(api.state.studio)  # 全局快捷键：配置的键被占用时自动换一个，界面上会提示
    _warm_ocr(app)

    for r in (apps.router, edit.router, record.router, run.router, preview.router, audit.router, hotkeys.router,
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
