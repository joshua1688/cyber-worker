"""写好了、被退回重做的那份回答（draft）：后来没改成（模型超时、出错、用户叫停）就交它，写明哪几处没核对。"""

from __future__ import annotations

from dataclasses import dataclass

from cyber_worker.engine import cite, touch_up
from cyber_worker.engine.shown import mask_phones


@dataclass(frozen=True)
class Draft:
    text: str  # 带出处编号的原样
    notes: tuple[str, ...]  # 哪几处没核对、没改成，写给用户看


def hand_draft(run) -> dict:
    """交出最后那份：对不上出处的句子就地注明，别的问题列在末尾。"""
    text = touch_up.repair(None, run.draft.text, run.sources, run.text, facts=run.facts).answer
    run.cites = cite.cites(text, run.sources)
    answer = mask_phones(cite.strip(text), run.text)
    if run.draft.notes:
        answer += "\n\n还有几处没来得及改：" + "；".join(run.draft.notes) + "。"
    return {"result": answer, "note": answer}
