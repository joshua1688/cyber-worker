"""工作流的工具（reuse_workflow / create_workflow / save_workflow）的硬规矩：变量填全、不编内容、发出去的只发一次。"""

from __future__ import annotations

import re

from cyber_worker.engine import fuzzy
from cyber_worker.engine.planner.checks import WEB, asked_times, rule, squeeze
from cyber_worker.engine.planner.situation import Rejected, Situation

NUMBER = re.compile(r"\d+(?:\.\d+)?")


@rule("reuse_workflow")
def _reuse_workflow(tool: str, args: dict, s: Situation) -> dict:
    if s.building:
        raise Rejected("正在新建工作流，先做完或放弃")
    op = next((o for o in s.operations if o.name == args.get("workflow")), None)
    if op is None:
        asked = str(args.get("workflow") or "")
        near = fuzzy.hint(asked, fuzzy.rank(asked, [o.name for o in s.operations], limit=3))
        raise Rejected(f"没有叫「{asked}」的工作流，只能从「现有工作流」里选" + (f"。{near}" if near else ""))
    inputs = args.get("inputs") if isinstance(args.get("inputs"), dict) else {}
    missing = [k for k in op.inputs if not str(inputs.get(k, "")).strip()]
    if missing:
        raise Rejected(f"这些变量没填：{'、'.join(missing)}。信息不够就用 ask_user 问")
    extra = [k for k in inputs if k not in op.inputs]
    if extra:
        raise Rejected(f"这个工作流没有这些变量：{'、'.join(extra)}")
    if sum(x.startswith(f"回放工作流「{op.name}」") and "失败" in x for x in s.done) >= 2:
        raise Rejected(f"「{op.name}」这次回放已经失败两次了，不要再用它。用 create_workflow 换个名字新建，或者用 fail 说明")
    filled = "，".join(f"{k}={v}" for k, v in inputs.items())
    ran = sum(x.startswith(f"回放工作流「{op.name}」（{filled}）：做完了") for x in s.done)
    if ran >= (1 if op.sends else asked_times(s)):  # 发出去的东西，说了几遍也只发一次
        raise Rejected(f"这句话要的「{op.name}」已经成功做了 {ran} 次，这就是用户要的，再做会发两次。"
                       "用 finish 直接说做好了什么，不要提重复的事")
    said = squeeze(" ".join([s.task, *s.steers, *(x for pair in s.history for x in pair)]))
    # 只看不发（搜索、查询、打开网页）：名字可以填弄清楚的正确内容（纠正过的片名、拼好的网址），搜错了也不会发出东西
    if not op.sends:
        heard = set(NUMBER.findall(said))
        invented = [k for k, v in inputs.items() if not WEB.match(str(v).strip())
                    and any(n not in heard for n in NUMBER.findall(str(v)))]
        if invented:  # 数字不能编：编了数，算出来、查出来的就是错的
            raise Rejected(f"这些变量里的数字不是用户说过的（也不是上一个答案里的）：{'、'.join(invented)}。"
                           "不确定就用 ask_user 问")
        return args
    made_up = [k for k, v in inputs.items() if squeeze(str(v)) not in said]
    if made_up:  # 发出去的内容要来自用户的话，不能是模型编的；用户亲口说的就是确认，模型写的要进审核
        raise Rejected(f"这些变量的内容不是用户说的：{'、'.join(made_up)}。这是要发出去的内容，用 to_review 放进审核")
    return args


@rule("create_workflow")
def _create_workflow(tool: str, args: dict, s: Situation) -> dict:
    if s.building:
        raise Rejected(f"已经在新建「{s.building}」了")
    name = str(args.get("name", "")).strip()
    if not name:
        raise Rejected("新建工作流要有名字")
    if any(o.name == name for o in s.operations):
        raise Rejected(f"已经有「{name}」了，先看能不能复用")
    names = args.get("variables") if isinstance(args.get("variables"), list) else []
    inputs = args.get("inputs") if isinstance(args.get("inputs"), dict) else {}
    missing = [v for v in names if not str(inputs.get(v, "")).strip()]
    if missing:
        raise Rejected(f"这些变量没填这次的内容（inputs）：{'、'.join(map(str, missing))}")
    return args


@rule("save_workflow")
def _save_workflow(tool: str, args: dict, s: Situation) -> dict:
    if not s.building:
        raise Rejected("没有正在新建的工作流。做完了就用 finish，做不了就用 fail")
    return args
