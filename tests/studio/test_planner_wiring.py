"""助手的循环给规划器传的每一样，真接线那层都要收：测试里用的是假规划器，漏接了别的测试看不出来。"""
from __future__ import annotations

import ast
import inspect
import textwrap

from cyber_worker.automation.agent.jobs import JobControl
from cyber_worker.studio.wiring import planner as wiring


def test_the_real_planner_takes_every_card_field_the_loop_sends():
    step = next(n for n in ast.walk(ast.parse(inspect.getsource(wiring))) if isinstance(n, ast.FunctionDef) and n.name == "step")
    takes = {a.arg for a in (*step.args.args, *step.args.kwonlyargs)}
    loop = ast.parse(textwrap.dedent(inspect.getsource(JobControl._ask_plan)))
    goal = next(n.value for n in ast.walk(loop) if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "goal")
    sent = {k.value for d in ast.walk(goal) if isinstance(d, ast.Dict) for k in d.keys if isinstance(k, ast.Constant)}
    call = next(n for n in ast.walk(loop) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "_plan")
    sent = (sent | {k.arg for k in call.keywords if k.arg}) - {"text", "done"}  # 清单每一项里的键不是参数
    assert "parts_quiet" in sent and sent <= takes, sent - takes
