"""工作流编辑器（应用页上点开一个工作流）：录制、空跑、执行、改步骤、撤销、截图、框锚点；急停哪一页都能用。

编辑器的命令都要先开着那个工作流的编辑器（workflow.open 打开）；急停在后台做，哪里都能叫。"""
from __future__ import annotations

import json

from cyber_worker.studio.commands import Done, command, page_command, route, state

STEP_KINDS = ["click", "hover", "drag", "scroll", "type", "key", "wait", "read", "if", "repeat", "end", "ai"]
STEP_NAMES = ["点击", "悬停", "拖动", "滚动", "打字", "按键", "等待", "监控", "判断", "重复", "结束", "AI 操作"]
STEP = {"type": "string", "description": "第几步（写数），或步骤的编号（先查 editor；延迟只有编号，如 d02）"}
KIND = {"type": "string", "enum": STEP_KINDS, "enumNames": STEP_NAMES}
# 步骤里指着画面、图片、编号的几项：由录制和框选定，不能用话改
FIXED = ("id", "action", "shot", "target", "win", "inside", "other")
WORKFLOW_FIELDS = ("variables", "variable_notes", "app", "title")  # 不写 step 时改的是工作流设置


def _current(ctx):
    from cyber_worker.automation.schema import Workflow
    if not ctx.st.current_id:
        raise ValueError("编辑器里没开着工作流：先用 workflow.open 打开")
    return Workflow.load(ctx.st.workflow_path(ctx.st.current_id))


@state("editor", "编辑器里开着的工作流和它的每一步")
def show(ctx) -> str:
    workflow = _current(ctx)
    lines = [f"工作流「{workflow.name}」，变量：{'、'.join(workflow.variables) or '没有'}"]
    for s in workflow.steps:
        d = s.model_dump(mode="json", exclude_defaults=True, exclude={"id", "action", "shot", "target"})
        lines.append(f"- {s.id}（{dict(zip(STEP_KINDS, STEP_NAMES, strict=True)).get(s.action, s.action)}）"
                     f"：{json.dumps(d, ensure_ascii=False)}")
    return "\n".join(lines)


@command("run.panic", "急停：中止正在执行的工作流、清空排队的，助手手上的活也停")
def panic(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import run
    got = route(run.panic, ctx.request)
    n = got.get("cancelled_queued") or 0
    return Done([], f"已急停，另外取消了 {n} 个排队中的任务" if n else "已急停", data=got)


page_command("editor.record", "开始或停止录制（编辑器里开着的工作流；还没有工作流就先点选目标窗口新建）", page="editor")
page_command("editor.dry_run", "空跑开着的工作流：完整走一遍，但跳过「发送」", page="editor")
page_command("editor.run", "真的执行开着的工作流（会发送）", page="editor", risk="send")
page_command("editor.add_step", "在开着的工作流里加一步", page="editor", params={"properties": {
    "kind": KIND, "after": {**STEP, "description": "加在哪一步后面，不写 = 最后"}}, "required": ["kind"]})
page_command("editor.undo", "撤销编辑器里上一次改动", page="editor", instant=True)
page_command("editor.redo", "重做编辑器里撤销掉的改动", page="editor", instant=True)
page_command("editor.delete_steps", "删掉开着的工作流里的步骤（编辑器里能撤销）", page="editor", params={"properties": {
    "steps": {"type": "array", "items": {"type": "string"}, "description": "哪几步，不写 = 页面上勾选或选中的"}}})
page_command("editor.select", "选中一步：右边显示它的设置，画面切到它", page="editor", params={
    "properties": {"step": STEP}, "required": ["step"]})
page_command("editor.duplicate", "把一步复制一份，接在它后面", page="editor", params={
    "properties": {"step": STEP}, "required": ["step"]})
page_command("editor.move", "把一步挪到另一步的位置", page="editor", params={
    "properties": {"step": STEP, "to": {**STEP, "description": "挪到第几步的位置"}}, "required": ["step", "to"]})
page_command("editor.change", "把一步换成另一种步骤", page="editor", params={
    "properties": {"step": STEP, "kind": KIND}, "required": ["step", "kind"]})
page_command("editor.tab", "编辑器右边换到哪个标签", page="editor", params={"properties": {
    "tab": {"type": "string", "enum": ["step", "workflow", "run"], "enumNames": ["步骤", "工作流设置",
                                                                                 "运行"]}}, "required": ["tab"]})
page_command("editor.frame", "编辑器中间看哪种画面", page="editor", params={"properties": {
    "frame": {"type": "string", "enum": ["reference", "latest"], "enumNames": ["录制画面", "当前画面"]}}, "required": ["frame"]})
page_command("editor.auto_page", "给一步自动选好「所在页面」（打字、发送前核对在不在对的页面）", page="editor", params={
    "properties": {"step": STEP}, "required": ["step"]})


@command("editor.set", "改开着的工作流里一步的参数；不写 step 改工作流设置。编辑器里能撤销", scope="page", page="editor", params={
    "properties": {
    "step": STEP,
    "fields": {"type": "object", "description": "要改的几项和新值，名字照 editor 查到的写（如 seconds、text、combo、count、"
                                                "delay_after、note、sends、expected_page），写 null = 去掉；"
                                                f"工作流设置能改 {' / '.join(WORKFLOW_FIELDS)}"}}, "required": ["fields"]})
def set_fields(ctx, a: dict) -> Done:
    from pydantic import ValidationError

    from cyber_worker.automation.schema import Workflow
    workflow, fields = _current(ctx).model_dump(mode="json"), dict(a["fields"])
    if a.get("step"):
        sid = str(a["step"]).strip()
        sid = f"s{int(sid):02d}" if sid.isdigit() else sid
        target = next((s for s in workflow["steps"] if s["id"] == sid), None)
        if target is None:
            raise ValueError(f"没有第 {a['step']} 步（先查 editor）")
        if bad := [k for k in fields if k in FIXED]:
            raise ValueError(f"{'、'.join(bad)} 改不了：类型用 editor.change 换，位置、目标图在画面上框")
        if bad := [k for k in fields if k not in target]:
            raise ValueError(f"这一步没有 {'、'.join(bad)}，能改的：{'、'.join(k for k in target if k not in FIXED)}")
        for k, v in fields.items():
            target.pop(k) if v is None else target.update({k: v})
    else:
        sid = ""
        if not fields or any(k not in WORKFLOW_FIELDS for k in fields):
            raise ValueError(f"工作流设置能改的：{' / '.join(WORKFLOW_FIELDS)}；改某一步要写 step")
        for k, v in fields.items():
            (workflow["window"] if k in ("app", "title") else workflow)[k] = v
    try:
        Workflow.model_validate(workflow)
    except ValidationError as e:
        one = e.errors()[0]
        raise ValueError(f"{'.'.join(str(x) for x in one['loc'][-1:])} 的值不对：{one['msg']}") from e
    ctx.page("editor.set", {"step": sid, "fields": fields})
    return Done([], "改好了")


page_command("editor.capture", "截一张目标窗口现在的样子；replace = 替换录制画面（录错时用）", page="editor", params={
    "properties": {"replace": {"type": "boolean", "description": "替换录制画面"}}})
page_command("editor.anchor", "开始 / 结束框锚点（在画面上拖出这个页面独有、不会变的一块）", page="editor")
