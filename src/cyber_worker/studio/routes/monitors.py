"""监控：应用页「监控」标签的卡片、监控详情（每次读取、那次的画面、设置）、暂停 / 继续、现在读一次、全部暂停。
设置文件归 adapters/monitors，盯着、对齐归 engine/monitor；这里只展示和提交。"""

from __future__ import annotations

import threading
import time
import uuid
from collections import Counter
from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.adapters.monitors import (
    MonitorConfig,
    Region,
    list_monitors,
    load_monitor,
    monitor_path,
    new_id,
    save_monitor,
)
from cyber_worker.config import save_value
from cyber_worker.flow.anchors import save_target_crop
from cyber_worker.flow.io.base import CalibrationError, stable_title
from cyber_worker.flow.locator.text import in_points, suggest
from cyber_worker.flow.schema import MAIN, Click, Flow, Hover, Read, Wait, Window
from cyber_worker.flow.screenshot.storage import read_image, write_image
from cyber_worker.flow.vision.detect import frame_changed
from cyber_worker.flow.vision.template import pick_target
from cyber_worker.studio.routes.edit import NewFlow, _frame, create_flow, studio
from cyber_worker.studio.state import DRAFT

router = APIRouter(prefix="/api/monitors")


def _loop(st):
    if st.app.monitor is None:
        raise HTTPException(503, "监控没有启动")
    return st.app.monitor


def _flow_names(st, platform: str) -> dict[str, str]:
    """流程文件名 → 显示名。"""
    out = {}
    for p in sorted((st.root / platform / "flows").glob("*.yaml")):
        if not p.name.endswith(".pages.yaml"):
            try:
                out[p.stem] = Flow.load(p).name
            except Exception:  # noqa: BLE001, S112 —— 读不出来的流程不列
                continue
    return out


def summary(st, platform: str, mid: str, cfg: MonitorConfig, names: dict[str, str], today: date) -> dict:
    """卡片上要的：名字、用哪个流程怎么读、状态、最近一次、今天读到几条新的、最新一条。"""
    key = f"{platform}/{mid}"
    store = st.app.monitor.store if st.app.monitor else None
    runs = store.runs(key, 200) if store else []
    last = runs[0] if runs else None
    latest = next((p.text for r in runs if r.ok for p in reversed(r.new)), "")
    status = "paused" if cfg.paused else "error" if last is not None and not last.ok else "watching"
    return {
        "key": key, "id": mid, "name": cfg.name, "flow": cfg.flow, "flow_name": names.get(cfg.flow),
        "inputs": cfg.inputs, "signal": cfg.signal is not None, "every_minutes": cfg.every_minutes, "paused": cfg.paused,
        "every_seconds": cfg.every_seconds,
        "state": st.app.monitor.states.get(key) if st.app.monitor else None,  # 在等你停手 / 在读
        "status": status, "latest": latest,
        "today_new": sum(len(r.new) for r in runs if r.ok and r.at[:10] == today.isoformat()),
        "last": last and {"at": last.at, "ok": last.ok, "reason": last.reason, "new": len(last.new)},
    }


def app_monitors(st, platform: str, today: date) -> list[dict]:
    names = _flow_names(st, platform)
    return [summary(st, p, mid, cfg, names, today) for p, mid, cfg in list_monitors(st.root) if p == platform]


@router.get("/status")
def status(request: Request):
    """顶部「在盯 N 个」：开着的监控有几个、是不是全部暂停了。"""
    st = studio(request)
    active = sum(not cfg.paused for _, _, cfg in list_monitors(st.root))
    return {"watching": active, "paused": bool(st.app.monitor and st.app.monitor.paused)}


class Paused(BaseModel):
    paused: bool


@router.put("/status")
def set_paused(body: Paused, request: Request):
    """全部暂停 / 继续：写进 config.toml，重启 studio 也记得。"""
    st = studio(request)
    _loop(st).paused = body.paused
    st.app.config.monitor.paused = body.paused
    if st.app.config_path:
        save_value(st.app.config_path, "monitor", "paused", body.paused)
    return status(request)


def _cfg_path(st, platform: str, mid: str) -> Path:
    path = monitor_path(st.root / platform, mid).resolve()
    if not path.is_relative_to(st.root.resolve()) or not path.exists():
        raise HTTPException(404, "这个监控已经不在了：回到应用页看看")
    return path


