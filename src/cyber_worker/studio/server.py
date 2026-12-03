"""studio：唯一的 FastAPI 实例。前端是 static/ 下的原生 HTML + JS + Canvas。"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
import threading
from contextlib import asynccontextmanager, suppress
from datetime import date
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from cyber_worker.adapters.worker_store import WorkerStore
from cyber_worker.bootstrap import App
from cyber_worker.engine import choice, speaker_fix, video_find, video_summary, zoom
from cyber_worker.engine import extract as page_extract
from cyber_worker.engine.humanize import without_mark
from cyber_worker.engine.review import Review
from cyber_worker.engine.schedule import Scheduler
from cyber_worker.engine.tone.generator import Edit as ReplyEdit
from cyber_worker.engine.tone.generator import Persona as ReplyPersona
from cyber_worker.engine.workflow.reply import ReplyDrafter
from cyber_worker.flow.agent.chat_log import ChatLog
from cyber_worker.flow.live import LiveRunner
from cyber_worker.flow.media import browser_downloads, headless, library, page_list, page_read, parse_service
from cyber_worker.flow.runner import Cancelled
from cyber_worker.flow.schema import Flow
from cyber_worker.flow.vision import grid_image
from cyber_worker.infra import models
from cyber_worker.infra.llm import providers
from cyber_worker.infra.vision import clip, dino
from cyber_worker.infra.web import HttpWebLookup
from cyber_worker.studio.actions import PersonaBook, Registry
from cyber_worker.studio.guard import LocalOnly
from cyber_worker.studio.library import StudioLibrary
from cyber_worker.studio.routes import (
    apps,
    assistant,
    audit,
    commands,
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

# 旧的导入路径照用：这些名字已经搬走
from cyber_worker.studio.wiring.planner import (
    about_videos,  # noqa: F401  旧的导入路径
    after_run,
    coordinator,
    learn_choices,
    planner,
)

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


log = logging.getLogger(__name__)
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


def _instant(st) -> list[tuple[str, str]]:
    """总管能直接照做的命令（助手干活时说「我自己来」「全屏看」）：现在能用的那几条。"""
    reg = getattr(st, "actions", None)
    if reg is None:
        return []
    return [(a.name, a.title) for a in reg.actions.values() if a.instant and not (a.when and a.when())]


def _prune_recordings(app) -> None:
    """启动时按保留天数和总大小清一次录像（每局录完也会清）。"""
    from cyber_worker.flow.broadcast.retention import prune
    r = app.config.recording
    with suppress(OSError):
        prune(app.config.paths.user_data / "recordings", int(r.max_gb * (1 << 30)))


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
    step, judge, learn, tidy, lessons, chat, reach = planner(app, planner_state)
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
                                       chat=chat, reach=reach, record=after_run(app, planner_state),
                                       read_text=_reader(app), review=service.add if service else None,
                                       motion=lambda: bool(app.effects and app.effects.enabled),
                                       game=_game_env(app) if sys.platform == "darwin" else None,
                                       route=coordinator(app, workers, lambda: _instant(api.state.studio)),
                                       icons={k: w.icon for k, w in workers.kinds.items()})
    api.state.studio.live.keep_display = app.config.assistant.keep_virtual_display
    # 聊天记录存在硬盘上：重启后助手窗照样能看到，模型也记得最近几轮
    api.state.studio.live.chat_log = ChatLog(app.config.paths.user_data / "assistant" / "chat.json")
    api.state.studio.live.restore_chat()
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
    api.state.studio.live.react = planner_state["stickers"].react  # 回插话时也按「表情」那一档配表情包
    api.state.studio.live.look_whole = (
        lambda png, ask: zoom.look_whole(app.llm, png, ask) if app.llm is not None else ("", None))
    api.state.studio.live.pick_frame = (  # 按看到的滑：一路截下来的几种样子里挑最对的
        lambda png, want, n, skip=None: zoom.pick_frame(app.llm, png, want, n, skip) if app.llm is not None else None)
    api.state.studio.live.check_frame = (  # 按看到的滑：松手前再看一眼调好的这一张对不对
        lambda png, want: zoom.check_frame(app.llm, png, want) if app.llm is not None else None)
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
            app.llm, query, shots, grids, read, progress, stop, vectors, api.state.studio.live.embed, found, context,
            grid_image.compose))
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
    learn_choices(app, api.state.studio, planner_state)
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
              notify.router, commands.router,
              videos.router, edited_videos.router, stickers.router, model_routes.router, files.router):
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
