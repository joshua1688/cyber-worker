"""设置 › 智能体：安装、登录、卸载、选模型、问不问、默认派给谁；聊天里把它改的文件退回去。"""
from __future__ import annotations

from cyber_worker.engine import agent_policy
from cyber_worker.engine.ports.agents import AgentUnavailable
from cyber_worker.studio.commands import Done, command
from cyber_worker.studio.commands.services import pick

AGENT = {"type": "string", "description": "智能体的名字（先查 services）"}
ONE: dict = {"properties": {"agent": AGENT}, "required": ["agent"]}


def _hub(ctx):
    hub = ctx.st.app.agents
    if hub is None:
        raise ValueError("这里没有接智能体")
    return hub


def _data(ctx) -> dict:
    from cyber_worker.studio.routes import agents
    return agents.payload(ctx.st.app)


def _find(hub, given: str) -> dict:
    rows = hub.status()
    key = pick([{"id": r["key"], "name": r["title"]} for r in rows], given, "智能体")
    return next(r for r in rows if r["key"] == key)


@command("agent.install", "安装一个智能体（安装后就能派活给它）", params=ONE)
def agent_install(ctx, a: dict) -> Done:
    hub = _hub(ctx)
    row = _find(hub, a["agent"])
    hub.install(row["key"])
    return Done([], f"开始装 {row['title']} 了", data=_data(ctx))


@command("agent.login", "登录一个智能体：打开它的登录页，用户自己登录", params=ONE)
def agent_login(ctx, a: dict) -> Done:
    hub = _hub(ctx)
    row = _find(hub, a["agent"])
    hub.login(row["key"])
    return Done([], f"在打开的窗口里登录 {row['title']}，完成后自动更新", data=_data(ctx))


@command("agent.remove", "卸载一个智能体（它自己的登录和聊天记录不动，随时能再装）", params=ONE)
def agent_remove(ctx, a: dict) -> Done:
    hub = _hub(ctx)
    row = _find(hub, a["agent"])
    hub.remove(row["key"])
    return Done([{"label": row["title"], "before": "已安装", "after": "已卸载"}], f"{row['title']} 已卸载",
                lambda: hub.install(row["key"]), data=_data(ctx))


@command("agent.set", "改一个智能体的设置：用哪个模型、改文件和运行命令前问不问、是不是默认派给它", params={"properties": {
    "agent": AGENT,
    "model": {"type": "string", "description": "模型的名字（先查 services）；空 = 默认"},
    "ask": {"type": "string", "enum": list(agent_policy.POLICIES), "enumNames": list(agent_policy.POLICIES.values()),
            "description": "改文件、运行命令前问不问用户（删东西、动文件夹以外的一直会问）"},
    "default": {"type": "boolean", "description": "没说派给谁时就派给它"}}, "required": ["agent"]})
def agent_set(ctx, a: dict) -> Done:
    hub = _hub(ctx)
    row = _find(hub, a["agent"])
    key, values, said = row["key"], {}, []
    names = {"": "默认", **{m["id"]: m["name"] for m in row["models"]}}
    if a.get("model") is not None:
        values["model"] = pick(row["models"], a["model"], "模型") if a["model"] else ""
        said.append({"label": f"{row['title']} 的模型", "before": names.get(row["model"], row["model"]),
                     "after": names[values["model"]]})
    if a.get("ask"):
        values["ask"] = a["ask"]
        said.append({"label": f"{row['title']} 改文件、运行命令前", "before": agent_policy.POLICIES[row["ask"]],
                     "after": agent_policy.POLICIES[a["ask"]]})
    if a.get("default"):
        values["default"] = key
        old = next((r["title"] for r in hub.status() if r["default"]), "")
        said.append({"label": "默认智能体", "before": old, "after": row["title"]})
    if not values:
        raise ValueError("没说要改什么")
    before = hub.set(key, **values)
    return Done(said, "改好了", lambda: hub.set(key, **before), data=_data(ctx))


@command("agent.revert", "把智能体这次改的文件退回改之前（卡片上的「退回改动」）", agent=False, params={"properties": {
    "change": {"type": "string", "description": "哪一次改动"},
    "file": {"type": "string", "description": "只退这一个文件；空 = 全部"},
    "redo": {"type": "boolean", "description": "重新改回去"}},
    "required": ["change"]})
def agent_revert(ctx, a: dict) -> Done:
    hub, back = _hub(ctx), not a.get("redo")
    store, change, only = hub.store, a["change"], [a["file"]] if a.get("file") else None
    before = set(store.undone_files(change) or [])
    count, left = store.move(change, back, only)
    moved = before ^ set(store.undone_files(change) or [])
    kept = f"；{'、'.join(left[:3])}{' 等' if len(left) > 3 else ''} 后来又变过，没动" if left else ""
    if not count:
        raise ValueError(f"没有退回{kept}" if back else f"没有改回去{kept}")
    return Done([], f"{'退回' if back else '改回去'}了 {count} 个文件{kept}", lambda: store.move(change, not back, moved),
                data={"undone": store.undone(change), "files": store.undone_files(change)})


@command("agent.open_terminal", "在电脑上打开真的终端，用原版程序接着和智能体的那次对话，用户自己跟它说"
         "（它干完活以后才行）", params={
    "properties": {"agent": {"type": "string", "description": "哪个智能体，不写 = 默认那个"},
                   "session": {"type": "string", "description": "哪次对话（卡片上的按钮带的），不写 = 最近一次"}}})
def open_terminal(ctx, a: dict) -> Done:
    hub = _hub(ctx)
    row = _find(hub, a["agent"] if a.get("agent") else hub.default())
    try:
        folder = hub.open_outside(row["key"], str(a.get("session") or ""))
    except AgentUnavailable as e:
        raise ValueError(str(e)) from e
    return Done([], f"终端打开了，接着「{folder}」里和 {row['title']} 的那次对话，直接在里面打字就行")
