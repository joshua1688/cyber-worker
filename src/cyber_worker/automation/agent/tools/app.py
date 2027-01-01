"""改软件自己：设置、人格、记忆、定时、审核"""

from __future__ import annotations

import re

from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.state import (
    Run,
)
from cyber_worker.automation.agent.tools import web_form
from cyber_worker.engine import planner


class AppTools:
    """LiveRunner 的一部分（mixin）：改软件自己：设置、人格、记忆、定时、审核"""

    def _app_tool(self, run: Run, tool: str, a: dict, said: str = "") -> str:
        """查、改软件本身（studio/actions.Registry，工作室给）。改了的放一张「设置改了」卡片进这件事的结果。"""
        reg = self.actions
        if reg is None:
            return f"{tool} 失败：这里没有接软件操作"
        if tool == "app_query":
            try:
                return f"查 {a.get('what')}：\n{reg.query(str(a.get('what') or ''), str(a.get('name') or ''))}"
            except (ValueError, KeyError, TypeError) as e:
                return f"{tool} 失败：{e}"
        told = []
        for one in [a, *(a.get("more") or [])]:  # 好几项一次做完：卡片并成一张，做到出错的那一项就停
            said_one = self._app_one(run, reg, one, said)
            told.append(said_one)
            if " 失败：" in said_one:
                break
        return "\n".join(told)

    def _app_one(self, run: Run, reg, a: dict, said: str) -> str:
        try:
            got = reg.run(str(a.get("action") or ""), a.get("args") or {}, said=said)
        except (ValueError, KeyError, TypeError) as e:
            return f"app_do 失败：{e}"
        run.offer = got.get("offer") or run.offer
        if got["card"] and got["card"].get("kind") != "settings":  # 给用户看的（聊天截图）：单独一张
            with self._lock:
                run.cards.append(got["card"])
                self.version += 1
            return got["say"]
        if got["card"]:
            with self._lock:
                last = next((c for c in reversed(run.cards) if c.get("kind") == "settings" and not c.get("undone")), None)
                if last is not None and run.cards[-1] is last:  # 同一次回答里接着改的：并进一张卡片，一起撤销
                    reg.merge(last["id"], got["card"]["id"])
                    last["rows"] = [*last["rows"], *got["card"]["rows"]]
                    last["undo"] = last["undo"] or got["card"]["undo"]
                    if last.get("title") != got["card"].get("title"):  # 一次改了几样不同的东西：标题说「改了这些」
                        last["title"] = "改了这些"
                        last["icon"] = last.get("icon") if last.get("icon") == got["card"].get("icon") else "gear"
                else:
                    run.cards.append(got["card"])
                self.version += 1
        return f"改了：{got['say']}" if got["card"] else got["say"]


def _against_put_off(c: Turn) -> str:
    """用户刚选了「先不发」、之后没再开口：发出去、建定时去发都是替他改主意，不做。"""
    said = c.task.put_off_said
    if c.d.tool != "app_do" or not said or not c.steers or c.steers[-1] != said:
        return ""
    actions = {str(x.get("action") or "") for x in (c.args, *(c.args.get("more") or [])) if isinstance(x, dict)}
    if not actions & {"review.send", "review.now", "schedule.add", "schedule.change", "schedule.resume"}:
        return ""
    return (f"app_do 没做：用户刚说了「{said}」，不能替他发，也不能建定时去发（他一开始说的时间不算同意）。"
            "finish 说一句留在审核里了，想发的时候说一声")


SHORT = 80  # 顺手写的回答比这短：只说了改好了，前面读到的多半没讲
ONLY_LOCATED = ("查 ", "找文件")  # 查软件里有哪些、找文件在哪：是为了改，不是用户要看的内容
ANSWER_REST = ("这一样改好了，还没交差：前面读过资料，用户问的、要你列的每一样都要在回答里讲到。"
               "现在用 finish 写全；他真的只要改这一样，就写一句")


@tool("app_query", "app_do")
def _do_app(rt, c: Turn) -> None:
    if (why := _against_put_off(c)):
        c.done.append(why)
        return
    said = rt._app_tool(c.run, c.d.tool, c.args, said=" ".join([c.run.text, *c.steers]))
    c.done.append(said)
    if (offer := c.run.offer) is not None:
        c.run.offer = None
        web_form.settle(rt, c, offer)
        return
    answer = str(c.args.get("answer") or "").strip() if c.d.tool == "app_do" else ""
    failed = " 失败：" in said or said.startswith("app_do 失败")
    if c.d.tool == "app_do" and not failed:  # 用户选的做法就是改软件里的这一项：照着做了，屏幕上没有步骤也算
        c.task.pick = None
    if c.d.tool == "app_do" and c.args.get("action") == "review.send" and not failed:
        # 确认发送只是排上，真发是另一件事：这里由程序交差，不让模型说成「发好了」（本地模型照样会说）
        later = re.search(r"，([^，]*再发)", said)
        answer = f"好，{later.group(1)}，发好了会另外告诉你。" if later else "交给我去发了，发好了会另外告诉你。"
        c.redo = planner.Decision(c.d.think, "finish", {"result": answer})
        return
    if c.d.tool == "app_do" and c.args.get("action") == "action.undo" and not c.args.get("more") and not failed:
        answer = answer and said  # 回答是撤之前写的，模型不知道撤到的是哪一处：照实际撤掉的说
    if not answer or failed:
        return
    if len(answer) < SHORT and any(planner.DATA_OPEN in x and not x.startswith(ONLY_LOCATED) for x in c.done[:-1]):
        c.done.append(ANSWER_REST)
        return
    # 改软件、顺手写好了回答：改成了就交差，省一问
    c.redo = planner.Decision(c.d.think, "finish", {"result": answer})
