"""应用和工作流（应用页上的卡片）：工作流改名、改说明、删，整个应用删；运行记录（审计）清一天。"""
from __future__ import annotations

import datetime
import shutil
from datetime import date, timedelta

from cyber_worker.engine import fuzzy
from cyber_worker.studio.commands import Done, command, page_command, route, state


def last_run(r: dict | None) -> str:
    if not r:
        return "没跑过"
    if r.get("bad"):
        return f"出问题（第 {r.get('step_id') or '?'} 步：{str(r.get('detail') or '')[:80]}）"
    if r.get("stopped"):
        return "中途停下了"
    return "空跑成功" if r.get("dry_run") else "成功"


def apps_changed(ctx) -> None:
    ctx.st.hub.publish({"type": "apps"})  # 应用页、审计页跟着刷新


@state("apps", "应用和工作流")
def show_apps(ctx) -> str:
    lines = []
    for a in ctx.st.apps(date.today()):
        workflows = "；".join(f"「{f['name']}」（workflow={f['stem']}）{f['steps']} 步" + ("，会往外发" if f["sends"] else "")
                         + (f"，说明：{f['description']}" if f["description"] else "")
                         + f"，最近一次：{last_run(f['last'])}" for f in a["workflows"])
        lines.append(f"- 应用「{a['title']}」（{a['platform']}）：{workflows or '没有工作流'}")
    return "\n".join(lines) or "还没有应用"


@state("audit", "最近的运行记录")
def show_audit(ctx, days: int = 3, most: int = 30) -> str:
    """最近几天的运行，新的在前：什么时候、哪个应用的哪个工作流、结果（出问题的带上第几步和原因）。"""
    titles, _, owners = ctx.st.audit_apps()
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    runs = [r for r in ctx.st.app.audit.runs() if r["at"][:10] >= since][::-1][:most]
    lines = []
    for r in runs:
        platform = r.get("platform") or owners.get(r["workflow"])
        when = r["at"][5:16].replace("T", " ")
        lines.append(f"- {when} {titles.get(platform, platform or '')}「{r['workflow']}」：{last_run(r)}")
    return "\n".join(lines) or f"最近 {days} 天没有运行记录"


def workflow_named(ctx, a: dict) -> tuple[str, dict, dict]:
    """按名字找工作流（可加应用名）：(工作流 id, 工作流, 所在应用)。对不上或有好几个就说清楚。"""
    name, app = str(a.get("name") or "").strip(), str(a.get("app") or "").strip()
    stem, fid = str(a.get("workflow") or "").strip(), str(a.get("id") or "").strip()
    apps = [x for x in ctx.st.apps(date.today()) if not app or app in (x["title"], x["platform"])]
    found = [(f["id"], f, x) for x in apps for f in x["workflows"] if fid and f["id"] == fid] \
        or [(f["id"], f, x) for x in apps for f in x["workflows"] if stem and f["stem"] == stem] \
        or [(f["id"], f, x) for x in apps for f in x["workflows"] if f["name"] == name] \
        or [(f["id"], f, x) for x in apps for f in x["workflows"] if name and name in f["name"]]
    if len(found) != 1:
        if not found:
            near = fuzzy.hint(name, fuzzy.rank(name, [f["name"] for x in apps for f in x["workflows"]], limit=3))
            raise ValueError(f"没找到叫「{name}」的工作流" + (f"。{near}" if near else "（先查 apps）"))
        # 名字一样分不出来：列出各自的区别，用户的话能分就带上 workflow，分不了就拿这些区别做选项问用户
        raise ValueError("有好几个对得上：" + "；".join(
            f"workflow={f['stem']}：{x['title']} 的「{f['name']}」，{f['steps']} 步"
            + (f"，{f['description']}" if f["description"] else "") + f"，最近一次{last_run(f['last'])}"
            for _, f, x in found[:4]) + "。用户的话分得出是哪个就带上 workflow 再做；分不出就 ask_user，"
            "选项写各自的区别（几步、说明、最近跑得怎么样），不要写 workflow")
    return found[0]


WHICH = {
    "name": {"type": "string", "description": "工作流名（先查 apps）"},
    "app": {"type": "string", "description": "几个应用里都有同名的写应用名"},
    "workflow": {"type": "string", "description": "同一个应用里也同名时写 workflow="},
    "id": {"type": "string", "description": "工作流编号（编辑器里用的，助手不用写）"},
}


@command("workflow.rename", "给工作流改名", params={"properties": {
    **WHICH, "title": {"type": "string", "description": "新名字"}}, "required": ["title"]})
