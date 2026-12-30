"""审计页上的一件件任务：查没做成的、再试一次、让助手看原因、反馈到 GitHub。"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from cyber_worker.engine import issue_report
from cyber_worker.studio import feedback, updates
from cyber_worker.studio.activity import Activity
from cyber_worker.studio.commands import Done, command, page_command, state
from cyber_worker.studio.task_log import TaskLog

DAYS, ROWS = 3, 12  # 查最近几天、最多几件
NAMES = {issue_report.FAILED: "失败", issue_report.UNMET: "做完但没办成"}
PIECES = {"type": "object", "description": "报告的各项：编号 → 内容"}


def recent(ctx) -> list[dict]:
    """最近没做成的事，新的在前。"""
    log = Activity(ctx.st)
    rows = [r for d in log.days()[:DAYS] for r in log.day(d["day"])]
    return [r for r in rows if r["status"] in NAMES][:ROWS]


@state("failed_tasks", "最近没做成的事（编号、哪件、为什么）：反馈问题、再试一次之前先查")
def show_failed(ctx) -> str:
    return "\n".join(f"- {r['id']}：{r['title']}（{r['at'][5:16].replace('T', ' ')}，"
                     f"{NAMES[r['status']]}：{r['reason'][:80]}）"
                     for r in recent(ctx)) or f"最近 {DAYS} 天没有没做成的事"


page_command("task.retry", "审计页：把这件事再交给助手做一次", agent=False, params={"properties": {}})
page_command("task.explain", "审计页：让助手看看这件事为什么没做成", agent=False, params={"properties": {}})
page_command("task.report_open", "打开反馈问题的预览", page="audit", agent=False, params={"properties": {
    "id": {"type": "string", "description": "哪件事的编号"}, "note": {"type": "string", "description": "先填好的补充"}},
    "required": ["id"]})


@command("task.report", "反馈软件的问题：打开一份自动抹掉隐私的出错报告给用户看，由他自己去 GitHub 提交", params={"properties": {
    "id": {"type": "string", "description": "哪件没做成的事（先查 failed_tasks）；不写 = 最近一件"},
    "note": {"type": "string", "description": "用户补充的情况：什么时候才这样、本来想要什么样。不写真实姓名、住址、号码和密码"}}})
def report(ctx, a: dict) -> Done:
    rows = recent(ctx)
    tid = str(a.get("id") or "") or (rows[0]["id"] if rows else "")
    if not tid:
        raise ValueError(f"最近 {DAYS} 天没有没做成的事，没有能反馈的记录")
    if all(r["id"] != tid for r in rows):
        raise ValueError("没有这件事：先查 failed_tasks，照上面的编号写")
    ctx.page("task.report_open", {"id": tid, "note": str(a.get("note") or "")})
    return Done([], "反馈的预览打开了，隐私信息自动抹掉了。告诉用户看一眼，再点「去 GitHub 提交」；还没有提交")


@command("task.report_send", "打开填好的 GitHub 反馈页面", agent=False, risk="send", params={"properties": {
    "title": {"type": "string", "description": "报告的标题"}, "fields": PIECES,
    "picture": {"type": "boolean", "description": "带截图：打好码的图已经在剪贴板里"}}, "required": ["title", "fields"]})
def send(ctx, a: dict) -> Done:
    picture, page = bool(a.get("picture")), ctx.st.app.page_form
    mark = page.clipboard() if picture and page is not None and page.available() else None
    url, form = feedback.github_link(str(a["title"]), dict(a["fields"]), picture, mark is not None)
    updates.open_page(url)
    if not picture:
        return Done([], "GitHub 打开了，看一眼再点提交")
    if mark is None:
        return Done([], f"GitHub 打开了：{feedback.PASTE_YOURSELF}，再点提交")
    return Done([], "正在替你贴截图，停在 GitHub 那个页面就行", data={
        "mark": mark, "form": form, "lines": feedback.filled_lines(url)})


@command("task.report_paste", "把打好码的截图贴进刚打开的 GitHub 页面，不提交", agent=False, risk="send", params={"properties": {
    "mark": {"type": "integer", "description": "截图放进剪贴板时的编号"},
    "form": {"type": "boolean", "description": "页面是不是按反馈表填的"},
    "lines": {"type": "array", "items": {"type": "string"}, "description": "填进页面的内容，认页面用"}},
    "required": ["mark", "form"]})
def paste(ctx, a: dict) -> Done:
    return Done([], feedback.paste_picture(ctx.st.app, int(a["mark"]), bool(a["form"]),
                                          [str(x) for x in a.get("lines") or []]))


@command("task.report_text", "发到交流群的几行话，复制用", agent=False, params={"properties": {"fields": PIECES},
                                                                "required": ["fields"]})
def text(ctx, a: dict) -> Done:
    return Done([], "", data={"text": issue_report.as_message(dict(a["fields"]))})


def clear_tasks(ctx, day: date) -> int:
    return TaskLog(Path(ctx.st.user_data)).delete_day(day)