def _read_flow(st, p: Path) -> dict | None:
    """能拿来监控的流程（有「读取」步骤、不会发送）的摘要；不能的返回 None。"""
    try:
        f = Flow.load(p)
    except Exception:  # noqa: BLE001
        return None
    if not any(isinstance(s, Read) for s in f.steps) or any(getattr(s, "sends", False) for s in f.steps):
        return None
    return {"stem": p.stem, "name": f.name, "variables": f.variables, "notes": f.variable_notes,
            "id": st.flow_id(p), "read_only": f.read_only,  # 只读的才能「一直读」
            "new_at": next(s.new_at for s in reversed(f.steps) if isinstance(s, Read))}  # 「怎么知道是新的」按它说


def _read_flows(st, platform: str) -> list[dict]:
    """流程库里可以用来监控的流程。"""
    paths = sorted((st.root / platform / "flows").glob("*.yaml"))
    return [f for p in paths if not p.name.endswith(".pages.yaml") and (f := _read_flow(st, p))]


def _draft_path(st, platform: str, flow_id: str) -> Path:
    """「加一个监控」在建的草稿流程：要是这个应用的草稿。"""
    path = st.flow_path(flow_id)
    if not flow_id.startswith(DRAFT) or not path.is_relative_to((st.drafts / platform).resolve()):
        raise HTTPException(400, "这个流程不是正在建的监控用的：回到上一步重新录")
    return path


def _main_window(st, platform: str) -> dict | None:
    """这个应用的流程里最常用的主窗口（程序 + 标题），尺寸取最后一个：录新的读取流程时直接用它，不用再点一下窗口。"""
    seen: dict[tuple[str, str | None], dict] = {}
    count: Counter = Counter()
    for p in sorted((st.root / platform / "flows").glob("*.yaml"), key=lambda p: p.stat().st_mtime):
        if p.name.endswith(".pages.yaml"):
            continue
        try:
            w = Flow.load(p).window
        except Exception:  # noqa: BLE001, S112
            continue
        key = (w.app, w.title)
        count[key] += 1
        seen[key] = {"app": w.app, "match_title": w.title, "width": w.width, "height": w.height}
    return seen[count.most_common(1)[0][0]] if count else None


SIGNAL_W, SIGNAL_H = 360, 56  # 猜的信号区域：点的那一行（点），要盖到这一行右边：未读数多半在时间下面


@router.get("/new")
def new_info(request: Request, app: str, flow: str | None = None, draft: str | None = None):
    """「加一个监控」要的：能拿来读的流程、录新流程用的主窗口；选好了流程的话，再猜一块信号区域：录的时候点的第一行（未读数多半就在那一行），
    连同那一刻的画面，界面上可以拖着换一块。"""
    st = studio(request)
    if not (st.root / app).is_dir():
        raise HTTPException(404, "这个应用已经不在了：回到应用页看看")
    flows = _read_flows(st, app)
    out = {"app_title": st.app_title(app), "flows": flows, "flow": None, "signal": None, "frames": [],
           "window": _main_window(st, app)}
    path = _draft_path(st, app, draft) if draft else st.root / app / "flows" / f"{flow}.yaml"
    chosen = _read_flow(st, path) if draft else next((f for f in flows if f["stem"] == flow), None)
    if chosen is None:
        return out
    out["flow"] = chosen
    out["frames"] = _signal_frames(st, Flow.load(path), st.flow_id(path))
    out["signal"] = out["frames"][0] if out["frames"] else None
    return out


def _signal_frames(st, f: Flow, flow_id: str) -> list[dict]:
    """「什么时候读 › 有提示时」可以挑的画面：一路点开时经过的每个画面（点之前的样子，红点、未读数多半在这里），
    最后是要读的那个画面。第一张猜一块：点的那一行（未读数多半在这一行右边）。"""
    out = []
    for s in f.steps:
        if not isinstance(s, (Click, Hover)) or not s.shot or not (f.base_dir / s.shot).exists():
            continue
        w = f.window_for(s.win)
        region = None
        if not out:
            x, y = max(0.0, s.x - 80), max(0.0, s.y - SIGNAL_H / 2)
            region = {"x": round(x), "y": round(y), "w": round(min(SIGNAL_W, w.width - x)), "h": SIGNAL_H}
        label = "点开之前" if not out else f"第 {len(out) + 1} 个画面"
        out.append({"url": st.file_url(f.base_dir / s.shot), "width": w.width, "height": w.height, "region": region,
                    "win": s.win or MAIN, "label": label})
    read = next((s for s in reversed(f.steps) if isinstance(s, Read)), None)
    key = read.win if read else None
    latest = st.latest.get(flow_id, {}).get(key or MAIN)
    shot = latest.path if latest else f.shown_reference(key)
    if shot is not None and shot.exists():
        w = f.window_for(key)
        out.append({"url": st.file_url(shot), "width": w.width, "height": w.height, "region": None,
                    "win": key or MAIN, "label": "要监控的画面"})
    return out


