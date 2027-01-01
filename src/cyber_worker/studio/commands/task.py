"""审计页上的一件件任务：查没做成的、再试一次、让助手看原因、反馈到 GitHub。"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from cyber_worker.automation.agent.offer import Offer
from cyber_worker.engine import issue_report
from cyber_worker.studio import feedback, issue_offer, updates
from cyber_worker.studio.activity import Activity
from cyber_worker.studio.commands import Done, command, page_command, state
from cyber_worker.studio.task_log import TaskLog

DAYS, ROWS = 3, 12  # 查最近几天、最多几件
STEPS, WORDS = 8, 300  # 一件事列最后几步、原话和原因各最多几个字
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


@state("failed_steps", "最近没做成的事每一步做了什么、停在哪、当时的报错：说为什么没做成、怎么解决之前先查，name 写编号或哪件事")
def show_steps(ctx) -> str:
    log, out = Activity(ctx.st), []
    for r in recent(ctx):
        d = log.detail(r["id"])
        first = max(0, d["stop"] + 1 - STEPS)
        steps = [f"  {i + 1}. {s['did']}{'' if s['ok'] else '（没成）'}{'  ← 停在这里' if i == d['stop'] else ''}"
                 for i, s in enumerate(d["steps"][:d["stop"] + 1]) if i >= first]
        kind, where = issue_report.crash_point(d["crash"])
        out.append("\n".join([f"- {r['id']}：{r['title']}（{NAMES[r['status']]}）", f"  原话：{d['text'][:WORDS]}",
                              f"  当时说的原因：{(d['reason'] or d['answer'] or '没说')[:WORDS]}", *steps,
                              *([f"  程序出错：{kind} {where}".rstrip()] if kind else [])]))
    return "\n".join(out) or f"最近 {DAYS} 天没有没做成的事"


page_command("task.retry", "审计页：把这件事再交给助手做一次", agent=False, params={"properties": {}})
page_command("task.explain", "审计页：让助手看看这件事为什么没做成", agent=False, params={"properties": {}})
page_command("task.report_open", "打开反馈问题的预览", page="audit", agent=False, params={"properties": {
    "id": {"type": "string", "description": "哪件事的编号"}, "note": {"type": "string", "description": "先填好的补充"}},
    "required": ["id"]})


REPORT = "反馈软件的问题：把没做成的事写成一份自动抹掉隐私的出错报告放进聊天，程序问用户，他点了才提交到 GitHub"


@command("task.report", REPORT, params={"properties": {
    "id": {"type": "string", "description": "哪件没做成的事（先查 failed_tasks，照编号写）"},
    "note": {"type": "string", "description": "用户补充的情况：什么时候才这样、本来想要什么样。不写真实姓名、住址、号码和密码"}}})
def report(ctx, a: dict) -> Done:
    rows = recent(ctx)
    if not rows:
        raise ValueError(f"最近 {DAYS} 天没有没做成的事，没有能反馈的记录")
    tid = str(a.get("id") or "") or (rows[0]["id"] if len(rows) == 1 else "")
    if all(r["id"] != tid for r in rows):  # 要公开的东西不能猜：没说是哪件就不拿最近一件顶上
        raise ValueError("id 要写清是哪一件，照用户说的从这里挑；分不清就用 ask_user 列出来让他选：\n" + show_failed(ctx))
    note = str(a.get("note") or "")
    if ctx.clicked:
        ctx.page("task.report_open", {"id": tid, "note": note})
        return Done([], "反馈的预览打开了，看一眼再点「去 GitHub 提交」")
    r = issue_offer.prepare(ctx.st, tid, note)
    return Done([], "报告放进聊天了，还没有提交", card=r.card, offer=Offer(
        f"issue:{tid}", "提交到 GitHub 吗？提交后谁都能看到。", "提交", "先不提交", r.form, tuple(r.fields),
        "好，先不提交。想交的时候再说一声。"))


@command("task.report_send", "打开填好的 GitHub 反馈页面", agent=False, risk="send", params={"properties": {
    "title": {"type": "string", "description": "报告的标题"}, "fields": PIECES,
    "picture": {"type": "boolean", "description": "带截图：打好码的图已经在剪贴板里"}}, "required": ["title", "fields"]})
def send(ctx, a: dict) -> Done:
    picture, page = bool(a.get("picture")), ctx.st.app.page_form
    mark = page.clipboard() if picture and page is not None and page.available() else None
    url = feedback.github_link(str(a["title"]), dict(a["fields"]), picture, mark is not None)
    updates.open_page(url)
    if not picture:
        return Done([], "GitHub 打开了，看一眼再点提交")
    if mark is None:
        return Done([], f"GitHub 打开了：{feedback.PASTE_YOURSELF}，再点提交")
    return Done([], "正在替你贴截图，停在 GitHub 那个页面就行", data={
        "mark": mark, "lines": feedback.filled_lines(url)})


@command("task.report_paste", "把打好码的截图贴进刚打开的 GitHub 页面，不提交", agent=False, risk="send", params={"properties": {
    "mark": {"type": "integer", "description": "截图放进剪贴板时的编号"},
    "lines": {"type": "array", "items": {"type": "string"}, "description": "填进页面的内容，认页面用"}},
    "required": ["mark"]})
def paste(ctx, a: dict) -> Done:
    return Done([], feedback.paste_picture(ctx.st.app, int(a["mark"]), [str(x) for x in a.get("lines") or []]))


@command("task.report_text", "发到交流群的几行话，复制用", agent=False, params={"properties": {"fields": PIECES},
                                                                "required": ["fields"]})
def text(ctx, a: dict) -> Done:
    return Done([], "", data={"text": issue_report.as_message(dict(a["fields"]))})


def clear_tasks(ctx, day: date) -> int:
    return TaskLog(Path(ctx.st.user_data)).delete_day(day)
