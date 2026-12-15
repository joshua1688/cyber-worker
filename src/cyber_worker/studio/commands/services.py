"""设置里的外部服务：功能组件（模型下载）、解析服务、模型服务、直播平台、推送。按钮和助手走同一条命令。"""
from __future__ import annotations

from cyber_worker.studio.commands import Done, command, route

FEATURE = {"type": "string", "enum": ["video", "speech", "whole", "see", "look", "stickers", "mobile"],
           "enumNames": ["视频分析", "语音识别", "认整体", "以图搜图", "文字搜图", "发表情包", "移动设备"]}
# 和 routes/models.FEATURES 一一对应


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
    "provider": {"type": "string", "description": "claude_sub / chatgpt_sub（订阅）/ ollama / llamacpp / vllm / "
                                                   "deepseek / qwen / kimi / openai / claude / gemini / custom"},
    "base_url": {"type": "string", "description": "API 地址"},
    "model": {"type": "string", "description": "用哪个模型"}}})
def llm_set(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import llm
    body = {k: a[k] for k in ("provider", "base_url", "model") if a.get(k)}
    if not body:
        raise ValueError("provider、base_url、model 至少写一个")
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
    "platform": {"type": "string", "description": "平台编号（设置里列着的）"},
    "url": {"type": "string", "description": "推流地址"},
    "quality": {"type": "string", "description": "清晰度编号"}}})
def stream_set(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import stream
    body = {k: a[k] for k in ("platform", "url", "quality") if a.get(k) is not None}
    if not body:
        raise ValueError("platform、url、quality 至少写一个")
    return Done([], "直播设置改好了", data=route(stream.update, stream.StreamPatch(**body), ctx.request))


BOT = {"type": "string", "description": "推送的编号（设置 › 推送里列着的）"}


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
    return Done([], "发了，去看看收到没有", data=route(notify.test, a["bot"], ctx.request) or {})


@command("push.set", "改一个推送：推哪些事、能不能从那边给助手发话", params={"properties": {
    "bot": BOT, "events": {"type": "array", "items": {"type": "string"}, "description": "推哪些事（整份写）"},
    "inbound": {"type": "boolean", "description": "能不能从那边给助手发话"}}, "required": ["bot"]})
def push_set(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import notify
    body = notify.PatchBot(events=a.get("events"), inbound=a.get("inbound"))
    return Done([], "改好了", data=route(notify.update, a["bot"], body, ctx.request))


@command("push.delete", "删掉一个推送", risk="delete", params={"properties": {"bot": BOT}, "required": ["bot"]})
def push_delete(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import notify
    sec, secrets = route(notify.kept, ctx.st, a["bot"])
    got = route(notify.delete, a["bot"], ctx.request) or {}
    return Done([{"label": "删掉推送", "before": str(sec.get("name", "")), "after": ""}], "删掉了",
                lambda: notify.put_back(ctx.st, a["bot"], sec, secrets), data=got)


@command("update.check", "检查有没有新版本（设置 › 关于；看 GitHub 上最新的发布）")
def update_check(ctx, a: dict) -> Done:
    from cyber_worker.studio import updates
    from cyber_worker.studio.routes import settings
    try:
        found = updates.latest(settings.version_now())
    except updates.UpdateUnavailable as e:
        return Done([], str(e))
    ctx.st.update = found.as_dict() if found else None
    data = settings.publish(ctx.st)
    return Done([], f"有新版本 {found.version}" if found else "已是最新版本", data=data)


@command("update.install", "下载新版本的安装包并打开（设置 › 关于）", risk="change")
def update_install(ctx, a: dict) -> Done:
    from cyber_worker.flow.media.captures import downloads_dir
    from cyber_worker.studio import updates
    release = getattr(ctx.st, "update", None)
    if not release:
        return Done([], "已是最新版本")
    hub = ctx.st.hub
    updates.install(release, downloads_dir(), lambda say: hub.publish({"type": "update_note", "text": say}))
    return Done([], "开始下载新版本，下好会自己打开")