class OtherWindow(BaseModel):
    app: str
    match_title: str | None = None
    width: int
    height: int


@router.post("/signal-frame")
def signal_frame(body: OtherWindow, request: Request):
    """「有提示时 › 别的窗口」：截一张那个窗口现在的样子（不激活、不动鼠标），在上面点红点。"""
    st = studio(request)
    window = Window(app=body.app, title=body.match_title, width=body.width, height=body.height)
    try:
        geo = st.app.io.locate_window(window)
        img = st.app.io.capture(geo)
    except CalibrationError as e:
        raise HTTPException(400, str(e)) from e
    path = st.user_data / "frames" / f"signal-{uuid.uuid4().hex[:12]}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    write_image(path, img)
    return {"url": st.file_url(path), "width": window.width, "height": window.height, "region": None,
            "window": window.model_dump(mode="json", exclude_none=True), "label": body.match_title or body.app}


class MonitorFlow(BaseModel):
    app: str
    name: str  # 监控的名字：流程叫「读「名字」」
    window_app: str
    title: str | None = None
    width: int
    height: int
    keep_steps: bool = True  # 「一直开着」直接读：不要上次录到的点击


@router.post("/flow")
def monitor_flow(body: MonitorFlow, request: Request):
    """「加一个监控」要用的流程（叫「名字 · 监控用」）：先建成草稿，点「完成」时才进流程库（中途不做了不会在流程页留下半成品）。
    上次没做完、同名同窗口的草稿接着用，不再多出 -2、-3；窗口换了就把旧草稿删掉重建。"""
    st = studio(request)
    name = f"{body.name.strip() or '新监控'} · 监控用"  # 流程页上一看就知道是给哪个监控用的
    want = (body.window_app, body.title or None, body.width, body.height)
    for p in sorted((st.drafts / body.app / "flows").glob("*.yaml")):
        if p.name.endswith(".pages.yaml"):
            continue
        try:
            f = Flow.load(p)
        except Exception:  # noqa: BLE001, S112
            continue
        if f.name != name:
            continue
        if (f.window.app, f.window.title, f.window.width, f.window.height) == want:
            if not body.keep_steps and f.steps:
                f.steps = []
                f.dump(p)
            return st.describe(st.flow_id(p))
        st.delete(st.flow_id(p))
    return create_flow(NewFlow(name=name, app=body.window_app, title=body.title, width=body.width,
                               height=body.height, platform=body.app), request)


class OpenStep(BaseModel):
    flow_id: str
    x: float
    y: float
    win: str | None = None


OPEN_WAIT = 1.0  # 点下去以后等这么久再截图（群、页面打开要一点时间）


