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

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from cyber_worker.adapters.skill_store import SkillStore
from cyber_worker.adapters.worker_store import WorkerStore
from cyber_worker.automation import program_audio
from cyber_worker.automation.act.human import HandProfile
from cyber_worker.automation.agent.chat_log import ChatLog

# 旧的导入路径照用：这些名字已经搬走
from cyber_worker.automation.io.android import netproxy, ui_tree
from cyber_worker.automation.io.android import touch as device_touch
from cyber_worker.automation.io.android.adb import DeviceMedia, publishing_device, publishing_packages
from cyber_worker.automation.io.android.files import DeviceFiles
from cyber_worker.automation.io.android.watch import DeviceWatch
from cyber_worker.automation.live import LiveRunner
from cyber_worker.automation.media import browser_downloads, headless, library, page_list, page_read, parse_service
from cyber_worker.automation.program_mute import ProgramMute
from cyber_worker.automation.runner import Cancelled
from cyber_worker.automation.schema import Workflow
from cyber_worker.automation.vision import grid_image
from cyber_worker.bootstrap import App
from cyber_worker.engine import (
    eligibility,
    final_check,
    qr_judge,
    recording_topic,
    second_opinion,
    source_conflicts,
    speaker_fix,
    touch_up,
    unseen_rest,
    video_find,
    video_summary,
    zoom,
)
from cyber_worker.engine import extract as page_extract
from cyber_worker.engine.daily import Daily
from cyber_worker.engine.memory import MemoryBook
from cyber_worker.engine.notify import REVIEW, Notice
from cyber_worker.engine.online_hours import day_word, next_online
from cyber_worker.engine.review import ObservedQueue, Review, card_of, handed_over, meta_of
from cyber_worker.engine.rulebook import RuleBook
from cyber_worker.engine.schedule import Scheduler
from cyber_worker.engine.short_name import short_name
from cyber_worker.engine.things import ThingBook
from cyber_worker.engine.tone.generator import Edit as ReplyEdit
from cyber_worker.engine.tone.generator import Persona as ReplyPersona
from cyber_worker.engine.voice import grounded, opinions, urgent
from cyber_worker.engine.wingman import WingmanBook, lively
from cyber_worker.engine.workflow.reply import ReplyDrafter
from cyber_worker.infra import models
from cyber_worker.infra.llm import providers
from cyber_worker.infra.llm.build import env_of
from cyber_worker.infra.llm.gate import yielding
from cyber_worker.infra.mobile import MobileKit
from cyber_worker.infra.resources import Packs
from cyber_worker.infra.speech.service import SpeechService
from cyber_worker.infra.speech.voice_service import VoiceService
from cyber_worker.infra.vision import clip, dino
from cyber_worker.infra.vision.sam import SamSegmenter
from cyber_worker.infra.web import HttpWebLookup
from cyber_worker.infra.web.app_market import AppMarket
from cyber_worker.studio import recording_topics, spoken_persona
from cyber_worker.studio.actions import PersonaBook, Registry
from cyber_worker.studio.activity import Activity
from cyber_worker.studio.card_snap import CardSnap
from cyber_worker.studio.chat_shot import ChatShot
from cyber_worker.studio.done_sound import DoneSound
from cyber_worker.studio.draft_cards import DraftCards
from cyber_worker.studio.factory_reset import FactoryReset
from cyber_worker.studio.growth import TaskXp
from cyber_worker.studio.guard import LocalOnly
from cyber_worker.studio.library import StudioLibrary
from cyber_worker.studio.phone_access import PhoneAccess
from cyber_worker.studio.routes import (
    agents as agent_routes,
)
from cyber_worker.studio.routes import (
    apps,
    assistant,
    commands,
    debug,
    desktop,
    edit,
    edited_videos,
    files,
    game_rules,
    hotkeys,
    images,
    llm,
    memory,
    monitors,
    notify,
    packs,
    parse,
    phone_app,
    phone_upload,
    phones,
    preview,
    record,
    recordings,
    review,
    run,
    schedule,
    settings,
    share,
    stickers,
    stream,
    tasks,
    videos,
    voice_broadcast,
    voice_talk,
    watching,
)
from cyber_worker.studio.routes import (
    mcp as mcp_routes,
)
from cyber_worker.studio.routes import (
    models as model_routes,
)
from cyber_worker.studio.routes import (
    network as network_routes,
)
from cyber_worker.studio.routes import (
    persona as persona_routes,
)
from cyber_worker.studio.state import Studio
from cyber_worker.studio.wiring import devices
from cyber_worker.studio.wiring.attribution import Attribution
from cyber_worker.studio.wiring.chat_along import thinker
from cyber_worker.studio.wiring.clip_range import ClipRanges
from cyber_worker.studio.wiring.compose import composer
from cyber_worker.studio.wiring.daily import audience, counted, daily_facts, device_kind
from cyber_worker.studio.wiring.installed import DeviceCache, read_names, read_packages
from cyber_worker.studio.wiring.pictures import PictureEyes
from cyber_worker.studio.wiring.planner import (
    about_videos,  # noqa: F401  旧的导入路径
    after_run,
    chatty,
    coordinator,
    learn_choices,
    outcome_judge,
    planner,
    taste_of,
)
from cyber_worker.studio.wiring.quiet_hours import QuietWatch, workflow_pids
from cyber_worker.studio.wiring.voice import Ears
from cyber_worker.studio.wiring.wingman import Upkeep, auto, coach, on_sent, still
from cyber_worker.studio.wiring.wingman_openers import Openers, fresh_of, waiting_in

STATIC = Path(__file__).parent / "static"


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
        model = env_of(app.llm, app.config.llm.provider)
        if model is None:
            return None
        data = app.config.paths.user_data
        env = {"CW_GAME_DIR": str((data / "game").resolve()), "CW_STATE_DB": str((data / "state.db").resolve()), **model}
        if app.config.studio.debug_mode:  # 设置 › 通用 › 开发者 › 调试模式：游戏控制器开调试窗口（每次开局按当时的设置）
            env["RP_SHOW"] = "1"
        return env
    return make