def rename(ctx, a: dict) -> Done:
    fid, f, app = workflow_named(ctx, a)
    title = " ".join(str(a.get("title") or "").split())[:80]
    if not title:
        raise ValueError("新名字是空的：title 写新名字")
    got = ctx.st.update_meta(fid, name=title)
    apps_changed(ctx)

    def undo() -> None:
        ctx.st.update_meta(fid, name=f["name"])
        apps_changed(ctx)
    return Done([{"label": f"{app['title']} 的工作流", "before": f["name"], "after": got["name"]}],
                f"工作流「{f['name']}」改名叫「{got['name']}」了", undo)


@command("workflow.describe", "改工作流的说明（应用页卡片上那一句）", params={"properties": {
    **WHICH, "text": {"type": "string", "description": "新说明，空 = 去掉"}}})
def describe(ctx, a: dict) -> Done:
    fid, f, _ = workflow_named(ctx, a)
    text = " ".join(str(a.get("text") or "").split())[:200]
    ctx.st.update_meta(fid, description=text)
    apps_changed(ctx)

    def undo() -> None:
        ctx.st.update_meta(fid, description=f["description"])
        apps_changed(ctx)
    return Done([{"label": f"「{f['name']}」的说明", "before": f["description"], "after": text}],
                f"工作流「{f['name']}」的说明" + (f"改成「{text}」了" if text else "去掉了"), undo)


@command("workflow.delete", "删掉一个工作流。挪进回收站，能撤销", risk="delete", params={"properties": WHICH})
def delete(ctx, a: dict) -> Done:
    from cyber_worker.studio.state import relocate_workflow
    fid, f, app = workflow_named(ctx, a)
    if ctx.st.recording and ctx.st.recording.workflow_id == fid:
        raise ValueError("正在录制这个工作流，先停止录制")
    path = ctx.st.workflow_path(fid)
    trash = ctx.st.trash / f"workflow-{app['platform']}-{datetime.datetime.now():%Y%m%d-%H%M%S}"
    moved = relocate_workflow(path, trash, path.stem)  # 挪进回收站（连同参考图、锚点），过几天自动清掉
    ctx.st.latest.pop(fid, None)
    apps_changed(ctx)

    def undo() -> None:
        stem = ctx.st.unique_stem(app["platform"], path.stem)
        relocate_workflow(moved, ctx.st.root / app["platform"] / "workflows", stem)
        shutil.rmtree(trash, ignore_errors=True)
        apps_changed(ctx)
    return Done([{"label": f"删掉 {app['title']} 的工作流", "before": f["name"], "after": ""}],
                f"工作流「{f['name']}」挪进了回收站（几天内能撤销）", undo)


@command("app.delete", "删掉整个应用和它的全部工作流。挪进回收站，能撤销", risk="delete", params={"properties": {
    "app": {"type": "string", "description": "应用名（先查 apps）"},
    "name": {"type": "string", "description": "同 app"}}})
def delete_app(ctx, a: dict) -> Done:
    name = str(a.get("app") or a.get("name") or "").strip()
    apps = ctx.st.apps(date.today())
    hits = [x for x in apps if name in (x["title"], x["platform"])] or [x for x in apps if name and name in x["title"]]
    if len(hits) != 1:
        raise ValueError(f"没找到叫「{name}」的应用（先查 apps）" if not hits
                         else "有好几个对得上（" + "、".join(x["title"] for x in hits[:4]) + "），先 ask_user 问是哪一个")
    app = hits[0]
    try:
        got = ctx.st.delete_app(app["platform"])
    except Exception as e:  # 录制中、执行中（HTTPException）：照原因说
        raise ValueError(getattr(e, "detail", None) or str(e)) from e
    apps_changed(ctx)

    def undo() -> None:
        ctx.st.restore_app(got["trash"])
        apps_changed(ctx)
    return Done([{"label": "删掉应用", "before": f"{app['title']}（{got['workflows']} 个工作流）", "after": ""}],
                f"应用「{app['title']}」和它的 {got['workflows']} 个工作流挪进了回收站（几天内能撤销）", undo,
                data={"trash": got["trash"], "title": app["title"]})


@command("audit.clear", "清空某一天的任务记录、工作流的运行记录和截图。清了找不回来", risk="delete", params={"properties": {
    "day": {"type": "string", "description": "YYYY-MM-DD，今天、昨天也行"}}, "required": ["day"]})
