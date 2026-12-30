"""run_agent：把活派给别的智能体（Claude Code、Codex……），聊天里一张任务卡跟着走，它的请示该问用户的问用户。"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.tools.see_image import MANY_SIDE, ONE_SIDE, fitted
from cyber_worker.engine import agent_brief, agent_policy, agent_steps, choice, planner, shell_risk
from cyber_worker.engine.ports.agents import AgentHost, AgentTurn, AgentUnavailable, FileChange, PermissionAsk, ToolStep

POLL = 0.2
STEPS_SHOWN = 4     # 卡片上最多列几步，前面的收起来
FILES_SHOWN = 30
FILES_TOLD = 12     # 告诉模型改了哪些文件，最多几个
ANSWER_MAX = 12_000
PLAN_STATE = {"completed": "done", "in_progress": "run", "pending": "todo"}
DANGER: list[dict] = [{"title": "删除", "detail": "删掉的不进回收站", "danger": True}, {"title": "算了", "detail": "不删，留着"}]
ALLOW: list[dict] = [{"title": "可以"}, {"title": "这件事里都可以", "detail": "同样的不再问"}, {"title": "不行"}]
_PLACE = re.compile(r"(?:在|到|去)?\s*(?<![\w.])~?/[^\s，。；]+\s*(?:这个文件夹|文件夹|目录)?(?:里面?|中|下)?的?\s*")
THINKING = "正在想下一步"
HEAD_MAX = 40
PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}  # 智能体都认得的图
RELAY = "跟用户只说它回答里有的，它没说到的用法、影响、结果不要自己推断。"
LEFT = "它还在干。用户刚说了话：先照用户说的办，还要它接着干，就再用 run_agent（不写 task）等它；不要它干了写 stop"


def shown_state(step: ToolStep) -> str:
    """打叉只给用户不让做的；命令返回非零（没搜到、少个程序）它自己会换办法，画成一道横线，不算没做成。"""
    return "failed" if step.refused else "skip" if step.state == "failed" else step.state


def rows_of(turn: AgentTurn) -> tuple[list[dict], int]:
    """卡片上的几步：它列了计划就用计划，没列就用它实际做的。返回（要画的, 前面收起几步）。"""
    if turn.plan:
        rows = [{"text": t[:agent_steps.TITLE_MAX], "state": PLAN_STATE.get(s, "todo")} for t, s in turn.plan]
        at = next((i for i, r in enumerate(rows) if r["state"] != "done"), len(rows))
        start = max(0, min(at - 1, len(rows) - STEPS_SHOWN))
        return rows[start:start + STEPS_SHOWN], start
    rows = []
    for s in turn.steps:
        words = agent_steps.words(s)
        if rows and rows[-1]["text"] == words:  # 同样的几步合成一行：有一个还在跑就是在跑
            rows[-1]["state"] = "run" if "run" in (rows[-1]["state"], s.state) else shown_state(s)
        else:
            rows.append({"text": words, "state": shown_state(s)})
    if turn.done():
        rows = [{**r, "state": "done" if r["state"] == "run" else r["state"]} for r in rows]
    else:  # 几条命令同时跑：还在跑的排最后，别收进「前面做了 N 步」里，看着像都做完了
        going = [r for r in rows if r["state"] == "run"]
        rows = [r for r in rows if r["state"] != "run"] + (going or [{"text": THINKING, "state": "run"}])
    return rows[-STEPS_SHOWN:], max(0, len(rows) - STEPS_SHOWN)


def file_row(c: FileChange, notes: dict[str, str]) -> dict:
    plain = {"new": "新文件", "removed": "删掉了", "edited": "改了内容"}[c.status]
    return {"path": c.path, "status": c.status, "added": c.added, "removed": c.removed,
            "lines": [list(x) for x in c.lines], "note": agent_brief.note_for(c.path, notes) or plain}


def headline(task: str) -> str:
    """派的什么活，一句话：交代的第一个小句，文件夹在卡片上另外写着，这里去掉。"""
    return re.split(r"[，。；;：:\n]", _PLACE.sub("", task).strip(), maxsplit=1)[0].strip()[:HEAD_MAX]


def diff_of(ask: PermissionAsk) -> list[dict]:
    """它想改的那几行，放在问题下面给用户看。"""
    return [{"path": path, "lines": [list(x) for x in c.lines],
             "cut": c.added + c.removed - sum(sign in "+-" for sign, _, _ in c.lines)}
            for path, c in ask.step.edits.items() if c.lines]


def passed_on(ask: PermissionAsk, reply: str) -> str:
    """用户没点选项、自己说了一句：原话交给它。"""
    step = agent_steps.words(ask.step)
    return (f"你刚才请示的那一步（{step}）先没做，用户的原话是：\n{reply}\n"
            "照他的意思接着干，原来交代的其他要求不变。他要是同意那一步，就再请示一次。")


class Card:
    """聊天里的任务卡（run.cards 里的一项），每次整张换新的。"""

    def __init__(self, rt, run, info, folder: Path) -> None:
        self.rt, self.run = rt, run
        self.began = time.time()
        self.data = {"kind": "agent", "id": f"a{len(run.cards) + 1}", "title": info.title, "icon": info.icon,
                     "folder": folder.name, "state": "run", "began": self.began, "secs": 0, "steps": [], "more": 0,
                     "files": [], "files_more": 0, "made": 0, "change": "", "term": "", "agent": info.key, "session": ""}
        with rt._lock:
            run.cards.append(self.data)

    def put(self, **values) -> None:
        with self.rt._lock:
            self.data.update(values, secs=round(time.time() - self.began))
        self.rt._touch()


def question_of(ask: PermissionAsk, why: str, title: str) -> str:
    step = ask.step
    names = "、".join(Path(p).name for p in (step.emptied or step.paths))
    if why == "remove":
        if step.command:
            return f"{title} 要执行这条会删东西的命令，可以吗？\n{shell_risk.removing(step.command)[:400]}"
        return f"{title} 要删掉 {names or '文件'}，可以吗？"
    if why == "outside":
        what = step.command[:400] if step.command else "、".join(step.paths)
        return f"{title} 要动这个文件夹以外的东西，可以吗？\n{what}"
    if why == "command":
        return f"{title} 要运行这条命令，可以吗？\n{step.command[:400] or step.title}"
    if why == "change":
        return f"{title} 要改 {names or '文件'}，可以吗？"
    return f"{title} 问你：{step.title or '选哪个？'}"


def decide(rt, run, turn: AgentTurn, ask: PermissionAsk, folder: Path, info, policy: str, card: Card, told: list[str]) -> None:
    """答它的一次请示：不用问的直接同意；要问的问用户。told 收下问答，之后告诉模型。"""
    def refuse() -> None:
        ask.step.refused = True
        turn.answer(no)

    def choose(kind: str) -> str | None:
        return next((o.id for o in ask.options if o.kind == kind), None)

    yes, no = choose("allow_once") or choose("allow_always"), choose("reject_once") or choose("reject_always")
    why = agent_policy.why_ask(ask, policy, folder)
    same = f"{why}:{ask.step.command or ask.step.title}"
    if not why or same in run.removal_ok or (why in ("command", "change") and f"{why}:*" in run.removal_ok):
        turn.answer(yes)
        return
    question = question_of(ask, why, info.title)
    if run.unattended:
        told.append(f"它想做「{question}」，用户不在，没同意")
        refuse()
        return
    options: list[dict] = DANGER if why == "remove" else [{"title": o.name} for o in ask.options] if why == "choose" else ALLOW
    if why in ("change", "outside") and (lines := diff_of(ask)):
        options = [{**options[0], "diff": lines}, *options[1:]]
    rows, more = rows_of(turn)
    card.put(state="wait", steps=rows, more=more)
    reply = rt._wait_answer(run, question, options)
    card.put(state="run")
    picked = choice.pick(reply, options) if reply is not None else None
    if reply is None:
        told.append(f"问了用户「{question}」，一直没等到回答，没同意它")
        refuse()
        return
    told.append(f"问了用户「{question}」，用户回答：{reply}")
    if picked is None:  # 说了怎么改：它得听到原话，不能只收到一个「不行」
        ask.step.refused = why != "choose"
        turn.redirect(passed_on(ask, reply))
    elif why == "choose":
        turn.answer(ask.options[picked].id)
    elif picked == 0 or (picked == 1 and why != "remove"):
        run.removal_ok.append(same)
        if picked == 1 and why in ("command", "change"):
            run.removal_ok.append(f"{why}:*")
        turn.answer(yes)
    else:
        run.turned_down = True
        refuse()


def follow(rt, run, turn: AgentTurn, folder: Path, info, card: Card, told: list[str]) -> bool:
    """跟着它干到完。用户中途说了话就先回去，返回 False。"""
    policy, seen, ticked = rt.agents.policy(info.key), -1, 0.0
    try:
        while not turn.done():
            rt._check()
            if (ask := turn.asking) is not None:
                decide(rt, run, turn, ask, folder, info, policy, card, told)
                continue
            if turn.version != seen or time.monotonic() - ticked > 1:
                seen, ticked = turn.version, time.monotonic()
                rows, more = rows_of(turn)
                card.put(steps=rows, more=more)
            if rt._unread(run):
                return False
            time.sleep(POLL)
    except BaseException:  # 用户按了停下、出错：它也停
        turn.cancel()
        card.put(state="stopped")
        raise
    return True


def wrap_up(turn: AgentTurn, card: Card) -> str:
    """干完了：卡片收尾，写给模型看的结果。"""
    change, every = turn.changes()
    files = [c for c in every if not c.generated]
    answer, notes = agent_brief.split(turn.text)
    rows, more = rows_of(turn)
    state = "stopped" if turn.stopped else "failed" if turn.error else "done"
    card.put(state=state, steps=rows, more=more, change=change, files=[file_row(c, notes) for c in files[:FILES_SHOWN]],
             files_more=max(0, len(files) - FILES_SHOWN), made=len(every) - len(files))
    words = {"new": "新文件", "removed": "删了", "edited": "改了"}
    listed = "、".join(f"{c.path}（{words[c.status]}，+{c.added} −{c.removed}）" for c in files[:FILES_TOLD])
    if len(files) > FILES_TOLD:
        listed += f" 等 {len(files)} 个"
    out = f"文件夹里实际变了的：{listed}" if files else "文件夹里没有文件变化"
    if len(every) > len(files):
        out += f"（另有 {len(every) - len(files)} 个跑测试之类顺带生成的文件，不用提）"
    if answer:
        out += f"。{RELAY}它的回答：\n{planner.as_data(answer[-ANSWER_MAX:])}"
    return out


def leave(host: AgentHost | None, run) -> None:
    """这件事收尾了：派出去还没干完的让它停，不留一个没人看着的在后台改文件。"""
    if host is None or run.agent_card is None:
        return
    info, _, card, _ = run.agent_card
    turn = host.current(info.key)
    if turn is not None and not turn.done():
        turn.cancel()
        card.put(state="stopped")


class AgentTools:
    """LiveRunner 的一部分：agents 由工作室接上（infra/agents/hub.AgentHub）。"""
    agents: AgentHost | None = None
    _begin: Callable[..., Any]
    _file_named: Callable[[str], str]

    def _run_agent(self, run, d) -> str:
        host, a = self.agents, d.args
        ready = host.ready() if host is not None else []
        info = next((x for x in ready if x.key == a.get("agent")), None)
        going = getattr(run, "agent_card", None)  # 这件事里派出去的：（智能体, 文件夹, 卡片, 问答）
        if info is None and not a.get("agent"):
            info = going[0] if going else next(iter(ready), None)
        if host is None or info is None:
            return "run_agent 失败：没有能派活的智能体，请用户去 设置 › 智能体 安装"
        turn = host.current(info.key)
        busy = turn if turn is not None and not turn.done() else None
        if a.get("stop"):
            if busy is None:
                return f"{info.title} 手上没有活"
            busy.cancel()
            if going:
                going[2].put(state="stopped")
            return f"让 {info.title} 停下了"
        if busy is not None and going is None:
            return f"run_agent 失败：{info.title} 正在干别的帮手派的活，等它干完，或者换一个智能体"
        if not a.get("task"):
            if busy is None or going is None:
                return "run_agent 失败：它手上没有活，要派活就写 task"
            self._begin(run, f"等 {info.title} 干完", d.think)
            _, folder, card, told = going
            turn = busy
        else:
            where = Path(a["folder"]) if a.get("folder") else going[1] if going else self._last_folder(host, info, a)
            if where is None:
                return "run_agent 失败：还不知道在哪个文件夹里干，写 folder；不知道就问用户"
            folder = where
            if busy is not None:  # 用户改了主意：先停下手上的，再说新的
                busy.cancel()
                self._settle(busy)
            self._begin(run, f"交给 {info.title}", headline(a["task"]))
            card, told = Card(self, run, info, folder), []
            try:
                folder.mkdir(exist_ok=True)
                images = self._pictures(a.get("images") or [])
                turn = host.start(info.key, folder, agent_brief.brief(a["task"]), bool(a.get("fresh")), images)
            except (AgentUnavailable, OSError) as e:
                card.put(state="failed")
                return f"run_agent 失败：{e}"
            card.put(term=turn.log_id, session=host.reopen_id(info.key))
            run.agent_card = (info, folder, card, told)
        if not follow(self, run, turn, folder, info, card, told):
            return LEFT
        head = f"{info.title} " + ("停下了" if turn.stopped else f"没做成：{turn.error}" if turn.error
                                   else f"干完了（{card.data['secs']} 秒）")
        asked = "".join(f"\n{x}" for x in told)
        return f"{head}。{wrap_up(turn, card)}{asked}"

    @staticmethod
    def _last_folder(host: AgentHost, info, a) -> Path | None:
        """新的一句话里接着上一件说：还是那个文件夹。"""
        return None if a.get("fresh") else host.last_folder(info.key)

    def _pictures(self, given: list[str]) -> list[bytes]:
        """要一起给它看的图：截图编号或本机路径。"""
        out = []
        for name in given:
            path = Path(self._file_named(name))
            if path.suffix.lower() not in PICTURES or not path.is_file():
                raise AgentUnavailable(f"没有「{name}」这张图：核对截图编号或路径，没有图就不写 images")
            out.append(fitted(path.read_bytes(), ONE_SIDE if len(given) == 1 else MANY_SIDE))
        return out

    @staticmethod
    def _settle(turn: AgentTurn, wait: float = 10.0) -> None:
        end = time.monotonic() + wait
        while not turn.done() and time.monotonic() < end:
            time.sleep(POLL)


@tool("run_agent")
def _do_run_agent(rt, c: Turn) -> None:
    c.done.append(rt._run_agent(c.run, c.d))