def _llm_env(app):
    """交给子进程用的模型（设置 › 模型服务 里配的那一个）；没配就不交。"""
    def make() -> dict | None:
        return env_of(app.llm, app.config.llm.provider)
    return make


log = logging.getLogger(__name__)
DESKTOP_BOT = "desktop"  # 推送分发器里桌面应用那个渠道的编号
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


KEPT_MIN = 0.5  # 不像聊天，字又丢了一半以上：整理错了，用原样的字
SPEAKERS_MIN = 2  # 至少两条认出是谁说的才像聊天：单独一条常是「http：//…」冒号前面的字


def _plain_rows(ocr, image) -> list[tuple]:
    """原样的字，同一行的写在一起。很高的长图不再整张认一遍，返回空的。"""
    from cyber_worker.automation.vision.records import text_rows
    from cyber_worker.automation.vision.tall import CHUNK
    if image.shape[0] > CHUNK:
        return []
    return [("  ".join(b.text for b in r), min(b.y for b in r), max(b.h for b in r)) for r in text_rows(ocr.read(image))]


def _blocks(app, image) -> list[tuple]:
    """认画面上的字，一条一条：（字, y, 高，像素[, 这一条里的图]）。聊天、评论这类按头像整理成「谁：说了什么」，
    模型不用自己猜哪句是谁说的；整理不了就退回一行行的字。"""
    ocr = app.runner.ocr
    if not ocr:
        return []
    try:
        from cyber_worker.automation.agent.timebound import is_label
        from cyber_worker.automation.vision.read import read_region
        from cyber_worker.automation.vision.records import read_records
        from cyber_worker.automation.vision.tall import read_tall

        def region(part):
            return read_region(part, 1.0, (0, 0, part.shape[1], part.shape[0]), ocr.read, read_line=ocr.read_line, stamp=is_label)

        blocks = read_records(image, ocr.read) or read_tall(image, region)
    except Exception:  # noqa: BLE001 —— 整理不了就退回一行行的字，不能因此读不到
        blocks = []
    rows = _plain_rows(ocr, image) if blocks and sum(bool(b.who) for b in blocks) < SPEAKERS_MIN else []
    if sum(len(b.text) for b in blocks) < KEPT_MIN * sum(len(t) for t, _y, _h in rows):
        return rows
    if blocks:
        return [((f"{b.who}：{b.text}" if b.who else b.text) + (f"（{b.when}）" if b.when else ""), b.y, b.h, b.pics,
                 {"who": b.who or "", "text": b.text, "time": b.when, "label": b.kind == "time"})
                for b in blocks]  # 时间写在这一条后面：读到哪停（since）、什么时候发的都靠它
    return [(b.text, b.y, b.h) for b in ocr.read(image)]


def _reader(app):
    """认画面上的字：控件读不到的程序（比如微信）靠它。"""

    def read(image):
        return "\n".join(b[0] for b in _blocks(app, image))

    return read


def _placed_reader(app):
    """认字带位置：截长图读时记下每一条在哪，之后能一下滚回那一条。"""
    return lambda image: _blocks(app, image)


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
    from cyber_worker.automation.broadcast.retention import prune
    r = app.config.recording
    with suppress(OSError):
        prune(app.config.paths.user_data / "recordings", int(r.max_gb * (1 << 30)))


def _scene(st):
    """直播场景源：macOS 上开一块专用虚拟屏 + 只读场景窗口（/scene）；别的平台还没有（录像、推流退回原来的帧源）。"""
    from cyber_worker.automation.broadcast.scene import SceneFeed
    st.scene_view = {}
    st.base_url = getattr(st, "base_url", "http://127.0.0.1:9999")
    if sys.platform != "darwin" or st.app.live is None:
        return SceneFeed(None)

    def make():
        from cyber_worker.automation.io.mac_scene import MacSceneSource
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
        from cyber_worker.automation.io.mac_scene import MacSceneSource
        from cyber_worker.studio.cover import open_scene
        return MacSceneSource(lambda display_id: open_scene(
            st.user_data, display_id, f"{st.base_url}/scene?worker={quote(worker)}",
            dict(st.scene_view.get("storage") or {})), size=size, serial=None)

    return make


def _undo_from_chat(st, change_id: str) -> str:
    """聊天软件里点了「设置改了」下面的「撤销」：和页面上点撤销一样（routes/persona.undo）。"""
    try:
        undone = st.actions.undo(change_id)
    except (OSError, ValueError) as e:
        return f"撤销不了：{e}"
    if not undone:
        return "这一次已经撤销过了，或者工作室重启过、撤销不了了"
    st.live.mark_card(change_id, undone=True)
    return "撤销了，改回去了"


def _sticker_file(st, src: str) -> str | None:
    """页面取表情包的地址 → 本地图片（等后台换好字，和页面一样最多等 MADE_WAIT）。"""
    from cyber_worker.studio.routes.stickers import MADE_WAIT
    key = src.rsplit("/", 1)[-1] if src.startswith("/api/stickers/made/") else ""
    jobs = getattr(st, "sticker_jobs", None)
    path = jobs.wait(key, MADE_WAIT) if key and jobs is not None else None
    return str(path) if path is not None and path.is_file() else None


