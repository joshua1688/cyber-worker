"""设置里的外部服务：功能组件（模型下载）、解析服务、模型服务、直播平台、推送。按钮和助手走同一条命令。"""
from __future__ import annotations

from contextlib import suppress

from cyber_worker.engine.agent_policy import POLICIES
from cyber_worker.infra.llm import allowance, token_usage
from cyber_worker.studio.commands import Done, command, route, state

FEATURE = {"type": "string", "enum": ["video", "speech", "voice", "whole", "see", "look", "stickers", "mobile"],
           "enumNames": ["视频分析", "语音识别", "语音播报", "认整体", "以图搜图", "文字搜图", "发表情包", "移动设备"]}
# 和 routes/models.FEATURES 一一对应


def pick(rows: list[dict], given: str, what: str, name: str = "name") -> str:
    """用户说的是名字，接口认的是编号：两样都认，名字写一部分也行，只要对得上的就一个。"""
    given = given.strip()
    if any(r["id"] == given for r in rows):
        return given
    hits = [r for r in rows if r[name].casefold() == given.casefold()] \
        or [r for r in rows if given and given.casefold() in r[name].casefold()]
    if len(hits) != 1:
        all_names = "、".join(r[name] for r in rows) or "一个都没有"
        raise ValueError(f"{'有好几个' if hits else '没有叫'}「{given}」的{what}，现有：{all_names}")
    return hits[0]["id"]


@state("services", "设置里接的外部服务：功能组件、解析服务、模型、直播、推送、智能体、MCP")
def show(ctx) -> str:
    """每一类一段，只写名字（命令认名字）；不含密钥。"""
    from cyber_worker.studio.routes import agents, llm, mcp, notify, parse, stream
    live, push, brain = stream.payload(ctx.st), notify.payload(ctx.st), llm.payload(ctx.st.app)

    def names(rows: list[dict], name: str = "name") -> str:
        return "、".join(r[name] for r in rows)

    def named(rows: list[dict], rid: str, name: str = "name") -> str:
        return next((r[name] for r in rows if r["id"] == rid), rid)
    lines = [f"- 模型服务：{named(brain['providers'], brain['provider'])}，模型 {brain['model'] or '没选'}，"
             f"地址 {brain['base_url'] or '官方'}；能换成：{names(brain['providers'])}",
             f"- 直播：{named(live['platforms'], live['platform'])}，"
             f"清晰度 {named(live['qualities'], live['quality'], 'label')}，"
             f"推流码{'填了' if live['has_key'] else '没填'}；平台有：{names(live['platforms'])}；"
             f"清晰度有：{names(live['qualities'], 'label')}"]
    with suppress(ValueError):  # 还没准备好（刚启动）：这一段不写
        from cyber_worker.studio.routes import models
        lines += [f"- 功能组件「{r['title']}」：{STATE_WORDS.get(r.get('state'), r.get('state'))}，{r['text']}"
                  for r in route(models.list_models, ctx.request)["features"]]
    lines += [f"- 解析服务：{x['url']}" for x in parse.get_services(ctx.request)["services"]] or ["- 解析服务：还没加"]
    lines += [f"- 推送「{b['name']}」（{named(push['platforms'], b['platform'])}）："
              f"{'连着' if b['state'] == 'connected' else b['note'] or '没连上'}，推："
              + "、".join(named(push["kinds"], e, "title") for e in b["events"]) for b in push["bots"]] or ["- 推送：还没接"]
    lines.append(f"- 推送能推的事：{names(push['kinds'], 'title')}")
    lines += [f"- 智能体「{x['title']}」：{agents.STATE_WORDS[x['state']]}{'，默认派给它' if x['default'] else ''}"
              + (f"，{x['error']}" if x["error"] else "")
              + (f"，用的模型 {x['model'] or '它自己的默认'}，改文件和运行命令前{POLICIES[x['ask']]}，能选的模型："
                 + "、".join(m["name"] for m in x["models"]) if x["state"] == "ok" else "")
              for x in agents.payload(ctx.st.app)["agents"]]
    lines += [f"- MCP「{s['title']}」：{'开着' if s['on'] else '关着'}" + (f"，{s['error']}" if s["error"] else "")
              for s in mcp.payload(ctx.st.app)["servers"]] or ["- MCP：还没接"]
    return "\n".join(lines)


