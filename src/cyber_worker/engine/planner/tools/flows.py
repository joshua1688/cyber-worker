"""流程的工具（reuse_flow / create_flow / save_flow）的硬规矩：变量填全、不编内容、发出去的只发一次。"""

from __future__ import annotations

from cyber_worker.engine.planner.checks import _WEB, _squeeze, _sum_from_said, asked_times, rule
from cyber_worker.engine.planner.situation import Rejected, Situation


@rule("reuse_flow")
def _reuse_flow(tool: str, args: dict, s: Situation) -> dict:
    if s.building:
        raise Rejected("正在新建流程，先做完或放弃")
    op = next((o for o in s.operations if o.name == args.get("flow")), None)
    if op is None:
        raise Rejected(f"没有叫「{args.get('flow')}」的流程，只能从「现有流程」里选")
    inputs = args.get("inputs") if isinstance(args.get("inputs"), dict) else {}
    missing = [k for k in op.inputs if not str(inputs.get(k, "")).strip()]
    if missing:
        raise Rejected(f"这些变量没填：{'、'.join(missing)}。信息不够就用 ask_user 问")
    extra = [k for k in inputs if k not in op.inputs]
    if extra:
        raise Rejected(f"这个流程没有这些变量：{'、'.join(extra)}")
    if sum(x.startswith(f"回放流程「{op.name}」") and "失败" in x for x in s.done) >= 2:
        raise Rejected(f"「{op.name}」这次回放已经失败两次了，不要再用它。用 create_flow 换个名字新建，或者用 fail 说明")
    filled = "，".join(f"{k}={v}" for k, v in inputs.items())
    ran = sum(x.startswith(f"回放流程「{op.name}」（{filled}）：做完了") for x in s.done)
    if ran >= (1 if op.sends else asked_times(s)):  # 发出去的东西，说了几遍也只发一次
        raise Rejected(f"这句话要的「{op.name}」已经成功做了 {ran} 次，这就是用户要的，再做会发两次。"
                       "用 finish 直接说做好了什么，不要提重复的事")
    said = _squeeze(" ".join([s.task, *s.steers, *(x for pair in s.history for x in pair)]))
    # 不发东西的流程里，要打开哪个网页由你来定（搜索网址是你拿用户的问题拼的，写不成原话）：只是去看，不算编内容
    made_up = [k for k, v in inputs.items() if _squeeze(str(v)) not in said
               and (op.sends or not (_sum_from_said(_squeeze(str(v)), said) or _WEB.match(str(v).strip())))]
    if made_up:  # 内容要来自用户这句话，不能是模型编的；用户亲口说的就是确认，模型写的要进审核
        hint = "这是要发出去的内容，用 to_review 放进审核" if op.sends else "不确定就用 ask_user 问"
        raise Rejected(f"这些变量的内容不是用户说的：{'、'.join(made_up)}。{hint}")
    return args


@rule("create_flow")
def _create_flow(tool: str, args: dict, s: Situation) -> dict:
    if s.building:
        raise Rejected(f"已经在新建「{s.building}」了")
    name = str(args.get("name", "")).strip()
    if not name:
        raise Rejected("新建流程要有名字")
    if any(o.name == name for o in s.operations):
        raise Rejected(f"已经有「{name}」了，先看能不能复用")
    names = args.get("variables") if isinstance(args.get("variables"), list) else []
    inputs = args.get("inputs") if isinstance(args.get("inputs"), dict) else {}
    missing = [v for v in names if not str(inputs.get(v, "")).strip()]
    if missing:
        raise Rejected(f"这些变量没填这次的内容（inputs）：{'、'.join(map(str, missing))}")
    return args


@rule("save_flow")
def _save_flow(tool: str, args: dict, s: Situation) -> dict:
    if not s.building:
        raise Rejected("没有正在新建的流程。做完了就用 finish，做不了就用 fail")
    return args
