"""通用 PlatformPort 实现：应用的流程就是它能做的事。把「群里发消息，群名=徒步群、内容=…」翻译成
跑那个流程、填那几个变量，交给执行器排队执行。所有平台共用这一份代码；加平台只加平台包。
"""

from __future__ import annotations

from collections.abc import Callable

from cyber_worker.adapters.loader import PlatformPack
from cyber_worker.engine.ports.platform import ActionResult, Operation
from cyber_worker.flow.runner import RunResult, RunStatus
from cyber_worker.flow.schema import Flow

# 跑一个流程：(流程, 变量, 空跑) → 结果。bootstrap 里接到执行器上（排队、等你停手、急停）
RunFlow = Callable[[Flow, dict[str, str], bool], RunResult]


def operation_of(flow: Flow) -> Operation:
    return Operation(flow.name, flow.description, {v: flow.variable_notes.get(v, "") for v in flow.variables},
                     any(getattr(s, "sends", False) for s in flow.steps))


class ScreenAdapter:
    def __init__(self, pack: PlatformPack, run: RunFlow) -> None:
        self.pack = pack
        self.name = pack.name
        self._run = run

    def _flows(self) -> dict[str, Flow]:
        out: dict[str, Flow] = {}
        for p in self.pack.flow_paths():
            try:
                flow = Flow.load(p)
            except Exception:  # noqa: BLE001, S112 —— 一个流程读不出来，别的照样能用
                continue
            out.setdefault(flow.name, flow)
        return out

    def operations(self) -> list[Operation]:
        return [operation_of(f) for f in self._flows().values()]

    def do(self, operation: str, inputs: dict[str, str] | None = None, *, dry_run: bool = False) -> ActionResult:
        inputs = dict(inputs or {})
        flow = self._flows().get(operation)
        if flow is None:
            return ActionResult(False, "unknown", f"应用「{self.name}」里没有「{operation}」这个流程：先在 studio 里录一个")
        extra = [k for k in inputs if k not in flow.variables]
        if extra:
            return ActionResult(False, "failed", f"「{operation}」没有变量「{'」「'.join(extra)}」：它要填的是「"
                                f"{'」「'.join(flow.variables) or '（不用填）'}」")
        r = self._run(flow, inputs, dry_run)
        return ActionResult(r.status in (RunStatus.OK, RunStatus.DRY_RUN_STOPPED), r.status.value, r.reason, r.run_id)