def _notifier(st, service):
    """推送分发器：助手、审核的事件推给各渠道；双向渠道收到的话交给助手 / 审核。"""
    from cyber_worker.engine.notify import Bot, Notifier
    from cyber_worker.engine.ports.notify import ASK, DONE, FAILED
    from cyber_worker.infra.notify import phone as phone_channel
    from cyber_worker.infra.notify.phone import PhoneChannel

    def approve(item_id: int):
        item = service.queue.get(item_id)
        if item is None:
            raise KeyError(item_id)
        return service.approve(item_id, item.draft)

    def reject(item_id: int):
        item = service.queue.get(item_id)
        if item is not None and item.status == "approved":  # 自动排上的（或者刚点过发、还没到点的）：先撤回来
            service.withdraw(item_id)
        return service.reject(item_id, "跳过")

    from cyber_worker.studio.lan_login import LanLogin

    st.notify_errors = {}
    login = st.app.config.login
    # 手机上输账号密码：只为要登录的那一下开的局域网小网页（和工作室分开，工作室照旧只认本机）
    st.lan_login = LanLogin(give=lambda worker, values: st.live.give_secrets(worker, values),
                            https=lambda: login.lan_https, cert_dir=st.app.config.paths.user_data / "lan")
    st.notifier = Notifier(say=lambda text: st.live.say(text),
                           login_link=st.lan_login.link, give_secrets=st.live.give_secrets,
                           hold=st.live.hold_answer, secrets_in_chat=lambda: login.secrets_in_chat,
                           spoken=lambda: (st.live.spoken, list(st.live.spoken_options), st.live.spoken_sticker),
                           undo=lambda change_id: _undo_from_chat(st, change_id),
                           sticker_file=lambda src: _sticker_file(st, src),
                           approve=approve if service else None,
                           reject=reject if service else None,
                           on_error=lambda bot_id, msg: notify.failed(st, bot_id, msg),
                           came_from=st.live.came_from, log=st.app.chat_log, recall=st.live.recall)
    st.phone_channel = PhoneChannel()  # 手机 App 的通知：和聊天软件同一个分发器，提醒的事、写法、按钮都一样
    st.notifier.put(Bot(phone_channel.BOT_ID, "手机 App", st.phone_channel, set(notify.DEFAULT_EVENTS),
                        source=phone_channel.SOURCE))

    st.desktop_channel = PhoneChannel()  # 桌面应用的通知：外壳按编号来取（routes/desktop），弹成系统通知
    st.factory_reset = FactoryReset()
    st.notifier.put(Bot(DESKTOP_BOT, "桌面应用", st.desktop_channel, {ASK, DONE, FAILED}))

    def tell(kind: str, payload: dict) -> None:
        st.phone_channel.event(kind, payload)
        st.desktop_channel.event(kind, payload)
        if kind == "end" and st.daily is not None:
            st.daily.ended(str(payload.get("run_id", "")), str(payload.get("status", "")), bool(payload.get("task")))
        st.notifier.event(kind, payload)
    st.live.notify = tell
    st.live.origin_of, st.live.restore_origin = st.notifier.origin_of, st.notifier.restore_origin
    notify.load_all(st)
    return st.notifier


def _stored_persona_line(app: App) -> str:
    """存着的人格里的名字和类型（页面每次说话会送更全的一句；这是还没送来时的底）。"""
    p = (app.persona_store.load() or [{}])[0] if app.persona_store is not None else {}
    if not p.get("name"):
        return ""
    return f"你叫「{p['name']}」" + (f"，人格是「{p['typeName']}」" if p.get("typeName") else "") \
        + (f"，{p['gender']}生" if p.get("gender") else "")


def _known_persona(app: App, live) -> None:
    """页面还没说过话（刚启动、定时任务、聊天软件发来的）：接着用上次说话时的那句；没有就用存着的人格拼个短的。"""
    p = (app.persona_store.load() or [{}])[0] if app.persona_store is not None else {}
    line, grit = spoken_persona.load(app.user_data, p) or (_stored_persona_line(app), p.get("grit"))
    live.persona = line
    if isinstance(grit, int) and 1 <= grit <= 10:
        live.grit = grit


