"""监控（流程的自动运行）：开、关。"""
from __future__ import annotations

from pathlib import Path

from cyber_worker.studio.commands import Done, command, route, state


def monitors(ctx) -> list[tuple[str, bool, Path]]:
    """开过自动运行的监控：（名字, 开着没有, 流程文件）。"""
    from cyber_worker.flow.schema import Flow
    out = []
    for d in sorted(p for p in ctx.st.root.glob("*") if p.is_dir()):
        for path in sorted((d / "flows").glob("*.yaml")):
            if path.name.endswith(".pages.yaml"):
                continue
            try:
                flow = Flow.load(path)
            except Exception:  # noqa: BLE001, S112 —— 一个读不出来，别的照样列
                continue
            if flow.auto is not None:
                out.append((flow.name, bool(flow.auto.on), path))
    return out


@state("monitors", "监控")
def show(ctx) -> str:
    return "\n".join(f"- {name}：{'开着' if on else '关着'}" for name, on, _ in monitors(ctx)) or "还没有开过自动运行的监控"


def named(ctx, a: dict) -> tuple[str, bool, Path]:
    """按名字找监控；页面上给的是流程编号（flow），直接用。"""
    found = monitors(ctx)
    if a.get("flow"):
        hits = [m for m in found if ctx.st.flow_id(m[2]) == a["flow"]]
    else:
        name = str(a.get("name") or "").strip()
        hits = [m for m in found if m[0] == name] or [m for m in found if name and name in m[0]]
    if len(hits) != 1:
        raise ValueError(f"没找到叫「{a.get('name') or a.get('flow')}」的监控（先查 monitors）" if not hits
                         else "有好几个对得上，先 ask_user 问是哪一个")
    return hits[0]


def switch(ctx, a: dict, on: bool) -> Done:
    from cyber_worker.flow.schema import Flow
    flow_name, was, path = named(ctx, a)
    if was == on:
        return Done([], f"「{flow_name}」已经{'开着' if on else '关着'}了")

    def flip(value: bool) -> None:
        flow = Flow.load(path)
        if flow.auto is None:  # 这期间在编辑器里关掉了自动运行
            return
        flow.auto.on = value
        if value:
            ctx.st.forget_auto(path, flow)  # 重新打开：关着那阵的内容不算新的
        flow.dump(path)
        ctx.st.hub.publish({"type": "monitor_state", "key": "", "state": None})
    flip(on)
    return Done([{"label": f"监控「{flow_name}」", "before": "开" if was else "关", "after": "开" if on else "关"}],
                f"{'打开' if on else '关掉'}了监控「{flow_name}」的自动运行", lambda: flip(was))


NAME = {"properties": {"name": {"type": "string", "description": "监控的名字（先查 monitors）"},
                       "flow": {"type": "string", "description": "流程编号（页面上用的），和 name 写一个"}}}


@command("monitor.on", "打开一个监控的自动运行", params=NAME)
def turn_on(ctx, a: dict) -> Done:
    return switch(ctx, a, True)


@command("monitor.off", "关掉一个监控的自动运行", params=NAME)
def turn_off(ctx, a: dict) -> Done:
    return switch(ctx, a, False)


@command("monitor.read", "让一个监控现在读一次（等用户停手几秒就开始，读完新内容照常出现）", params=NAME)
def read_now(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import monitors as routes
    flow_name, _, path = named(ctx, a)
    got = route(routes.read_now, ctx.st.flow_id(path), routes.Target(), ctx.request)
    n = got.get("queued") or 0
    return Done([], f"马上去读这 {n} 个，等你停手几秒就开始" if n > 1 else f"马上去读「{flow_name}」，等你停手几秒就开始",
                data=got)


@command("monitor.cancel", "取消监控这次的读（还在等用户停手的不读了）", params=NAME)
def cancel_read(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import monitors as routes
    _, _, path = named(ctx, a)
    return Done([], "取消了", data=route(routes.cancel_read, ctx.st.flow_id(path), ctx.request))


@command("monitor.pause_all", "全部自动运行暂停或继续（顶上「在盯 N 个」）", params={"properties": {
    "paused": {"type": "boolean", "description": "true = 全部暂停，false = 继续"}}, "required": ["paused"]})
def pause_all(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import monitors as routes
    got = route(routes.set_paused, routes.Paused(paused=bool(a["paused"])), ctx.request)
    return Done([], "自动运行已全部暂停" if got.get("paused") else "继续盯着", data=got)