@router.post("/open-step")
def open_step(body: OpenStep, request: Request):
    """「读哪里」在截图上点了一下（要读的还藏在列表里）：真的去点开它，再截一张新图；这一下记进流程，以后每次读之前照着点。
    以后怎么找它：点在一段固定的字上就按文字找（群在列表里换了位置也找得到），不然按图找，都不行才按位置。
    点一下没反应（QQ 窄窗口要双击才打开）就再双击一下。点开的是一个新窗口（聊天窗口单独弹出来）就记成流程的另一个窗口，
    新图换成它。返回流程详情 + 新图是哪个窗口（win）+ 点的是什么（label，标签上显示）。"""
    st = studio(request)
    path = st.flow_path(body.flow_id)
    flow = Flow.load(path)
    key = None if body.win in (None, MAIN) else body.win
    window = flow.window_for(key)
    try:
        before_img, scale, _ = _frame(st, body.flow_id, flow, "latest", key)
    except HTTPException:  # 刚选好窗口：只有建流程时截的那张
        before_img, scale, _ = _frame(st, body.flow_id, flow, "reference", key)
    sid = f"s{len(flow.steps) + 90}"
    step = Click(id=sid, x=round(body.x, 1), y=round(body.y, 1), win=key)
    ocr = getattr(st.app.runner, "ocr", None)
    target = None
    if ocr is not None:
        try:
            target = suggest(in_points(ocr.read(before_img), scale), body.x, body.y)
        except Exception:  # noqa: BLE001 —— 认不出字就按图找
            target = None
    if target is not None:
        step.locate, step.text_target = "text", target
    elif (box := pick_target(before_img, body.x, body.y, scale)) is not None:
        bx, by, bw, bh = box
        crop = before_img[int(by * scale):int((by + bh) * scale), int(bx * scale):int((bx + bw) * scale)].copy()
        step.target = save_target_crop(path, sid, crop, box, scale, keep_existing=True)
    io = st.app.io
    seen = {(w.app, w.title) for w in io.list_windows()}

    def job(gate):
        geo = io.calibrate(window, avoid=flow.other_titles(key))
        io.move_mouse(*geo.to_screen(body.x, body.y))
        io.click("left")
        time.sleep(OPEN_WAIT)
        shot, count = io.capture(geo), 1
        fresh = [w for w in io.list_windows() if (w.app, w.title) not in seen and w.app.lower() == window.app.lower()]
        if not fresh and (shot.shape != before_img.shape or not frame_changed(before_img, shot)):
            io.click("left")  # 双击：第二下紧跟着（光标没动），系统才认成双击
            io.click("left")
            time.sleep(OPEN_WAIT)
            shot, count = io.capture(geo), 2
        return geo, shot, count

    if st.recording or st.app.executor.busy:
        raise HTTPException(409, "正在执行或录制，稍后再试")
    try:
        geo, shot, step.count = st.app.executor.submit(job, resume_after_idle_sec=st.run_idle_sec).result(timeout=120)
    except CalibrationError as e:
        raise HTTPException(400, str(e)) from e
    show = key
    fresh = [w for w in io.list_windows() if (w.app, w.title) not in seen and w.app.lower() == window.app.lower()]
    if fresh:  # 点开的是一个新窗口：记成流程的另一个窗口，接下来在它上面框
        w = fresh[0]
        show = next(f"w{n}" for n in range(2, 99) if f"w{n}" not in flow.windows)
        flow.windows[show] = Window(app=w.app, title=stable_title(w.title) or None, width=w.width, height=w.height)
        try:
            geo = io.locate_window(flow.windows[show])
            shot = io.capture(geo)
            flow.windows[show].scale = geo.scale
        except CalibrationError:
            del flow.windows[show]
            show = key
    st.set_latest(body.flow_id, show, shot, geo.scale)
    shots = path.parent / f"{path.stem}.shots"
    shots.mkdir(exist_ok=True)
    write_image(shots / f"{sid}.png", before_img)  # 点之前的样子：「什么时候读」挑有红点的画面用
    step.shot = f"{path.stem}.shots/{sid}.png"
    flow.steps = [*flow.steps, step, Wait(id=f"d{len(flow.steps) + 90}", seconds=OPEN_WAIT)]
    flow.renumber()
    flow.dump(path)
    label = target.text if target is not None else "这里"
    return {**st.describe(body.flow_id), "win": show or MAIN, "label": label}


class FlowRef(BaseModel):
    flow_id: str


@router.post("/open-step/undo")
def undo_open_step(body: FlowRef, request: Request):
    """点错了（标签上的 ✕）：去掉最后点开的那一下，画面回到点之前的样子。"""
    st = studio(request)
    path = st.flow_path(body.flow_id)
    flow = Flow.load(path)
    steps = list(flow.steps)
    while steps and isinstance(steps[-1], (Wait, Read)):
        steps.pop()
    if not steps:
        return {**st.describe(body.flow_id), "win": MAIN}
    last = steps.pop()
    flow.steps = steps
    used = {s.win for s in steps if s.win}
    flow.windows = {k: w for k, w in flow.windows.items() if k in used}
    flow.renumber()
    flow.dump(path)
    if last.shot and (flow.base_dir / last.shot).exists():
        st.set_latest(body.flow_id, last.win, read_image(flow.base_dir / last.shot), flow.window_for(last.win).scale)
    return {**st.describe(body.flow_id), "win": last.win or MAIN}