def clear_day(ctx, a: dict) -> Done:
    raw = str(a.get("day") or "").strip()
    day = {"今天": date.today(), "昨天": date.today() - timedelta(days=1)}.get(raw)
    if day is None:
        try:
            day = date.fromisoformat(raw)
        except ValueError as e:
            raise ValueError("day 写日期（YYYY-MM-DD），或者今天、昨天") from e
    from cyber_worker.studio.commands.task import clear_tasks
    app = ctx.st.app
    n = app.audit.delete_day(day) + clear_tasks(ctx, day)
    app.storage.remove_day(day)
    apps_changed(ctx)
    return Done([{"label": "清空运行记录", "before": f"{day:%m-%d} 的 {n} 条", "after": ""}],
                f"{day:%m-%d} 的运行记录清掉了（{n} 条）" if n else f"{day:%m-%d} 本来就没有运行记录")


def app_named(ctx, name: str) -> dict:
    name = str(name or "").strip()
    apps = ctx.st.apps(date.today())
    hits = [x for x in apps if name in (x["title"], x["platform"])] or [x for x in apps if name and name in x["title"]]
    if len(hits) != 1:
        raise ValueError(f"没找到叫「{name}」的应用（先查 apps）" if not hits
                         else "有好几个对得上（" + "、".join(x["title"] for x in hits[:4]) + "），先 ask_user 问是哪一个")
    return hits[0]


APP_NAME = {"type": "string", "description": "应用名（先查 apps）"}
APP = {"properties": {"app": APP_NAME}, "required": ["app"]}


@command("app.reset_icon", "应用的图标换回默认的（用户换过图标才有用）", params=APP)
def reset_icon(ctx, a: dict) -> Done:
    app = app_named(ctx, a["app"])
    ctx.st.reset_app_icon(app["platform"])
    apps_changed(ctx)
    return Done([], f"「{app['title']}」的图标换回默认的了")


@command("app.restore", "把刚删掉的应用从回收站放回来（页面上的「撤销」）", agent=False, params={
    "properties": {"trash": {"type": "string", "description": "回收站里的名字"}}, "required": ["trash"]})
def restore(ctx, a: dict) -> Done:
    try:
        platform = ctx.st.restore_app(a["trash"])
    except Exception as e:  # 同名的又建了一个（HTTPException）：照原因说
        raise ValueError(getattr(e, "detail", None) or str(e)) from e
    apps_changed(ctx)
    return Done([], "放回来了", data={"platform": platform})


def local_file(path: str, what: str) -> bytes:
    """助手给的本机文件：只读主文件夹里的、不是隐藏文件也不是密钥（和 read_file 同一套检查）。"""
    from cyber_worker.automation.agent.tools.local_files import checked
    p, why = checked(path)
    if p is None or not p.is_file():
        raise ValueError(why or f"「{path}」不是文件：写{what}的完整路径")
    return p.read_bytes()


PATH = {"type": "string", "description": "本机文件的完整路径（不知道就先 read_file 看文件夹找）"}


@command("app.set_icon", "用本机的一张图片当应用的图标", params={"properties": {"app": APP_NAME, "path": PATH},
                                                  "required": ["app", "path"]})
def set_icon(ctx, a: dict) -> Done:
    from cyber_worker.studio.state import CUSTOM_ICON
    app = app_named(ctx, a["app"])
    icon = ctx.st.app_dir(app["platform"]) / CUSTOM_ICON
    old = icon.read_bytes() if icon.exists() else None
    try:
        ctx.st.set_app_icon(app["platform"], local_file(a["path"], "图片"))
    except ValueError as e:
        raise ValueError("这个文件不是能用的图片：换一张 PNG 或 JPG") from e
    apps_changed(ctx)

    def undo() -> None:
        icon.write_bytes(old) if old is not None else icon.unlink(missing_ok=True)
        apps_changed(ctx)
    return Done([{"label": f"「{app['title']}」的图标", "before": "", "after": "换好了"}], "图标换好了", undo)


@command("app.import", "导入本机的一个应用包（.cwpack）", params={"properties": {"path": PATH}, "required": ["path"]})
def import_app(ctx, a: dict) -> Done:
    got = route(ctx.st.import_pack, local_file(a["path"], "应用包"))
    apps_changed(ctx)
    return Done([], f"导入了「{got.get('title') or got['platform']}」：{len(got['ids'])} 个工作流")


page_command("app.export", "把一个应用的全部工作流导出成应用包（.cwpack，浏览器里下载）", params=APP, done="导出了")

page_command("audit.view", "审计页换到哪一天、哪个标签，或者搜某件任务、某个工作流", page="audit", params={"properties": {
    "day": {"type": "string", "description": "YYYY-MM-DD"},
    "find": {"type": "string", "description": "搜任务、工作流或应用的名字；空字符串 = 不搜了"},
    "show": {"type": "string", "enum": ["all", "bad", "unmet", "stopped"],
             "enumNames": ["全部", "失败", "没办成", "停止"]}}})
