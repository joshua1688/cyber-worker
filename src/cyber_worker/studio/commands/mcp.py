"""设置 › MCP：接上、删掉、整个开关、单个工具开关、重连。助手只能开关和重连；加要在设置页里填密钥。"""
from __future__ import annotations

from cyber_worker.studio.commands import Done, command
from cyber_worker.studio.commands.services import pick

SERVER = {"type": "string", "description": "MCP 服务器的名字（先查 services）"}


def _hub(ctx):
    hub = ctx.st.app.mcp
    if hub is None:
        raise ValueError("这里没有接 MCP")
    return hub


def _data(ctx) -> dict:
    from cyber_worker.studio.routes import mcp
    return mcp.payload(ctx.st.app)


def _title(hub, key: str) -> str:
    return str((hub.servers.get(key) or {}).get("title") or key)


def _key(hub, given: str) -> str:
    return pick([{"id": k, "name": _title(hub, k)} for k in hub.servers], given, "MCP")


@command("mcp.add", "接上一个 MCP（从常用的里选一个填密钥，或粘贴配置、命令、网址）", agent=False, params={"properties": {
    "catalog": {"type": "string", "description": "常用清单里的编号"},
    "values": {"type": "object", "description": "这一项要填的几样"},
    "text": {"type": "string", "description": "自定义：粘进来的配置、命令或网址"}}})
def mcp_add(ctx, a: dict) -> Done:
    hub = _hub(ctx)
    keys = [hub.add_from_catalog(a["catalog"], dict(a.get("values") or {}))] if a.get("catalog") \
        else hub.add_pasted(str(a.get("text") or ""))
    return Done([], f"接上了：{'、'.join(_title(hub, k) for k in keys)}", data={**_data(ctx), "added": keys})


@command("mcp.set", "开关一个 MCP，或开关它的某一个工具", params={"properties": {
    "server": SERVER, "on": {"type": "boolean", "description": "开着 / 关掉"},
    "tool": {"type": "string", "description": "只开关这一个工具时写工具名；不写 = 整个服务器"}},
    "required": ["server", "on"]})
def mcp_set(ctx, a: dict) -> Done:
    hub, on = _hub(ctx), bool(a["on"])
    key = _key(hub, a["server"])
    if a.get("tool"):
        hub.set_tool(key, a["tool"], on)
        undo = lambda: hub.set_tool(key, a["tool"], not on)  # noqa: E731
        label = f"{_title(hub, key)} · {a['tool']}"
    else:
        hub.set_enabled(key, on)
        undo = lambda: hub.set_enabled(key, not on)  # noqa: E731
        label = _title(hub, key)
    return Done([{"label": label, "before": "关" if on else "开", "after": "开" if on else "关"}],
                f"{label}{'开了' if on else '关了'}", undo, data=_data(ctx))


@command("mcp.retry", "重新连一个 MCP（连不上、断了的时候）", params={"properties": {"server": SERVER},
                                                                "required": ["server"]})
def mcp_retry(ctx, a: dict) -> Done:
    hub = _hub(ctx)
    key = _key(hub, a["server"])
    hub.retry(key)
    st: dict = next((s for s in hub.status() if s["key"] == key), {})
    say = "连上了" if st.get("state") == "ok" else st.get("error") or "还在连"
    return Done([], say, data=_data(ctx))


@command("mcp.delete", "删掉一个 MCP", risk="delete", params={"properties": {"server": SERVER}, "required": ["server"]})
def mcp_delete(ctx, a: dict) -> Done:
    hub = _hub(ctx)
    key = _key(hub, a["server"])
    title = _title(hub, key)
    spec = hub.remove(key)
    return Done([{"label": "删掉 MCP", "before": title, "after": ""}], "删掉了",
                lambda: hub.put_back(key, spec), data=_data(ctx))