class ReadStep(BaseModel):
    flow_id: str
    x: float
    y: float
    w: float
    h: float
    new_at: str = "bottom"
    win: str | None = None


@router.post("/read-step")
def read_step(body: ReadStep, request: Request):
    """「加一个监控」框好要读的那块：放到流程最后一个「读取」（前面垫 1 秒等画面出来）。
    回到上一步重新框：换掉上次放的，不越放越多。返回流程文件名（建监控用）。"""
    st = studio(request)
    path = st.flow_path(body.flow_id)
    flow = Flow.load(path)
    steps = list(flow.steps)
    while steps and isinstance(steps[-1], Read):
        steps.pop()
        if steps and isinstance(steps[-1], Wait):
            steps.pop()
    if steps:
        steps.append(Wait(id="d99", seconds=1))
    win = body.win if body.win and body.win != MAIN else None
    steps.append(Read(id="s99", x=body.x, y=body.y, w=body.w, h=body.h, new_at=body.new_at, win=win))
    for s in steps:  # 录的是「怎么点开」：录制时猜的「发送」（搜索框里输完回车）在这里不算，监控不能用会发送的流程
        if getattr(s, "sends", False):
            s.sends = False
    flow.steps = steps
    flow.renumber()
    flow.dump(path)
    return {"stem": path.stem, "id": st.flow_id(path), "read_only": flow.read_only}


class NewMonitor(BaseModel):
    app: str
    name: str
    flow: str | None = None  # 流程库里已有的流程
    flow_id: str | None = None  # 「加一个监控」刚录好的草稿流程：建监控时才进流程库
    inputs: dict[str, str] = {}
    signal: Region | None = None
    signal_win: str | None = None  # 提示在流程的哪个窗口（main / w2…）
    signal_window: Window | None = None  # 或者在流程以外的别的窗口
    every_minutes: int = 120
    every_seconds: int | None = None


@router.post("")
def create(body: NewMonitor, request: Request):
    """建一个监控。第一次读只把现在的内容记下来，不算新的。"""
    st = studio(request)
    app_dir = (st.root / body.app).resolve()
    if not app_dir.is_relative_to(st.root.resolve()) or not app_dir.is_dir():
        raise HTTPException(404, "这个应用已经不在了：回到应用页看看")
    draft = _draft_path(st, body.app, body.flow_id) if body.flow_id else None
    chosen = _read_flow(st, draft) if draft else next((f for f in _read_flows(st, body.app) if f["stem"] == body.flow), None)
    if chosen is None:
        raise HTTPException(400, "这个流程不能拿来监控：它要有「读取」步骤、不能会发送")
    if body.every_seconds and not chosen["read_only"]:
        raise HTTPException(400, "「一直监控」只能给一直开着的窗口用：这个流程每次要先点开，会动鼠标")
    source = Flow.load(draft if draft else app_dir / "flows" / f"{chosen['stem']}.yaml")
    signal_window = body.signal_window
    if body.signal and signal_window is None and body.signal_win not in (None, MAIN):
        signal_window = source.window_for(body.signal_win)  # 提示在流程里的另一个窗口：记下是哪个
    flow = Path(st.commit(body.flow_id)).stem if draft else chosen["stem"]  # 都没问题了，草稿才进流程库
    name = body.name.strip() or "新监控"
    mid = new_id(app_dir, name)
    save_monitor(app_dir, mid, MonitorConfig(name=name, flow=flow, inputs=body.inputs, signal=body.signal,
                                             signal_window=signal_window if body.signal else None,
                                             every_minutes=body.every_minutes, every_seconds=body.every_seconds))
    key = f"{body.app}/{mid}"
    if st.app.monitor and not st.app.monitor.paused:
        _read_soon(st, key)  # 你刚点了「完成」：第一次马上读（等你停手几秒），不用等后台慢慢来
    return {"key": key}