@state("model_usage", "模型用量：订阅还剩多少、什么时候恢复；API 和本地模型今天、本月用了多少 Token；云端余额")
def model_usage(ctx) -> str:
    from cyber_worker.studio.routes import llm
    left, brain = llm.usage(), llm.payload(ctx.st.app)
    names = {p["id"]: p["name"] for p in brain["providers"]}
    lines = [f"- {names[i]}：{allowance.spoken(rows) or '没登录，或者这会儿查不到'}" for i, rows in left.items()]
    for i, used in brain["used"].items():
        told = "；".join(f"{when}请求 {u['asks']} 次，输入 {token_usage.short(u['input'])} Token"
                        f"（缓存命中 {token_usage.short(u['cached'])}），输出 {token_usage.short(u['output'])} Token"
                        for when, u in (("今天", used["today"]), ("本月", used["month"])))
        lines.append(f"- {names.get(i, i)}（本软件用掉的）：{told}")
    if money := route(llm.balance, ctx.request)["balance"]:
        lines.append(f"- {names[brain['provider']]}余额：{money}")
    return "\n".join(lines)


STATE_WORDS = {"ok": "装好了", "no": "没下载", "go": "正在下载", "bad": "没下成"}


def _feature(a: dict):
    from cyber_worker.studio.routes import models
    return models, a["feature"]


@command("model.download", "下载一个功能组件（设置 › 功能组件）", params={"properties": {"feature": FEATURE},
                                                                    "required": ["feature"]})
def model_download(ctx, a: dict) -> Done:
    models, fid = _feature(a)
    return Done([], "开始下载了", data=route(models.download, fid, ctx.request) or {})


@command("model.stop", "停下正在下载的功能组件", params={"properties": {"feature": FEATURE}, "required": ["feature"]})
def model_stop(ctx, a: dict) -> Done:
    models, fid = _feature(a)
    return Done([], "停下了", data=route(models.cancel, fid, ctx.request) or {})


@command("model.delete", "删掉下载好的功能组件（随时能再下回来）",
         params={"properties": {"feature": FEATURE}, "required": ["feature"]})
def model_delete(ctx, a: dict) -> Done:
    models, fid = _feature(a)
    return Done([], "删掉了", data=route(models.remove, fid, ctx.request) or {})


@command("parse.save", "改视频解析服务的地址列表（设置 › 解析服务；整份写，空 = 都不要）", params={"properties": {
    "urls": {"type": "array", "items": {"type": "string"}, "description": "全部地址，按顺序"}}, "required": ["urls"]})
