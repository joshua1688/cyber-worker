"""监控（工作流的自动运行）：开、关。"""
from __future__ import annotations

from pathlib import Path

from cyber_worker.studio.commands import Done, command, route, state


def monitors(ctx) -> list[tuple[str, bool, Path]]:
    """开过自动运行的监控：（名字, 开着没有, 工作流文件）。"""
    from cyber_worker.automation.schema import Workflow
    out = []
    for d in sorted(p for p in ctx.st.root.glob("*") if p.is_dir()):
        for path in sorted((d / "workflows").glob("*.yaml")):
            if path.name.endswith(".pages.yaml"):
                continue
            try:
                workflow = Workflow.load(path)
            except Exception:  # noqa: BLE001, S112 —— 一个读不出来，别的照样列
                continue
            if workflow.auto is not None:
                out.append((workflow.name, bool(workflow.auto.on), path))
    return out


@state("monitors", "监控")
def show(ctx) -> str:
    return "\n".join(f"- {name}：{'开着' if on else '关着'}" for name, on, _ in monitors(ctx)) or "还没有开过自动运行的监控"


def named(ctx, a: dict) -> tuple[str, bool, Path]:
    """按名字找监控；页面上给的是工作流编号（workflow），直接用。"""
    found = monitors(ctx)
    if a.get("workflow"):
        hits = [m for m in found if ctx.st.workflow_id(m[2]) == a["workflow"]]
    else:
        name = str(a.get("name") or "").strip()
        hits = [m for m in found if m[0] == name] or [m for m in found if name and name in m[0]]
    if len(hits) != 1:
        raise ValueError(f"没找到叫「{a.get('name') or a.get('workflow')}」的监控（先查 monitors）" if not hits
                         else "有好几个对得上，先 ask_user 问是哪一个")
    return hits[0]


def switch(ctx, a: dict, on: bool) -> Done:
    from cyber_worker.automation.schema import Workflow
    workflow_name, was, path = named(ctx, a)
    if was == on:
        return Done([], f"「{workflow_name}」已经{'开着' if on else '关着'}了")

    def flip(value: bool) -> None:
        workflow = Workflow.load(path)
        if workflow.auto is None:  # 这期间在编辑器里关掉了自动运行
            return
        workflow.auto.on = value
        if value:
            ctx.st.forget_auto(path, workflow)  # 重新打开：关着那阵的内容不算新的
        workflow.dump(path)
        ctx.st.hub.publish({"type": "monitor_state", "key": "", "state": None})
        ctx.st.hub.publish({"type": "workflow_changed", "workflow_id": ctx.st.workflow_id(path)})  # 编辑器开着它就重新读
    flip(on)
    return Done([{"label": f"监控「{workflow_name}」", "before": "开" if was else "关", "after": "开" if on else "关"}],
                f"{'打开' if on else '关掉'}了监控「{workflow_name}」的自动运行", lambda: flip(was))


NAME = {"properties": {"name": {"type": "string", "description": "监控的名字（先查 monitors）"},
                       "workflow": {"type": "string", "description": "工作流编号（页面上用的），和 name 写一个"}}}


@command("monitor.on", "打开一个监控的自动运行", params=NAME)
def turn_on(ctx, a: dict) -> Done:
    return switch(ctx, a, True)


@command("monitor.off", "关掉一个监控的自动运行", params=NAME)
def turn_off(ctx, a: dict) -> Done:
    return switch(ctx, a, False)


WHEN = {"signal": "画面变化", "every": "定时", "live": "实时"}


@command("monitor.set", "改一个监控什么时候去看：画面变化 / 定时 / 实时，隔多久", params={"properties": {
    **NAME["properties"], "when": {"type": "string", "enum": list(WHEN), "enumNames": list(WHEN.values())},
    "minutes": {"type": "integer", "description": "定时隔几分钟；画面变化时是保底多久也看一次（5–1440）"},
    "seconds": {"type": "integer", "description": "实时隔几秒（10–600）"}}})
def set_when(ctx, a: dict) -> Done:
    from cyber_worker.automation.schema import AutoRun, Workflow
    workflow_name, _, path = named(ctx, a)
    workflow = Workflow.load(path)
    if workflow.auto is None:  # 刚在编辑器里关掉了自动运行
        raise ValueError("这个监控没有开自动运行")
    old = workflow.auto.model_dump()
    new = {**old, **({"when": a["when"]} if a.get("when") else {}),
           **({"every_minutes": a["minutes"]} if a.get("minutes") is not None else {}),
           **({"every_seconds": a["seconds"]} if a.get("seconds") is not None else {})}
    if new == old:
        raise ValueError("when、minutes、seconds 至少改一样")
    if new["when"] == "live" and not workflow.read_only:
        raise ValueError("这个监控要先点开别的东西，会动鼠标，不能实时看：用定时或画面变化")
    if not 5 <= new["every_minutes"] <= 1440 or not 10 <= new["every_seconds"] <= 600:
        raise ValueError("minutes 写 5–1440，seconds 写 10–600")

    def put(auto: dict) -> None:
        now = Workflow.load(path)
        now.auto = AutoRun.model_validate({**auto, "on": now.auto.on if now.auto else auto["on"]})
        now.dump(path)
        ctx.st.hub.publish({"type": "monitor_state", "key": "", "state": None})
        ctx.st.hub.publish({"type": "workflow_changed", "workflow_id": ctx.st.workflow_id(path)})
    put(new)

    def words(x: dict) -> str:
        every = f"每 {x['every_seconds']} 秒" if x["when"] == "live" else f"每 {x['every_minutes']} 分钟"
        return f"{WHEN[x['when']]}，{'保底' if x['when'] == 'signal' else ''}{every}"
    return Done([{"label": f"监控「{workflow_name}」", "before": words(old), "after": words(new)}],
                f"监控「{workflow_name}」改成{words(new)}了", lambda: put(old))


@command("monitor.read", "让一个监控现在读一次（等用户停手几秒就开始，读完新内容照常出现）", params=NAME)
def read_now(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import monitors as routes
    workflow_name, _, path = named(ctx, a)
    got = route(routes.read_now, ctx.st.workflow_id(path), routes.Target(), ctx.request)
    n = got.get("queued") or 0
    return Done([], f"马上去读这 {n} 个，等你停手几秒就开始" if n > 1 else f"马上去读「{workflow_name}」，等你停手几秒就开始",
                data=got)


@command("monitor.cancel", "取消监控这次的读（还在等用户停手的不读了）", params=NAME)
def cancel_read(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import monitors as routes
    _, _, path = named(ctx, a)
    return Done([], "取消了", data=route(routes.cancel_read, ctx.st.workflow_id(path), ctx.request))


@command("monitor.pause_all", "全部自动运行暂停或继续（顶上的小眼睛、应用页的「全部暂停」）", params={"properties": {
    "paused": {"type": "boolean", "description": "true = 全部暂停，false = 继续"}}, "required": ["paused"]})
def pause_all(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import monitors as routes
    got = route(routes.set_paused, routes.Paused(paused=bool(a["paused"])), ctx.request)
    return Done([], "自动运行已全部暂停" if got.get("paused") else "继续盯着", data=got)