@router.get("/{platform}/{mid}")
def detail(platform: str, mid: str, request: Request):
    st = studio(request)
    cfg = load_monitor(_cfg_path(st, platform, mid))
    store = st.app.monitor.store if st.app.monitor else None
    runs = []
    for r in store.runs(f"{platform}/{mid}", 50) if store else []:
        shot = next((e["screenshot"] for e in st.app.audit.run(r.run_id) if e["action"] == "read" and e["screenshot"]),
                    None) if r.run_id else None
        runs.append({"at": r.at, "ok": r.ok, "reason": r.reason, "first": r.first, "gap": r.gap, "matched": r.matched,
                     "new": [p.__dict__ for p in r.new], "run_id": r.run_id,
                     "screenshot": st.file_url(Path(shot)) if shot else None})
    return {"summary": summary(st, platform, mid, cfg, _flow_names(st, platform), date.today()),
            "config": cfg.model_dump(mode="json"), "runs": runs, "flows": _read_flows(st, platform),
            "app_title": st.app_title(platform)}


class Patch(BaseModel):
    name: str | None = None
    flow: str | None = None
    inputs: dict[str, str] | None = None
    signal: Region | None = None
    no_signal: bool = False  # 去掉信号，改成定时
    every_minutes: int | None = None
    every_seconds: int | None = None  # 「一直读」；null = 不一直读了


@router.patch("/{platform}/{mid}")
def update(platform: str, mid: str, body: Patch, request: Request):
    """改设置。换了流程或者变量的值：读的东西不一样了，读到哪了清掉，下次只记下现在的。"""
    st = studio(request)
    path = _cfg_path(st, platform, mid)
    cfg = load_monitor(path)
    changes = body.model_dump(exclude_unset=True, exclude={"no_signal"})
    if body.no_signal:
        changes["signal"] = None
    new = MonitorConfig.model_validate({**cfg.model_dump(), **changes})
    if new.every_seconds and not any(f["stem"] == new.flow and f["read_only"] for f in _read_flows(st, platform)):
        raise HTTPException(400, "「一直监控」只能给一直开着的窗口用：这个流程每次要先点开，会动鼠标")
    save_monitor(st.root / platform, mid, new)
    if (new.flow, new.inputs) != (cfg.flow, cfg.inputs) and st.app.monitor:
        st.app.monitor.store.forget(f"{platform}/{mid}")
    return detail(platform, mid, request)


@router.post("/{platform}/{mid}/pause")
def pause(platform: str, mid: str, body: Paused, request: Request):
    """暂停 / 继续这一个。继续时读到哪了清掉：暂停期间的内容当旧的，不然停了一天会冒出几百条「新消息」。"""
    st = studio(request)
    path = _cfg_path(st, platform, mid)
    cfg = load_monitor(path)
    cfg.paused = body.paused
    save_monitor(st.root / platform, mid, cfg)
    if not body.paused and st.app.monitor:
        st.app.monitor.store.forget(f"{platform}/{mid}")
    return detail(platform, mid, request)


@router.post("/{platform}/{mid}/read")
def read_now(platform: str, mid: str, request: Request):
    """现在读一次：后台去读，读完通过 monitor_run 事件推给页面。你自己点的：和「执行」一样只等你停手几秒。"""
    st = studio(request)
    _cfg_path(st, platform, mid)
    if not _read_soon(st, f"{platform}/{mid}"):
        raise HTTPException(404, "这个监控已经不在了：回到应用页看看")
    return {"queued": True}


def _read_soon(st, key: str) -> bool:
    """你自己让它读的（「现在读一次」、刚建好）：在后台读，等你停手几秒就开始（和「执行」一样）。"""
    loop = _loop(st)
    spec = next((m for m in loop.watch.monitors() if m.key == key), None)
    if spec is None:
        return False
    threading.Thread(target=loop.read_now, args=(spec, st.run_idle_sec), name="monitor-read-now", daemon=True).start()
    return True


@router.post("/{platform}/{mid}/cancel")
def cancel_read(platform: str, mid: str, request: Request):
    """取消这次：还在等你停手的那次不读了（后台自动的，10 分钟内不再自动读）。"""
    st = studio(request)
    _cfg_path(st, platform, mid)
    done = _loop(st).cancel(f"{platform}/{mid}")
    return {"cancelled": done is not None, "snoozed": done == "snoozed"}


@router.delete("/{platform}/{mid}")
def remove(platform: str, mid: str, request: Request):
    """删掉这个监控：设置、读取记录、信号的样子一起删。流程不动。"""
    st = studio(request)
    _cfg_path(st, platform, mid).unlink()
    key = f"{platform}/{mid}"
    if st.app.monitor:
        st.app.monitor.store.remove(key)
    (st.user_data / "monitor_signals" / f"{key}.png").unlink(missing_ok=True)
    return {"removed": key}
