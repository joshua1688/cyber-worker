"""流程编辑器（应用页上点开一个流程）：录制、空跑、执行、加步骤、撤销、截图、框锚点；急停哪一页都能用。

编辑器的命令都要先开着那个流程的编辑器（actions.Registry.page 会说怎么打开）；急停在后台做，哪里都能叫。"""
from __future__ import annotations

from cyber_worker.studio.commands import Done, command, page_command, route

STEP_KINDS = ["click", "hover", "drag", "scroll", "type", "key", "wait", "read", "if", "repeat", "end", "ai"]
STEP_NAMES = ["点击", "悬停", "拖动", "滚动", "打字", "按键", "等待", "监控", "判断", "重复", "结束", "AI 操作"]


@command("run.panic", "急停：中止正在执行的流程、清空排队的，助手手上的活也停")
def panic(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import run
    got = route(run.panic, ctx.request)
    n = got.get("cancelled_queued") or 0
    return Done([], f"已急停，另外取消了 {n} 个排队中的任务" if n else "已急停", data=got)


page_command("editor.record", "开始或停止录制（编辑器里开着的流程；还没有流程就先点选目标窗口新建）", page="editor")
page_command("editor.dry_run", "空跑开着的流程：完整走一遍，但跳过「发送」", page="editor")
page_command("editor.run", "真的执行开着的流程（会发送）", page="editor", risk="send")
page_command("editor.add_step", "在开着的流程里加一步（加在最后）", page="editor", params={"properties": {
    "kind": {"type": "string", "enum": STEP_KINDS, "enumNames": STEP_NAMES}}, "required": ["kind"]})
page_command("editor.undo", "撤销编辑器里上一次改动", page="editor", instant=True)
page_command("editor.redo", "重做编辑器里撤销掉的改动", page="editor", instant=True)
page_command("editor.delete_steps", "删掉编辑器里勾选的（没勾就是选中的那一步）步骤", page="editor", risk="delete")
page_command("editor.capture", "截一张目标窗口现在的样子；replace = 替换录制画面（录错时用）", page="editor", params={
    "properties": {"replace": {"type": "boolean", "description": "替换录制画面"}}})
page_command("editor.anchor", "开始 / 结束框锚点（在画面上拖出这个页面独有、不会变的一块）", page="editor")
