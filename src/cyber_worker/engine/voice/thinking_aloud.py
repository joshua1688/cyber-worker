"""交差的回答里夹着边写边改主意的话（thinking aloud）：「等等，这个应该是冲不是稳。我重新排」。

用户要的是改好以后的样子。引号里的话、代码不算。
"""
from __future__ import annotations

import re

_QUOTED = re.compile(r"「[^」]*」|“[^”]*”|\"[^\"\n]*\"|```.*?```|^\s*>.*$", re.S | re.M)
_ALOUD = re.compile(r"(?:^|[。！？…\n])[\s\-*•]*(?:等等|等一下|不对)[，,！!。…][^。\n]{0,60}"
                    r"|(?:让)?我(?:再)?重新(?:排|算|数|理|列|分)(?:一下|一遍|一次)?(?=[。：:，,！!\n]|$)")


def slips(answer: str) -> list[str]:
    """回答里自言自语的那几句。"""
    return [m[0].strip(" \n-*•。！？") for m in _ALOUD.finditer(_QUOTED.sub("", answer))]


def flaw(answer: str) -> tuple[str, str] | None:
    """（要模型改的话，没改成时告诉用户的话）；没有是 None。"""
    if not (found := slips(answer)):
        return None
    return (f"「{'」「'.join(found[:3])}」是你边写边改主意的话，不能留在回答里：按想清楚以后的结论把那一处改对"
            "（该挪的挪、该删的删），只留改好的样子", "")
