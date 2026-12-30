"""打开应用里的某个页面、设置里的某一栏、某个应用、某个工作流的编辑器。"""
from __future__ import annotations

from urllib.parse import quote, urlencode

from cyber_worker.studio.commands import Done, command, page_command
from cyber_worker.studio.commands.services import FEATURE

PAGES = {"persona": "人格", "apps": "应用", "review": "审核", "schedule": "定时", "videos": "视频", "audit": "审计",
         "settings": "设置"}
SECTIONS = {"general": "通用", "hotkeys": "快捷键", "run": "录制与执行", "media": "录像与直播", "voice": "语音播报",
            "parse": "解析服务", "model": "模型服务", "models": "功能组件", "push": "推送",
            "agents": "智能体", "mcp": "MCP",
            "about": "关于"}  # settings.js SECTIONS


@command("page.open", "打开应用里的某个页面（设置是弹出的设置窗口；要填密码、密钥的，打开那一栏让用户自己填）", scope="page",
         instant=True, params={"properties": {
             "page": {"type": "string", "enum": list(PAGES), "enumNames": list(PAGES.values())},
             "section": {"type": "string", "enum": list(SECTIONS), "enumNames": list(SECTIONS.values()),
                         "description": "page 是 settings 时打开哪一栏"},
             "feature": FEATURE,
             "app": {"type": "string", "description": "page 是 apps 时打开哪个应用（应用名）"}}, "required": ["page"]})
def open_page(ctx, a: dict) -> Done:
    from cyber_worker.studio.commands.workflow import app_named
    if a["page"] == "apps" and a.get("app"):
        app = app_named(ctx, a["app"])
        ctx.page("page.go", {"url": f"/apps?app={quote(app['platform'])}"})
        return Done([], f"打开了应用「{app['title']}」")
    said = ctx.page("page.open", {k: a[k] for k in ("page", "section", "feature") if a.get(k)})
    if a["page"] == "settings" and a.get("section"):
        return Done([], f"打开了设置里的「{SECTIONS[a['section']]}」")
    return Done([], said or f"打开了{PAGES[a['page']]}")


page_command("page.go", "页面跳到工作室里的一个地址", agent=False, params={"properties": {
    "url": {"type": "string", "description": "站内地址，/ 开头"}}, "required": ["url"]})


@command("workflow.open", "在工作流编辑器里打开一个工作流，看或改它的步骤", params={"properties": {
    "name": {"type": "string", "description": "工作流名（先查 apps）"},
    "app": {"type": "string", "description": "几个应用里都有同名的写应用名"},
    "workflow": {"type": "string", "description": "同一个应用里也同名时写 workflow="}}})
def open_workflow(ctx, a: dict) -> Done:
    from cyber_worker.studio.commands.workflow import workflow_named
    fid, f, _ = workflow_named(ctx, a)
    ctx.page("page.go", {"url": f"/?workflow={quote(fid, safe='')}"})
    return Done([], f"打开了工作流「{f['name']}」")


@command("workflow.new", "开始新建工作流（打开编辑器，用户点一下要操作的窗口就开始录）；写 app 就加在那个应用里", params={
    "properties": {"app": {"type": "string", "description": "加在哪个应用里（应用名），不写 = 新应用"}}})
def new_workflow(ctx, a: dict) -> Done:
    from cyber_worker.studio.commands.workflow import app_named
    app = app_named(ctx, a["app"]) if a.get("app") else None
    ctx.page("page.go", {"url": "/?" + urlencode({"new": 1, **({"app": app["platform"]} if app else {})})})
    return Done([], "编辑器打开了：点一下要操作的窗口就开始录")


page_command("assistant.teach", "从头教用户怎么用助手、怎么连手机（新手引导）：用户说不会用、想重新看引导时", instant=True,
             done="开始教了，照着屏幕上点就行")
page_command("page.tour", "在这一页放新手引导（一步步指着讲这一页怎么用）", instant=True, done="开始新手引导了")
