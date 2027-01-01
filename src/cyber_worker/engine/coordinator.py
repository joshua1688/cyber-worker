"""总管（coordinator）：有帮手在干活时，用户新说的一句话怎么处理：自己直接回（answer，闲聊、常识）、交给某个帮手
（steer）、停掉某个（stop）、另派一个新帮手（dispatch）、拿不准就问用户（ask）、照做一条应用自己的命令（command：
「我自己来」「全屏看」，不打断帮手）。总管自己不动手操作电脑。

一看就清楚的情况在 automation/live.py 里用代码判断（帮手在问你问题、它还在想怎么回上一句），其余看意图，问模型。
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from pathlib import Path

from cyber_worker.engine import choice
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

PROMPT = Path(__file__).parent / "prompts" / "coordinator.md"
SHORT_MAX = 4
RECENT_MAX = 160  # 做完的事每句最多给这么多字：只用来看懂用户指的是什么
MAX_SECONDS = 45.0  # 别的帮手正占着模型、刚重启没缓存时 20 秒常常不够；超时就把新的事塞给了正在干别的的帮手
WAITING_SECONDS = 60.0  # 有帮手在等用户回答：判断错了会把一句新问题当成回答，多等一会儿也要判断出来


_REPLY = re.compile(r"(?:直接(?:做|弄|来)|就(?:行|好|这样)|你?看着(?:办|来|弄)|随便|都(?:行|可以|好)|可以|行|好的?|嗯+|对|是的?|"
                    r"不用了?|不要|算了|继续|没有|没了|不知道|不清楚|不确定|忘了|(?:按|照|听)你(?:说)?的(?:来|办)?|来吧?|做吧?|"
                    r"你|我|就|那|先|也|吧|了|呀|啊|呢|哦|ok)+", re.I)


def just_a_reply(words: str) -> bool:
    """只是应一声、让它看着办（「直接做就行」「随便」「不知道」）：单拿出来不是一件事，只能是在回它问的问题。"""
    return bool(_REPLY.fullmatch(re.sub(r"[\W_]+", "", words)))


@dataclass(frozen=True)
class Route:
    do: str  # answer / steer / stop / dispatch / ask
    worker: str = ""  # steer、stop：交给哪个帮手
    text: str = ""  # ask：问用户的那句
    kind: str = ""  # dispatch：派哪种帮手
    short: str = ""
    title: str = ""
    options: tuple = ()  # ask：让用户挑的几种做法（{title, detail}，最可能的在前）
    all: bool = False  # stop：用户要全停（每个帮手、排着队的都不做了）
    names: dict = field(default_factory=dict)  # 帮手编号 → 总管起的简称（名单里标着【没简称】的）
    action: str = ""  # command：哪条命令
    args: dict = field(default_factory=dict)


def route(llm: LLM, words: str, workers: list[dict], kinds: str, history: tuple = (),
          commands: tuple[tuple[str, str], ...] = ()) -> Route | None:
    """workers：[{"id", "title", "progress", "asking"?}]，正在干活的帮手；asking = 它在等你回答的问题。
    读不懂、选了不存在的帮手返回 None（调用方照旧交给眼前那个）。"""
    lines = "\n".join(f"- {w['id']}：{w['title']}" + (f"（{w['progress']}）" if w.get("progress") else "")
                      + (f"【要发的内容，还没发出去：{w['post']}】" if w.get("post") else "")
                      + (f"【在等用户回答：{w['asking']}】" if w.get("asking") else "")
                      + ("【没简称】" if w.get("unnamed") else "") for w in workers)
    waiting = [w for w in workers if w.get("asking")]
    asking = "".join(f"【{w['id']} 刚问用户】\n{w['asking']}\n\n" for w in waiting)  # 紧挨着用户这句：一眼看出是不是在回它
    recent = "\n".join(f"用户：{_clip(u)}\n助手：{_clip(a)}" for u, a in history[-3:] if u)
    menu = "\n".join(f"- {cid}：{title}" for cid, title in commands)
    user = (f"【正在干活的帮手】\n{lines}\n\n【帮手种类】\n{kinds}\n\n"
            + (f"【能直接照做的命令】\n{menu}\n\n" if menu else "")
            + (f"【已经做完的（最近的对话）】\n{recent}\n\n" if recent else "") + asking + f"【用户新说的】\n{words}")
    got = ask_json(llm, [Message("system", PROMPT.read_text(encoding="utf-8").strip()), Message("user", user)],
                   max_seconds=WAITING_SECONDS if waiting else MAX_SECONDS)
    if not got:
        return None
    ids = {w["id"] for w in workers}
    raw = got.get("names") if isinstance(got.get("names"), dict) else {}
    names = {k: str(v).strip()[:SHORT_MAX] for k, v in raw.items() if k in ids and str(v).strip()}
    picked = _pick(got, workers, words, {cid for cid, _ in commands})
    return replace(picked, names=names) if picked is not None else None


def _clip(text: str) -> str:
    line = " ".join(str(text).split())
    return line if len(line) <= RECENT_MAX else line[:RECENT_MAX] + "…"


def _pick(got: dict, workers: list[dict], words: str, commands: Collection[str] = ()) -> Route | None:
    do = str(got.get("do") or "")
    if do == "command":
        action = str(got.get("action") or "")
        args = got.get("args") if isinstance(got.get("args"), dict) else {}
        return Route(do, action=action, args=args) if action in commands else None
    ids = {w["id"] for w in workers}
    if do in ("steer", "stop"):
        worker = str(got.get("worker") or "")
        if do == "stop" and worker == "all" and workers:
            return Route(do, workers[0]["id"], all=True)
        return Route(do, worker) if worker in ids else None
    if do == "dispatch":
        short = str(got.get("short") or "").strip()[:SHORT_MAX]
        return Route(do, kind=str(got.get("kind") or ""), short=short, title=str(got.get("title") or words).strip())
    if do == "answer":
        return Route(do)
    if do == "ask":
        text = str(got.get("text") or "").strip()
        return Route(do, text=text, options=tuple(choice.clean_options(got.get("options")))) if text else None
    return None
