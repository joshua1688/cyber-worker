"""卡住时换个思路：快要提醒模型去问用户之前，先开一个新对话问一次「换你会怎么做」（engine/second_opinion），
把回答当成这一步的提醒交回原来的对话，让它照着再试一次。一件事只问一次；勤奋最低档（试一次就问）不问。"""
from __future__ import annotations

from cyber_worker.automation.agent.state import Run, fallback_objective, retro
from cyber_worker.engine.ports.llm import LLMCancelled

STEP = "换个思路想想"
TRY_IT = "换个思路从头看了一遍（没带前面的想法）：{why}建议：{idea}。先照这个试一次；还不成再用 ask_user 问用户"
ASK_IT = "换个思路从头看了一遍（没带前面的想法）：{why}看来得问用户：{idea}。用 ask_user 问"


def second_opinion(rt, run: Run, done: list[str], seen: tuple) -> str:
    """问一次新对话，回写给模型的一句；没接、没问到回空（照原来的提醒走）。"""
    ask = getattr(rt, "rethink", None)
    if ask is None:
        return ""
    step = rt._begin(run, STEP, "试了几次都不成：不带前面的想法，从头再看一遍")
    goal = run.objective or fallback_objective(run.text)
    try:
        got = ask(goal, retro(run) or list(done), "\n".join(t for _, t in seen))
    except LLMCancelled:
        raise
    except Exception:  # noqa: BLE001 —— 没问到就照原来的提醒走，不耽误这件事
        got = None
    if got is None:
        step.think = "没想出别的办法"
        rt._touch()
        return ""
    why = f"{got.why.rstrip('。')}。" if got.why else ""
    step.think = f"{why}{got.idea}"
    rt._touch()
    return (ASK_IT if got.ask_user else TRY_IT).format(why=why, idea=got.idea.rstrip("。"))
