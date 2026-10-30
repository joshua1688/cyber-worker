"""监控：应用页「监控」标签的卡片、监控详情（每次读取、那次的画面、设置）、暂停 / 继续、现在读一次、全部暂停。
设置文件归 adapters/monitors，盯着、对齐归 engine/monitor；这里只展示和提交。"""

from __future__ import annotations

import threading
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
from cyber_worker.flow.schema import MAIN, Click, Flow, Hover, Read, Wait
from cyber_worker.studio.routes.edit import studio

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


def _read_flows(st, platform: str) -> list[dict]:
    """可以用来监控的流程：有「读取」步骤、不会发送。"""
    out = []
    for p in sorted((st.root / platform / "flows").glob("*.yaml")):
        if p.name.endswith(".pages.yaml"):
            continue
        try:
            f = Flow.load(p)
        except Exception:  # noqa: BLE001, S112
            continue
        if any(isinstance(s, Read) for s in f.steps) and not any(getattr(s, "sends", False) for s in f.steps):
            out.append({"stem": p.stem, "name": f.name, "variables": f.variables, "notes": f.variable_notes,
                        "id": st.flow_id(p), "read_only": f.read_only})  # 只读的才能「一直读」
    return out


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
def new_info(request: Request, app: str, flow: str | None = None):
    """「加一个监控」要的：能拿来读的流程、录新流程用的主窗口；选好了流程的话，再猜一块信号区域：录的时候点的第一行（未读数多半就在那一行），
    连同那一刻的画面，界面上可以拖着换一块。"""
    st = studio(request)
    if not (st.root / app).is_dir():
        raise HTTPException(404, "这个应用已经不在了：回到应用页看看")
    flows = _read_flows(st, app)
    out = {"app_title": st.app_title(app), "flows": flows, "flow": None, "signal": None,
           "window": _main_window(st, app)}
    chosen = next((f for f in flows if f["stem"] == flow), None)
    if chosen is None:
        return out
    out["flow"] = chosen
    f = Flow.load(st.root / app / "flows" / f"{flow}.yaml")
    step = next((s for s in f.steps if isinstance(s, (Click, Hover)) and not s.win and s.shot
                 and (f.base_dir / s.shot).exists()), None)
    shot = f.base_dir / step.shot if step else f.reference_path
    if shot is None or not shot.exists():
        return out
    w = f.window
    region = None
    if step is not None:
        x, y = max(0.0, step.x - 80), max(0.0, step.y - SIGNAL_H / 2)
        region = {"x": round(x), "y": round(y), "w": round(min(SIGNAL_W, w.width - x)), "h": SIGNAL_H}
    out["signal"] = {"url": st.file_url(shot), "width": w.width, "height": w.height, "region": region}
    return out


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
    return {"stem": path.stem, "read_only": flow.read_only}


class NewMonitor(BaseModel):
    app: str
    name: str
    flow: str
    inputs: dict[str, str] = {}
    signal: Region | None = None
    every_minutes: int = 120
    every_seconds: int | None = None


@router.post("")
def create(body: NewMonitor, request: Request):
    """建一个监控。第一次读只把现在的内容记下来，不算新的。"""
    st = studio(request)
    app_dir = (st.root / body.app).resolve()
    if not app_dir.is_relative_to(st.root.resolve()) or not app_dir.is_dir():
        raise HTTPException(404, "这个应用已经不在了：回到应用页看看")
    if not any(f["stem"] == body.flow for f in _read_flows(st, body.app)):
        raise HTTPException(400, "这个流程不能拿来监控：它要有「读取」步骤、不能会发送")
    if body.every_seconds and not Flow.load(app_dir / "flows" / f"{body.flow}.yaml").read_only:
        raise HTTPException(400, "「一直读」只能给一直开着的窗口用：这个流程每次要先点开，会动鼠标")
    name = body.name.strip() or "新监控"
    mid = new_id(app_dir, name)
    save_monitor(app_dir, mid, MonitorConfig(name=name, flow=body.flow, inputs=body.inputs, signal=body.signal,
                                             every_minutes=body.every_minutes, every_seconds=body.every_seconds))
    return {"key": f"{body.app}/{mid}"}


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
        raise HTTPException(400, "「一直读」只能给一直开着的窗口用：这个流程每次要先点开，会动鼠标")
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
    """现在读一次：后台去读（进执行器排队），读完通过 monitor_run 事件推给页面。"""
    st = studio(request)
    loop = _loop(st)
    _cfg_path(st, platform, mid)
    spec = next((m for m in loop.watch.monitors() if m.key == f"{platform}/{mid}"), None)
    if spec is None:
        raise HTTPException(404, "这个监控已经不在了：回到应用页看看")
    threading.Thread(target=loop.read_now, args=(spec,), name="monitor-read-now", daemon=True).start()
    return {"queued": True}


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
