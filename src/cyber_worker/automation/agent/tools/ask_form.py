"""ask_user 带 fields：模型自己拼的表单放给用户填，填好的内容写成一行行字交还给它。"""
from __future__ import annotations

from cyber_worker.automation.agent.notice_cards import Media, blocks_md
from cyber_worker.engine import form

AGAIN = 2  # 必填的没填齐，最多再问几次


def ask(rt, run, question: str, options: list[dict], fields: list[dict]) -> str | None:
    """返回交给模型的话；等太久没等到返回 None。"""
    shown = question
    for _ in range(AGAIN + 1):
        reply = rt._wait_answer(run, shown, options, fields=fields)
        if reply is None:
            return None
        got = form.read(reply, options, fields)
        fields = form.filled(fields, got.values)
        if got.other:  # 说了别的话：原话交给模型，填好的也带上
            return f"{got.other}{_told(fields) if got.values else ''}"
        if got.action:  # 点的不是第一个按钮
            return str(options[got.action]["title"])
        if not (short := form.missing(fields)):
            break
        shown = f"还差：{form.SEP.join(short)}。{question}"
    return f"{options[0]['title']}{_told(fields)}"


def in_words(question: str, fields: list[dict]) -> str:
    """聊天软件里没有开关、输入框：整张表写成字，照着回一行也行。"""
    shown = blocks_md([f["show"] for f in fields if "show" in f], [], Media(None, None))
    return "\n".join(x for x in (question, *shown, form.as_lines(fields)) if x)


def _told(fields: list[dict]) -> str:
    return "".join(f"\n{f['label']}：{form.KINDS[f['type']].show(f['value']) or '（没写）'}" for f in form.inputs(fields))
