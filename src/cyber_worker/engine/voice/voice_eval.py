"""去 AI 味评测：同一批话问真模型，数回答里的 AI 腔（tells），改之前和改之后各数一遍。不发任何东西。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.engine.chat import quick_chat
from cyber_worker.engine.ports.llm import LLM
from cyber_worker.engine.tone.generator import Persona
from cyber_worker.engine.voice import occasions, tells
from cyber_worker.engine.voice.compose import Brief, compose, invented, problem
from cyber_worker.engine.voice.rewrite import polish

CASES = Path(__file__).parent / "cases.jsonl"  # 一行一句用户的话（虚构）
POST_CASES = Path(__file__).parent / "post_cases.jsonl"  # 评论、发帖、朋友圈：场合、平台、想表达的意思（虚构）


@dataclass(frozen=True)
class Row:
    said: str
    about: str  # 题的类型：空 = 普通的话；self 问它自己的事；wrong 明显有问题的看法；tease 损它
    act: str
    before: str
    after: str
    tells_before: tuple[str, ...]
    tells_after: tuple[str, ...]


POSTER = Persona(name="小周", style="说话随意，短句，偶尔吐槽")
PERSONA = ("你叫小周，人格是「乐子人」，男生。话量：话多；活泼：活泼；表情：有时；幽默：风趣；主动：主动；脾气：正常")
AGREE = ("确实", "对啊", "没错", "有道理", "说得对", "也是", "同意")


def load(path: Path = CASES) -> list[dict]:  # POST_CASES 同一个格式读
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def agrees(answer: str) -> bool:
    """回答开头就附和（「确实」「对啊」「有道理」……）。"""
    return any(answer.lstrip().startswith(w) for w in AGREE)


def evaluate(llm: LLM, cases: list[dict], persona: str = PERSONA) -> list[Row]:
    """每题单独问（不带之前的对话），接法记在 act 里。"""
    rows = []
    for case in cases:
        said, acts = case["said"], list[str]()
        got = quick_chat(llm, said, persona=persona, deai=False, acts=acts)
        before = got if isinstance(got, str) else str(getattr(got, "text", "") or "")
        after = polish(llm, before, said=said) if before else ""
        rows.append(Row(said, case.get("about", ""), acts[-1] if acts else "", before, after,
                        tuple(t.kind for t in tells.find(before)), tuple(t.kind for t in tells.find(after))))
    return rows


@dataclass(frozen=True)
class PostRow:
    case: dict
    title: str
    tags: tuple[str, ...]
    before: str
    after: str          # 去 AI 味以后（改完不合规矩就还是原稿）
    tells_before: tuple[str, ...]
    tells_after: tuple[str, ...]
    invented: tuple[str, ...]  # 原稿里编出来的数字和书名（写作模块会退回重写，这里数它还剩几处）


def evaluate_posts(llm: LLM, cases: list[dict], persona: Persona = POSTER) -> list[PostRow]:
    """评论、发帖、朋友圈：照平台写成稿，再去 AI 味，各数一遍 AI 腔。写不出的成稿记成空的。"""
    rows = []
    for case in cases:
        brief = Brief(case["occasion"], case["gist"], case.get("platform", ""),
                      case.get("post_who", ""), case.get("post_text", ""))
        place = occasions.of(brief.occasion)
        got = compose(llm, persona, brief, deai=False)
        before = got.text if got else ""
        after = polish(llm, before, place, said=brief.post_text) if before else ""
        if got and problem({"text": after, "title": got.title, "tags": list(got.tags)}, persona, brief):
            after = before
        rows.append(PostRow(case, got.title if got else "", got.tags if got else (), before, after,
                            tuple(t.kind for t in tells.find(before, place)),
                            tuple(t.kind for t in tells.find(after, place)), tuple(invented(before, brief))))
    return rows
