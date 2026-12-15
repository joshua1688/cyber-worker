"""审核时你点了「不像我」又没改字：猜是个性里哪一条不对、该往哪边调。

只给一票，攒够几票个性才动一格（页面上算）；读不懂模型的回答就当没结论。
"""

from __future__ import annotations

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

# 个性的几条（勤奋不管说话，不在这里），和人格页「个性」里一样：1–10 格，从低到高
ROWS = {
    "talk": ("话量", "话很少", "话很多"),
    "lively": ("活泼", "冷淡", "闹腾"),
    "emoji": ("表情", "不用表情符号", "狂用表情符号"),
    "humor": ("幽默", "一本正经", "爱抖机灵、玩梗"),
    "temper": ("脾气", "温顺听话", "反骨、爱顶嘴唱反调"),
}

PROMPT = """助手按下面的个性替用户写了一句话，用户看了说「不像我」，没有改。
判断最可能是哪一条个性不对、该往哪边调。只回一个 JSON：{"row": "talk|lively|emoji|humor|temper|quirk|none", "dir": 1 或 -1}
- dir 1 = 往右边调（更多、更活泼、更爱用表情、更爱开玩笑、脾气更冲），-1 = 往左边调
- quirk = 口头禅用得不对（dir 填 -1）
- 看不出来就填 none"""


def guess_off(llm: LLM, draft: str, style: dict) -> tuple[str, int] | None:
    """返回 (row, dir)；看不出来或者回答不对返回 None。"""
    lines = []
    for key, (name, low, high) in ROWS.items():
        v = style.get(key)
        if isinstance(v, int | float):
            lines.append(f"- {key} {name}：{int(v)} / 10（1 = {low}，10 = {high}）")
    quirks = [q for q in style.get("quirks") or [] if isinstance(q, str)]
    if quirks:
        lines.append("- quirk 口头禅：" + "、".join(f"「{q}」" for q in quirks[:5]))
    user = "个性：\n" + "\n".join(lines) + f"\n\n助手写的话：{draft}"
    raw = ask_json(llm, [Message("system", PROMPT), Message("user", user)], temperature=0)
    if not raw:
        return None
    row, d = raw.get("row"), raw.get("dir")
    if row not in (*ROWS, "quirk") or d not in (1, -1):
        return None
    return row, -1 if row == "quirk" else d
