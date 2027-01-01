"""答错了会出事的问题，交差前对着资料看有没有更严的说法没照着写（engine/source_conflicts）。"""
from __future__ import annotations

from cyber_worker.engine import cite
from cyber_worker.engine.source_conflicts import Conflict, note, told, warned


def _review(rt, run, st, answer: str) -> list[Conflict]:
    """同一份回答只问一次模型。不要紧的事不核对：多等几秒，退回的多半是小事。"""
    check = getattr(rt, "source_conflicts", None)
    if check is None or not getattr(run, "careful", False) or getattr(run, "urgent", None) or not run.sources.items:
        return []
    plain = cite.strip(answer)
    if st.conflicts is None or st.conflicts[0] != plain:
        st.conflicts = (plain, check("；".join([run.text, *st.steers]), plain, run.sources.items))
    return st.conflicts[1]


def sent_back(rt, run, st, answer: str) -> str | None:
    """资料里有更严的说法：退回一次。"""
    if not getattr(run, "careful", False) or "conflicts" in st.once:
        return None
    rows = _review(rt, run, st, answer)
    return told(rows) if rows and st.first("conflicts") else None


def add_note(rt, run, st, answer: str, marked: str = "") -> str:
    """退回过还是没提到的，程序写在最后。没退回过的不用再问一遍。marked：带出处编号的原样。"""
    if not getattr(run, "careful", False) or "conflicts" not in st.once:
        return answer
    rows = [c for c in _review(rt, run, st, answer) if not warned(c, marked)]
    return f"{answer.rstrip()}\n\n{note(rows)}" if rows else answer