def parse_save(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import parse
    got = route(parse.put_services, parse.ServicesPut(urls=list(a["urls"])), ctx.request)
    return Done([], f"解析服务现在有 {len(got['services'])} 个", data=got)


@command("llm.set", "改模型服务：服务商、地址、模型（设置 › 模型服务）", risk="change", params={"properties": {
    "provider": {"type": "string", "description": "服务商的名字（先查 services）"},
    "base_url": {"type": "string", "description": "API 地址"},
    "model": {"type": "string", "description": "用哪个模型"}}})
def llm_set(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import llm
    body = {k: a[k] for k in ("provider", "base_url", "model") if a.get(k)}
    if not body:
        raise ValueError("provider、base_url、model 至少写一个")
    if "provider" in body:
        body["provider"] = pick(llm.payload(ctx.st.app)["providers"], body["provider"], "服务商")
    got = route(llm.update, llm.LLMPatch(**body), ctx.request)
    return Done([], "模型服务改好了", data=got)


@command("llm.login", "登录选中的那家订阅（设置 › 模型服务；会打开浏览器，用户在浏览器里登）")
def llm_login(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import llm
    route(llm.login, ctx.request)
    return Done([], "浏览器里登好就能用了")


@command("llm.logout", "退出选中的那家订阅（这台电脑上它的官方程序也一起退出）", risk="change")
def llm_logout(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import llm
    return Done([], "退出登录了", data=route(llm.logout, ctx.request))


@command("stream.set", "改直播设置：平台、推流地址、清晰度（设置 › 录像与直播 › 直播）", params={"properties": {
    "platform": {"type": "string", "description": "平台的名字（先查 services）"},
    "url": {"type": "string", "description": "推流地址"},
    "quality": {"type": "string", "description": "清晰度的名字"}}})
def stream_set(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import stream
    body = {k: a[k] for k in ("platform", "url", "quality") if a.get(k) is not None}
    if not body:
        raise ValueError("platform、url、quality 至少写一个")
    now = stream.payload(ctx.st)
    if "platform" in body:
        body["platform"] = pick(now["platforms"], body["platform"], "直播平台")
    if "quality" in body:
        body["quality"] = pick(now["qualities"], body["quality"], "清晰度", "label")
    return Done([], "直播设置改好了", data=route(stream.update, stream.StreamPatch(**body), ctx.request))


BOT = {"type": "string", "description": "推送的名字（先查 services）"}


def _bot(ctx, a: dict) -> str:
    from cyber_worker.studio.routes import notify
    return pick(notify.payload(ctx.st)["bots"], a["bot"], "推送")


@command("push.add", "接上一个推送（飞书 / 钉钉 / Telegram…），连上会发一条测试消息", agent=False, params={"properties": {
    "platform": {"type": "string", "description": "平台编号"},
    "values": {"type": "object", "description": "这个平台要填的几项"}}, "required": ["platform", "values"]})
def push_add(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import notify
    got = route(notify.add, notify.AddBot(platform=a["platform"], values=dict(a["values"])), ctx.request)
    return Done([], "连上了", data=got)


@command("push.test", "给一个推送发一条测试消息", params={"properties": {"bot": BOT}, "required": ["bot"]})
def push_test(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import notify
    return Done([], "发了，去看看收到没有", data=route(notify.test, _bot(ctx, a), ctx.request) or {})


@command("push.set", "改一个推送：推哪些事、能不能从那边给助手发话", params={"properties": {
    "bot": BOT, "events": {"type": "array", "items": {"type": "string"}, "description": "推哪些事（整份写）"},
    "inbound": {"type": "boolean", "description": "能不能从那边给助手发话"}}, "required": ["bot"]})
def push_set(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import notify
    events = a.get("events")
    if events is not None:
        kinds = notify.payload(ctx.st)["kinds"]
        events = [pick(kinds, str(e), "能推的事", "title") for e in events]
    body = notify.PatchBot(events=events, inbound=a.get("inbound"))
    return Done([], "改好了", data=route(notify.update, _bot(ctx, a), body, ctx.request))


@command("push.delete", "删掉一个推送", risk="delete", params={"properties": {"bot": BOT}, "required": ["bot"]})
def push_delete(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import notify
    bot = _bot(ctx, a)
    sec, secrets = route(notify.kept, ctx.st, bot)
    got = route(notify.delete, bot, ctx.request) or {}
    return Done([{"label": "删掉推送", "before": str(sec.get("name", "")), "after": ""}], "删掉了",
                lambda: notify.put_back(ctx.st, bot, sec, secrets), data=got)


@command("update.check", "检查有没有新版本（设置 › 关于；看 GitHub 上最新的发布）")
def update_check(ctx, a: dict) -> Done:
    from cyber_worker.studio import updates
    from cyber_worker.studio.routes import settings
    try:
        found = updates.latest(settings.version_now())
    except updates.UpdateUnavailable as e:
        raise ValueError(str(e)) from e
    ctx.st.update = found.as_dict() if found else None
    data = settings.publish(ctx.st)
    return Done([], f"有新版本 {found.version}" if found else "已是最新版本", data=data)


@command("update.install", "下载新版本的安装包并打开（设置 › 关于）", risk="change")
def update_install(ctx, a: dict) -> Done:
    from cyber_worker.automation.media.captures import downloads_dir
    from cyber_worker.studio import updates
    if not ctx.st.update:  # 刚重启、关了自动检查：聊天里那个按钮照样能用
        update_check(ctx, {})
    release = ctx.st.update
    if not release:
        return Done([], "已是最新版本")
    hub = ctx.st.hub
    updates.install(release, downloads_dir(), lambda say: hub.publish({"type": "update_note", "text": say}))
    return Done([], "开始下载新版本，下好会自己打开")
