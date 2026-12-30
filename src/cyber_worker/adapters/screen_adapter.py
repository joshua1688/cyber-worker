"""通用 PlatformPort 实现：应用的工作流就是它能做的事。把「群里发消息，群名=徒步群、内容=…」翻译成
跑那个工作流、填那几个变量，交给执行器排队执行。所有平台共用这一份代码；加平台只加平台包。
"""

from __future__ import annotations

from collections.abc import Callable

from cyber_worker.adapters.loader import PlatformPack
from cyber_worker.automation.runner import RunResult, RunStatus
from cyber_worker.automation.schema import Workflow
from cyber_worker.engine.ports.platform import ActionResult, Operation

# 跑一个工作流：(工作流, 变量, 空跑) → 结果。bootstrap 里接到执行器上（排队、等你停手、急停）
RunWorkflow = Callable[[Workflow, dict[str, str], bool], RunResult]


def operation_of(workflow: Workflow) -> Operation:
    return Operation(workflow.name, workflow.description, {v: workflow.variable_notes.get(v, "") for v in workflow.variables},
                     any(getattr(s, "sends", False) for s in workflow.steps))


class ScreenAdapter:
    def __init__(self, pack: PlatformPack, run: RunWorkflow) -> None:
        self.pack = pack
        self.name = pack.name
        self._run = run

    def _workflows(self) -> dict[str, Workflow]:
        out: dict[str, Workflow] = {}
        for p in self.pack.workflow_paths():
            try:
                workflow = Workflow.load(p)
            except Exception:  # noqa: BLE001, S112 —— 一个工作流读不出来，别的照样能用
                continue
            out.setdefault(workflow.name, workflow)
        return out

    def operations(self) -> list[Operation]:
        return [operation_of(f) for f in self._workflows().values()]

    def do(self, operation: str, inputs: dict[str, str] | None = None, *, dry_run: bool = False) -> ActionResult:
        inputs = dict(inputs or {})
        workflow = self._workflows().get(operation)
        if workflow is None:
            return ActionResult(False, "unknown", f"应用「{self.name}」里没有「{operation}」这个工作流：先在 studio 里录一个")
        extra = [k for k in inputs if k not in workflow.variables]
        if extra:
            return ActionResult(False, "failed", f"「{operation}」没有变量「{'」「'.join(extra)}」：它要填的是「"
                                f"{'」「'.join(workflow.variables) or '（不用填）'}」")
        r = self._run(workflow, inputs, dry_run)
        return ActionResult(r.status in (RunStatus.OK, RunStatus.DRY_RUN_STOPPED), r.status.value, r.reason, r.run_id)
