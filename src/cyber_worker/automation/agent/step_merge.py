"""连着做的几步（steps）动手前先整理：写法不对、意思明白的，换成对的那个动作。"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from cyber_worker.automation.agent.labels import DROPDOWN


def tidy(batch: Sequence[dict], seen: Mapping[str, str]) -> list[dict]:
    """点开下拉框再往里打字：下拉框打不了字，等于选写着这几个字的那一项。seen：编号 → 画面上的字。"""
    out: list[dict] = []
    for one in batch:
        last = out[-1] if out else {}
        target = str((last.get("args") or {}).get("target") or "")
        text = str((one.get("args") or {}).get("text") or "").strip()
        if one.get("tool") == "type" and text and last.get("tool") == "click" and seen.get(target, "").startswith(DROPDOWN):
            out[-1] = {"tool": "select_option", "args": {"target": target, "option": text}}
        else:
            out.append(one)
    return out