def _hand(app: App) -> HandProfile:
    """按存着的人格定手感：名字定基础（一直不变），话量、活泼调快慢。"""
    p = (app.persona_store.load() or [{}])[0] if app.persona_store is not None else {}
    return HandProfile.of(str(p.get("name") or ""), int(p.get("talk") or 5), int(p.get("lively") or 5))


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
    """监控读的是哪个程序（发回复时要打开它）：读的那个工作流的窗口所属程序；找不到就用应用名。"""
    try:
        workflow = Workflow.load(app.platforms_dir / spec.app / "workflows" / f"{spec.workflow}.yaml")
        if workflow.window.device:
            return f"手机上的 {workflow.window.app}"
        return workflow.window.app or spec.app
    except (OSError, ValueError):  # 工作流挪走、读坏了：用应用名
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
                if spec is not None and run.ok and (run.new or run.first):  # 第一次读：代聊的人可能有话还没回
                    threading.Thread(target=drafter.handle, args=(spec, run), daemon=True, name="reply-draft").start()

            app.monitor.on_run = on_run
            # 在等你停手 / 在读：页面上要说清楚在等什么，能取消
            app.monitor.on_state = lambda key, state: api.state.studio.hub.publish(
                {"type": "monitor_state", "key": key, "state": state})
            app.monitor.start()
        if app.sweep_leftovers is not None:  # 上次工作室没正常退出：助手开过的程序还开着，现在关掉
            threading.Thread(target=app.sweep_leftovers, daemon=True).start()
        await api.state.studio.phones.start()  # 有配过对的手机：打开局域网入口
        quiet = QuietWatch(app.quiet, ProgramMute(lambda: api.state.studio.live.audio_tap_app),
                           lambda: api.state.studio.live.sounding_pids() | workflow_pids(app.runner),
                           lambda: settings.publish(api.state.studio))
        quiet.start()
        api.state.studio.live.resume_tasks()  # 上次重启打断的：都接好线了，从断的地方接着做
        yield
        st = api.state.studio
        st.live.stop_saving()  # 先停笔：下面收后台活会让正在做的事「没做成」，那不算数，留给下次接着做
        await st.phones.stop()
        # 收尾每一步限时：哪一步卡住（等模型回话、等子进程）就跳过，不让它拖住整个退出
        steps = [("免打扰", quiet.close), ("推送", st.notifier.close), ("局域网登录页", st.lan_login.stop)]
        if getattr(st, "downloads", None) is not None:
            steps.append(("下载", st.downloads.close))  # 没下完的视频：子进程一起结束
        if getattr(st, "stream", None) is not None:
            steps.append(("直播", st.stream.stop))  # 帧源释放前先结束推流
        steps += [("直播画面", st.scene.close), ("助手", st.live.release)]  # 留着的虚拟显示器和程序：程序放回原处再关
        if app.monitor is not None:
            steps.append(("监控", app.monitor.stop))
        if st.scheduler is not None:
            steps.append(("定时", st.scheduler.stop))
        if app.mcp is not None:
            steps.append(("MCP", app.mcp.close))  # 本机命令起的服务器子进程一起关掉
        if app.agents is not None:
            steps.append(("智能体", app.agents.close))
        if netproxy.current is not None:
            steps.append(("设备网络", netproxy.current.all_off))  # 设备上的代理改回来：抓包关了它就上不了网
        if app.netcap is not None:
            steps.append(("抓包", app.netcap.close))
        if getattr(st, "voice", None) is not None:
            steps.append(("语音播报", st.voice.close))
        if getattr(st, "device_watch", None) is not None:
            steps.append(("移动设备", st.device_watch.close))
        steps.append(("设备上读控件的服务", ui_tree.close_all))
        steps.append(("设备控制", device_touch.close_shared))  # 设备上的控制服务和端口转发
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
        def review_changed(item_id: int, before) -> None:  # 聊天里的卡片跟着变、刷新页面；新拿出来的再通知推送渠道
            st = api.state.studio
            st.hub.publish({"type": "review", "id": item_id})
            item = app.review.get(item_id)
            fresh = before is None or before.status == "held"
            if item is None or not (cards := holder.get("draft_cards")):
                return
            cards.changed(item, fresh)
            if fresh and item.status in ("pending", "approved") and not handed_over(item):
                at = datetime.fromisoformat(item.send_after) if item.status == "approved" and item.send_after else None
                holder["notifier"].review_added(item_id, item.to, item.draft,
                                                auto_at=day_word(at, datetime.now()) if at else "",
                                                need=str(meta_of(item).get("need") or ""))

        def online(at):  # 作息当免打扰时段：不在线的钟点，代聊不自动发、也不主动打扰
            return next_online((app.persona_store.load() or [None])[0] if app.persona_store is not None else None, at)

        service = Review(ObservedQueue(app.review, review_changed),
                         lambda text, **kw: holder["live"].start(text, **kw), lambda: holder["live"].state(),
                         on_sent=lambda item: holder.get("sent", lambda _: None)(item),
                         still=lambda item: holder.get("still", lambda _: True)(item),
                         auto=lambda item: holder.get("auto", lambda _: False)(item),
                         status_of=lambda run_id: holder["live"].run_status(run_id), device=publishing_device,
                         installed=publishing_packages, online=online)
    api.state.studio.live = LiveRunner(app.live, StudioLibrary(api.state.studio), cancel_error=Cancelled,
                                       agent=app.live_agent, plan=step, judge=judge, learn=learn, tidy=tidy, lessons=lessons,
                                       chat=chat, reach=reach,
                                       record=after_run(app, planner_state,
                                                        lambda: api.state.studio.hub.publish({"type": "tasks"})),
                                       read_text=_reader(app), review=service.add if service else None,
                                       motion=lambda: bool(app.effects and app.effects.enabled),
                                       game=_game_env(app) if sys.platform == "darwin" else None,
                                       route=coordinator(app, workers, lambda: _instant(api.state.studio)),
                                       icons={k: w.icon for k, w in workers.kinds.items()},
                                       kind_titles={k: w.title for k, w in workers.kinds.items()})
    api.state.studio.live.namer = (lambda title, goal: short_name(app.llm, title, goal) if app.llm is not None else "")
    api.state.studio.live.next_line = thinker(lambda: app.llm, lambda: _reply_persona(app, api.state.studio.live))
    api.state.studio.live.keep_display = app.config.assistant.keep_virtual_display
    if service is not None:
        api.state.studio.live.put_off = service.put_off
        api.state.studio.live.review_card = lambda n: card_of(item) if (item := service.queue.get(n)) else None
        api.state.studio.live.compose = composer(lambda: app.llm, lambda: _reply_persona(app, api.state.studio.live),
                                                 lambda: _recent_edits(service),
                                                 lambda: MemoryBook(app.memory_store).writing() if app.memory_store else ())
    # 聊天记录存在硬盘上：重启后助手窗照样能看到，模型也记得最近几轮
    if app.transcript is not None:
        api.state.studio.live.chat_log = ChatLog(app.transcript, app.config.paths.user_data / "assistant" / "chat.json")
    api.state.studio.live.glance_file = app.config.paths.user_data / "assistant" / "glance_ok.json"
    api.state.studio.live.checkpoints = app.checkpoints
    api.state.studio.live.restore_chat()
    if sys.platform == "darwin":  # 剪贴板：读用户复制的字、放长文字进去粘贴
        from cyber_worker.automation.io import mac_live
        api.state.studio.live.clipboard = (mac_live.read_clipboard, mac_live.write_clipboard)
        api.state.studio.live.clipboard_image = mac_live.write_clipboard_image
        api.state.studio.live.clipboard_files = mac_live.write_clipboard_files
    _known_persona(app, api.state.studio.live)
    # 操作音效不再从页面放的那一份送进声音总线：录像、直播都按帮手的步骤自己合成（broadcast.cursor），
    # 页面开着直播窗时再送一份会响两遍
    api.state.studio.live.recording = recording_of(app)
    api.state.studio.live.speech_models = app.config.paths.user_data / "models" / "speech"  # 视频帮手分析视频时的语音识别模型
    skills_for_pace = SkillStore()
    api.state.studio.live.chatty = lambda program: chatty(skills_for_pace, program)  # 聊天软件照真人的速度打字
    api.state.studio.live.read_words = skills_for_pace.read_words  # 读长内容：这个平台把「展开」「更多回复」叫什么
    api.state.studio.live.hand_of = lambda: _hand(app)  # 这个助手的手感（打字快慢、手稳不稳）
    api.state.studio.live.speech = SpeechService(app.config.paths.user_data / "models")  # 全程序共用的语音识别（助手听语音消息）
    api.state.studio.voice = VoiceService(app.config.paths.user_data / "models")  # 语音播报
    api.state.studio.narration = voice_broadcast.narration_of(api.state.studio)
    api.state.studio.live.on_step = api.state.studio.narration.begin
    api.state.studio.live.said_by = api.state.studio.narration.said_by
    api.state.studio.live.llm_env = _llm_env(app)  # 自动剪辑的子进程问说错重来用
    api.state.studio.live.model_of = lambda: _model_of(app)  # 卡片最底下一行：用的哪个模型
    api.state.studio.live.on_edit = lambda: api.state.studio.hub.publish({"type": "edits"})  # 视频页「剪好的视频」刷新
    api.state.studio.live.sound_on = lambda: bool(getattr(app.effects, "sound_enabled", False))  # 直播里的操作音效跟着开关
    api.state.studio.live.record_sound_on = lambda: app.config.recording.effects  # 录像里的单独一个开关
    program_audio.quiet_until = app.quiet.until  # 免打扰时听语音只录不放
    from cyber_worker.studio import cover
    # 投屏的声音进录像；听语音消息也用它
    api.state.studio.live.audio_tap_app = program_audio.helper = cover.app_path(app.config.paths.user_data, cover.AUDIO_TAP)
    api.state.studio.live.video_dir = app.config.paths.user_data / "videos"  # 视频帮手下载、分析的视频放这里（和视频页同一处）
    api.state.studio.live.capture_dir = app.config.paths.user_data / "captures"  # 图片库（show 卡片里截的图、本机图片）
    st0 = api.state.studio
    st0.card_snap = CardSnap(getattr(st0, "base_url", "http://127.0.0.1:9999"), app.config.paths.user_data / "notify" / "cards",
                             helper=lambda: str(headless.helper(app.config.paths.user_data)),
                             theme=lambda: "light" if app.config.studio.theme == "light" else "dark")
    st0.chat_shot = ChatShot(lambda: getattr(st0, "base_url", "http://127.0.0.1:9999"), app.config.paths.user_data / "captures",
                             helper=lambda: str(headless.helper(app.config.paths.user_data)), theme=st0.card_snap.theme,
                             persona=lambda: (app.persona_store.load() or [None])[0] if app.persona_store is not None else None)
    # 有图形积木的卡片截成图发给推送机器人（和助手窗口一模一样）；没连机器人就不截
    st0.live.card_snap = lambda card: (
        st0.card_snap(card) if getattr(st0, "notifier", None) and set(st0.notifier.bots) - {"phone", DESKTOP_BOT} else None)
    api.state.studio.live.parse_file = app.config.paths.user_data / parse_service.FILE  # 下载找不到视频时用的解析地址
    api.state.studio.live.downloads = lambda: videos.queue_for(api.state.studio)  # 助手下的视频排进视频页的下载队列
    api.state.studio.live.inbox = browser_downloads.Inbox(app.config.paths.user_data)  # 助手的浏览器下载下来的文件
    if app.mcp is not None:  # 设置 › MCP 的状态变了（连上、断了、写好中文名字）：设置页刷新
        app.mcp.on_change = lambda: api.state.studio.hub.publish({"type": "mcp"})
    api.state.studio.live.mcp = app.mcp
    if app.agents is not None:  # 设置 › 智能体 的状态变了（装好、登录好）：设置页刷新
        app.agents.on_change = lambda: api.state.studio.hub.publish({"type": "agents"})
    api.state.studio.live.agents = app.agents
    api.state.studio.live.netcap = app.netcap
    api.state.studio.live.is_urgent = lambda text: urgent.happening(app.llm, text)
    checker = Attribution(app, api.state.studio.live)
    api.state.studio.live.check_sources = checker.check
    api.state.studio.live.touch_up = lambda *a: touch_up.repair(app.llm, *a)
    api.state.studio.live.opinions = lambda *a: opinions.checked(app.llm, *a)
    api.state.studio.live.unsaid = lambda said, text: grounded.unsaid(app.llm, said, text)
    api.state.studio.live.final_review = lambda said, answer, looked, idle=False, on_screen="", read=(): final_check.review(
        app.llm, said, answer, looked,
        known="；".join(planner_state["memory_book"].lines()) if app.config.assistant.remember else "", likes=taste_of(app),
        idle=idle, on_screen=on_screen, read=read)
    api.state.studio.live.eligibility = lambda said, answer: eligibility.flaw(app.llm, said, answer)
    api.state.studio.live.source_conflicts = lambda *asked: source_conflicts.review(app.llm, *asked)
    api.state.studio.live.unseen_rest = lambda *asked: unseen_rest.matters(app.llm, *asked)
    api.state.studio.live.rethink = (  # 卡住时开个新对话换个思路
        lambda goal, tried, screen: second_opinion.rethink(app.llm, goal, tried, screen))
    api.state.studio.live.summarize = (  # 视频分析的总结
        lambda title, shots, seconds=0, grids=(): video_summary.summarize(app.llm, title, shots, seconds, grids))
    api.state.studio.live.look = lambda png, ask: zoom.look(app.llm, png, ask) if app.llm is not None else ""
    api.state.studio.live.see = lambda data, ask: zoom.see(app.llm, data, ask) if app.llm is not None else ""
    api.state.studio.live.react = planner_state["stickers"].react  # 回插话时也按「表情」那一档配表情包
    api.state.studio.live.look_whole = (
        lambda png, ask: zoom.look_whole(app.llm, png, ask) if app.llm is not None else ("", None))
    api.state.studio.live.pick_frame = (  # 按看到的滑：一路截下来的几种样子里挑最对的
        lambda png, want, n, skip=None: zoom.pick_frame(app.llm, png, want, n, skip) if app.llm is not None else None)
    api.state.studio.live.check_frame = (  # 按看到的滑：松手前再看一眼调好的这一张对不对
        lambda png, want: zoom.check_frame(app.llm, png, want) if app.llm is not None else None)
    api.state.studio.live.ocr = app.runner.ocr.read if app.runner.ocr else None  # 放大后认字：先用认字的小模型
    api.state.studio.live.read_placed = _placed_reader(app)
    api.state.studio.live.ocr_engine = app.runner.ocr  # 打牌：截图认牌
    if app.rule_store is not None:
        api.state.studio.live.rule_book = RuleBook(app.rule_store)  # 游戏的规则本：记忆里能看能改
    if app.thing_store is not None:
        api.state.studio.live.thing_book = ThingBook(app.thing_store)  # 画面上的东西：牌的花色样子
    api.state.studio.live.extract = (  # 抽取内容：整页文字交给模型按一句要求挑
        lambda text, query, **kw: page_extract.extract(app.llm, text, query, **kw) if app.llm is not None else ("", True))
    api.state.studio.live.locate = lambda png, ask: zoom.locate(app.llm, png, ask) if app.llm is not None else None
    api.state.studio.live.locate_many = (
        lambda png, names: zoom.locate_many(app.llm, png, list(names)) if app.llm is not None else [None] * len(names))
    api.state.studio.live.solve = (  # 看图做题：题目原文和图一起给模型，按点的先后给出每一处
        lambda png, task, skip=(): zoom.solve(app.llm, png, task, list(skip)) if app.llm is not None else [])
    api.state.studio.live.qr_judge = (  # 扫码登录拿不准（码读不出、字看不懂、好几个码）时问模型
        lambda png, n: qr_judge.judge(app.llm, png, n) if app.llm is not None else None)
    api.state.studio.live.same_cell = (  # 点过的格子是选上了还是换了新图：程序拿不准时问模型
        lambda before, after: zoom.same_cell(app.llm, before, after) if app.llm is not None else None)
    api.state.studio.live.same_files = (  # 交出去之前核对附件是不是要交的那几个
        lambda files, screen: zoom.same_files(app.llm, files, screen) if app.llm is not None else (None, ""))
    api.state.studio.live.is_it = (  # 点之前核对选中的那处是不是要找的
        lambda png, what: zoom.is_it(app.llm, png, what) if app.llm is not None else (None, ""))
    api.state.studio.live.pick_main = (  # 按一样东西挑格子：只挑它是主角的，只在背景里露一点的另列
        lambda png, what, n, skip=(): zoom.pick_main(app.llm, png, what, n, list(skip)))
    api.state.studio.live.pick_cells = (  # 格子题按格子判断：回含有题目要的东西（哪怕一部分）的格子编号
        lambda png, what, n, only=(), skip=(): zoom.pick_cells(app.llm, png, what, n, list(only), list(skip))
        if app.llm is not None else None)
    api.state.studio.live.rank_marks = (  # 同样的东西有好几个：标号让看图模型打把握，挑最可能的
        lambda png, what, want, n: zoom.rank_marked(app.llm, png, what, want, n) if app.llm is not None else {})
    api.state.studio.live.locate_all = (
        lambda png, what, skip=(): zoom.locate_all(app.llm, png, what, list(skip)) if app.llm is not None else [])
    api.state.studio.live.fix_speakers = lambda said: speaker_fix.fix(app.llm, said) if app.llm is not None else ({}, {}, set())
    api.state.studio.live.name_speakers = lambda said, names, lyrics, shots: speaker_fix.finish(
        app.llm, said, names, lyrics, shots)
    api.state.studio.live.find_moment = (  # 在分析过的视频里找片段
        lambda query, shots, grids, read, progress, stop, vectors=None, found=None, context="": video_find.find(
            app.llm, query, shots, grids, read, progress, stop, vectors, api.state.studio.live.embed, found, context,
            grid_image.compose))
    api.state.studio.live.clip_range = ClipRanges(lambda: app.llm)  # 把「某某那一段」剪下来：找全开头结尾、凑总长
    shelf = models.Shelf(app.config.paths.user_data / "models")  # 本机小模型：用到时先问用户，再下
    api.state.studio.live.models = api.state.studio.models = shelf  # 设置 › 功能组件也看这一个
    api.state.studio.packs = Packs(app.config.paths.user_data)  # 资源包（表情包图片）
    api.state.studio.live.publish_device = publishing_device  # 发内容：接着的手机上装了那个应用就用它
    api.state.studio.live.publish_packages = publishing_packages
    api.state.studio.live.app_market = AppMarket()  # 往设备上装应用：找安装包、下载、读签名
    names = api.state.studio.live.device_apps = DeviceCache(  # 助手每一步都看得到设备上装了什么
        lambda: getattr(api.state.studio.device_watch, "label", ""), read_names, ())
    api.state.studio.live.phone_files = DeviceFiles(app.config.paths.user_data / "phone_files")
    api.state.studio.live.tablet = DeviceMedia()  # to_tablet：把视频放进 USB 接着的手机 / 平板相册
    api.state.studio.mobile = MobileKit(app.config.paths.user_data / "mobile")  # 移动设备组件：投屏工具 + adb
    api.state.studio.mobile.activate()
    api.state.studio.device_watch = DeviceWatch(  # 手机 / 平板插上、拔掉：设置页那一行马上跟着变；多接一台时问用哪台
        lambda label: (api.state.studio.hub.publish({"type": "mobile", "device": label}), names()),  # 插上就先读好名单
        on_added=lambda added: devices.ask_which(api.state.studio.live, added),
        on_plugged=devices.plugged).start()
    if app.netcap is not None and app.config.netcap.mobile:  # 用着手机 / 平板时它的网络请求也进抓包
        netproxy.current = devices.device_net(app.netcap, api.state.studio.live)
    api.state.studio.live.make_embed = lambda: clip.Clip(models.folder(shelf.root, "clip"))
    if models.ready(shelf.root, "clip"):  # 画面搜索模型已经在本机：按画面找人找物先用它挑候选
        api.state.studio.live.embed = api.state.studio.live.make_embed()
    api.state.studio.live.make_image_embedder = lambda: dino.Dino(models.folder(shelf.root, "dino"))
    # 认整体：一直接上；模型没下时第一次用到先问你下不下（tools/whole.ready），后台进程用到才起
    api.state.studio.live.segmenter = SamSegmenter(models.folder(shelf.root, "sam3"))
    shell = str(headless.helper(app.config.paths.user_data))  # 后台网页窗口：直接读不到的网页用它再读（只读）
    api.state.studio.live.web = HttpWebLookup(render=lambda url: page_read.read(url, path=shell),
                                               lister=lambda url: page_list.read(url, path=shell))
    api.state.studio.live.idle_ask = yielding
    if app.llm is not None:  # 以前分析的视频补写总结：没事干时在后台一个个补（按内容找视频靠它）
        threading.Thread(target=api.state.studio.live.backfill_summaries, args=(threading.Event(),), daemon=True,
                         name="backfill-summaries").start()
    if app.llm is not None:  # 助手录像按「做的哪类事」归类：没事干时在后台归，视频页按类别筛
        live = api.state.studio.live

        def topics_when_idle(titles, known):
            with yielding():
                return recording_topic.categorize(app.llm, titles, known)
        threading.Thread(target=recording_topics.run, daemon=True, name="recording-topics", args=(
            recording_of(app)["root"], topics_when_idle,
            lambda: not live.busy(), threading.Event()),
            kwargs={"on_done": lambda: api.state.studio.hub.publish({"type": "recording_saved"})}).start()
    learn_choices(app, api.state.studio, planner_state)
    api.state.studio.scene = api.state.studio.live.scene = _scene(api.state.studio)
    api.state.studio.live.scene_for = _scene_for(api.state.studio)
    holder["live"] = planner_state["live"] = api.state.studio.live
    if app.llm is not None:  # 每天补一次最近流行的梗
        planner_state["memes"].keep_fresh(threading.Event())
    api.state.studio.review = service
    planner_state["review"] = service
    holder["notifier"] = _notifier(api.state.studio, service)
    if service is not None and app.live is not None:  # 用户点了「确认发送」的，后台排着交给助手去发
        threading.Thread(target=service.run_forever, daemon=True, name="review-send").start()
    # 监控读到新消息 → 模型拟回复 → 进审核（只拟不发）
    book = api.state.studio.wingman = WingmanBook(app.wingman_store) if app.wingman_store is not None else None
    if book is not None:
        holder["sent"], holder["still"], holder["auto"] = on_sent(book), still(book), auto(book)
    api.state.studio.draft_cards = holder["draft_cards"] = DraftCards(
        api.state.studio.live, app.review, api.state.studio.hub.publish, book) if service else None

    def tell(title: str, text: str) -> None:  # 聊天里说一声；有标题的（要用户拿主意、要他办）推到手机
        api.state.studio.live.mention(text)
        if title:
            holder["notifier"].publish(Notice(REVIEW, title, text))
    api.state.studio.drafter = ReplyDrafter(
        lambda: app.llm, lambda: _reply_persona(app, api.state.studio.live), service.add,
        edits=lambda: _recent_edits(service), program=lambda spec: _monitor_program(app, spec),
        coach=coach(book, api.state.studio.hub.publish, service.drop_held, service.supersede,
                    sent=service.lines_to, tell=tell, online=online) if book and service else None,
        hear=lambda spec, lengths, who: ears.hear(spec, lengths, who),
        eyes=PictureEyes(lambda: app.llm if getattr(app.llm, "model", "") else None)) if service else None
    if app.monitor is not None and book is not None:  # 代聊的人发来语音：点开听；正聊得来时看得勤
        def again(key: str) -> None:
            app.monitor.read_afresh(key)
            api.state.studio.drafter.forget(key)
        ears = Ears(app.monitor, book, api.state.studio.live, shelf, again)
        app.monitor.watch.speech = api.state.studio.live.speech
        if app.live is not None and service is not None:
            upkeep = Upkeep(book, lambda: app.llm, tell, lambda name: [again(m.key) for m in app.monitor.watch.monitors()
                                                                      if m.name == name],
                            api.state.studio.hub.publish, api.state.studio.live.busy, online,
                            openers=Openers(
                                book, lambda: app.llm, service.add, waiting=waiting_in(service), fresh=fresh_of(app.monitor),
                                spec=lambda name: next((m for m in app.monitor.watch.monitors() if m.name == name), None),
                                persona=lambda: _reply_persona(app, api.state.studio.live),
                                program=lambda spec: _monitor_program(app, spec), tell=tell, online=online,
                                publish=api.state.studio.hub.publish).tick)
            threading.Thread(target=upkeep.run_forever, args=(threading.Event(),), daemon=True, name="wingman-upkeep").start()
        app.monitor.lively = lambda m: (p := book.match(m.name, "")) is not None and lively(p)
    if app.monitor is not None and hasattr(app.monitor.watch, "device_in_use"):  # 助手在手机上干活时，监控先别看它
        app.monitor.watch.device_in_use = api.state.studio.live.using_device
    api.state.studio.scheduler = None
    # 人格存在 state.db：人格页和助手都改它（助手改了推 persona 事件，页面重新拉）
    api.state.studio.persona = PersonaBook(app.persona_store, api.state.studio.hub.publish)
    # 做成一件事按难度记修为：先排着，页面领走时加进人格、放吃经验的动画
    api.state.studio.growth = TaskXp(
        app.growth_store, api.state.studio.hub.publish,
        DoneSound(lambda: app.chime("done"), lambda: app.config.studio.assistant_sounds))
    # 每日小任务：今天三个、做没做成；做成按记修为那一刻算（判过真做成，不是交了差就算）
    installed = DeviceCache(lambda: api.state.studio.device_watch.label, read_packages, None)
    daily = api.state.studio.daily = Daily(app.daily_store, daily_facts(app, installed), who=lambda: audience(app),
                                           on_change=lambda: api.state.studio.hub.publish({"type": "daily"}),
                                           device=lambda: device_kind(api.state.studio.device_watch.label),
                                           installed=installed)
    api.state.studio.live.growth = counted(api.state.studio.growth.earn, daily)
    api.state.studio.live.quick_judge = outcome_judge(app, think=False)
    api.state.studio.live.rewarm = lambda: planner_state["rewarm"]()
    api.state.studio.live.free_context = lambda: planner_state["rewarm"](now=True)
    api.state.studio.live.turn_over = planner_state["turn_over"]
    planner_state["working"] = api.state.studio.live.working  # 有事在做时不预热
    if app.schedule is not None:  # 定时任务：到点把那句话交给助手，和你自己说一句一样
        live = api.state.studio.live
        api.state.studio.scheduler = Scheduler(
            app.schedule, lambda text: live.start(text, live.persona, unattended=True), live.run_status, live.busy,
            on_change=lambda: api.state.studio.hub.publish({"type": "schedule"}))
        planner_state["schedule"] = api.state.studio.scheduler
        if app.live is not None:
            threading.Thread(target=api.state.studio.scheduler.run_forever, daemon=True, name="schedule").start()
    # 软件操作清单：助手的「查 / 做」，改人格、设置、记忆、定时
    api.state.studio.actions = planner_state["actions"] = api.state.studio.live.actions = Registry(
        api.state.studio, api.state.studio.persona)
    app.prune_audit(date.today())  # 保留期以前的审计记录和截图
    _prune_recordings(app)
    api.state.studio.migrate_layout()  # 以前的 flows/、templates/ 挪成 workflows/
    library.migrate(app.config.paths.user_data / "videos")  # 以前平铺的视频：每个搬进自己的文件夹
    library.group_numbered(app.config.paths.user_data / "videos")  # 以前一次挑了几个下的「标题 (1)」「(2)」：归成一部剧
    library.tidy_series(app.config.paths.user_data / "videos")  # 剧名里还带着分类标签、[完結] 这类的：改干净
    api.state.studio.collect_garbage()  # 工作流目录里没人用的旧图（重新录制、换画面留下的，过了几天撤销也用不上了）
    Activity(api.state.studio).link_old_runs()  # 以前的工作流运行：对上是哪件事里跑的
    hotkeys.bind(api.state.studio)  # 全局快捷键：配置的键被占用时自动换一个，界面上会提示
    _warm_ocr(app)
    # 操作清单也在每件事都一样的那段里：建好了才预热。还没说过话的新用户先不读：读完要一分钟，第一句「你好」会排在后面干等
    newcomer = not any((app.config.paths.user_data / "runs").glob("*.jsonl"))
    reading = None if newcomer else planner_state["rewarm"]()
    api.state.studio.live.unread = reading is None
    if app.live is not None:
        threading.Thread(target=planner_state["prefix_watch"].run_forever, args=(threading.Event(),), daemon=True,
                         name="prefix-watch").start()

    for r in (apps.router, edit.router, record.router, run.router, preview.router, hotkeys.router, review.router,
              schedule.router, persona_routes.router,
              game_rules.router, memory.router, parse.router,
              settings.router, packs.router, monitors.router, llm.router, assistant.router, recordings.router, stream.router,
              notify.router, phones.router, phone_upload.router, phone_app.router,
              mcp_routes.router, agent_routes.router, network_routes.router, commands.router, debug.router, desktop.router,
              videos.router, edited_videos.router, stickers.router, model_routes.router, files.router,
              images.router, share.router, voice_broadcast.router, voice_talk.router, tasks.router, watching.router):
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

    @api.get("/m")
    def phone_page():  # 手机上的助手小窗（studio/phone_access.py）
        return FileResponse(STATIC / "phone.html")

    @api.get("/pair")
    def pair_page():
        return FileResponse(STATIC / "pair.html")

    @api.get("/snap")
    def snap_page():  # 推送机器人的卡片截图（studio/card_snap.py）
        return FileResponse(STATIC / "snap.html")

    @api.get("/chat-shot")
    def chat_shot_page():  # 导出聊天截图时后台网页打开的（studio/chat_shot.py）
        return FileResponse(STATIC / "chat-shot.html")

    @api.get("/api/chat-shot/{key}")
    def chat_shot_job(key: str):
        job = api.state.studio.chat_shot.job(key)
        return job if job is not None else Response(status_code=404)

    @api.get("/api/snap/{key}")
    def snap_card(key: str):
        card = api.state.studio.card_snap.card(key)
        return card if card is not None else Response(status_code=404)

    @api.get("/review")
    def review_page():
        return FileResponse(STATIC / "review.html")

    @api.get("/api/build")
    def build():
        return {"build": build_id()}

    @api.get("/favicon.ico", include_in_schema=False)
    def favicon():
        # 页面自己写了图标地址；浏览器打开非 HTML 页面时仍会默认请求这个地址
        return FileResponse(STATIC / "logo.png", headers={"Cache-Control": "max-age=86400"})

    @api.middleware("http")
    async def no_stale_frontend(request, call_next):
        # 本地工具：前端文件每次都向服务端确认（ETag 未变则 304），升级后不会用到旧的 JS
        response = await call_next(request)
        pages = ("/", "/audit", "/apps", "/persona", "/init", "/schedule", "/review", "/m", "/pair")
        if request.url.path in pages or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    api.mount("/static", StaticFiles(directory=STATIC), name="static")
    api.add_middleware(LocalOnly)  # 只接受本机 studio 页面发来的请求（防别的网页、DNS 重绑定）
    st = api.state.studio
    st.phones = PhoneAccess(api, st.user_data / "lan", changed=st.hub.publish)  # 手机走的局域网入口，和本机入口分开
    return api
