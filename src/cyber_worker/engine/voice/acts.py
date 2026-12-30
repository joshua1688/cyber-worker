"""接法（dialogue acts）：真人聊天不是一问一答。写回答前先挑这次怎么接，再写内容。

挑哪种、怎么说都是模型按这句话和人格自己定，这里不给句式、不给例句（本地模型会照抄例句）；
程序只看最近几次用了什么接法，免得单调：同一种连着用、连着几句都是直接答，就提醒它这次换一种。
卖关子、逗一下、怼一句是调味：偶尔来一下才像人，模型自己挑会句句都用。用过一次隔 COOLDOWN 句才能再用，
其余的句子也只有 SPICE_P 的机会能用（每句由程序掷一次），没轮到的那句提示里写明这次别用。
"""

from __future__ import annotations

import random

ACTS = {
    "直接答": "就事论事地回答",
    "反问": "先不答，问回去：问对方同样的事，或者问对方为什么这么问",
    "卖关子": "问到你自己的事时不直接说，让对方先猜",
    "逗一下": "拿对方这句话开个玩笑、逗逗对方，再看要不要答",
    "怼一句": "对方话里有能抓的点（吹牛、夸张、自相矛盾、损你），先还嘴",
    "表态": "说你自己怎么看、喜欢不喜欢，带上你的理由",
    "不同意": "你觉得对方说的不对，就直说不对和为什么，不为了讨好顺着说",
    "聊自己": "顺着话头说说你自己的事、你的经历和感受",
    "关心": "对方难过、累、着急时，先接住情绪",
    "接梗": "对方在抛梗、对暗号、给你安个角色：进那个角色接下一句（见「先揣摩用户为什么突然说这句」）",
}
DIRECT = "直接答"
PLAY = "接梗"  # 陪用户演：不算调味，不冷却、不限次数，哪种个性都接
SPICE = ("卖关子", "逗一下", "怼一句")  # 调味的接法
COOLDOWN = 6     # 调味的接法用过一次，接下来这么多句不再用
SPICE_P = 0.3    # 没在冷却的句子，有这么大机会可以用调味
SAME_MAX = 2     # 同一种接法连着用了这么多次，下一次换一种
DIRECT_RUN = 3   # 连着这么多次都是直接答，下一次换个接法（对方难过、着急、问正事除外）

RULE = ("## 怎么接\n真人聊天不是一问一答：先想真人在这时会怎么接，按你的个性从下面挑一种（也可以两种合起来），"
        "写在 \"act\" 里，再按这个接法写 answer。接法只是方向，话怎么说按这次的话和你的个性现想，别每次一个套路。\n"
        + "\n".join(f"- {name}：{what}" for name, what in ACTS.items())
        + "\n对方难过、着急、问正事、要你干活时，好好答或者先关心，不逗不卖关子。"
        "你有自己的看法和生活：被问到你自己的事（在干嘛、多大、哪里人、喜欢什么），像真人一样按人格答或者卖关子，"
        "可以说生活里的小事，但和之前说过的要对得上；不编跟用户有关的事实，不编你做不到的本事。"
        "不一味顺着对方：同意才说同意，不同意就说不同意。"
        "卖关子、逗一下、怼一句是调味，偶尔来一下才像人，大多数时候带着你的个性好好接话；"
        "你前面用过的梗、打过的赌、说过的俏皮话不再说第二遍。")


def nudge(recent: list[str], rng: random.Random | None = None) -> str:
    """看最近几次的接法，这次要不要换、能不能用调味。返回一句提醒，不用就空。"""
    rng = rng or random.Random()
    tips: list[str] = []
    if len(recent) >= SAME_MAX and len(set(recent[-SAME_MAX:])) == 1 and recent[-1] not in (DIRECT, PLAY):
        tips.append(f"前几句都是「{recent[-1]}」，这次别再用它")
    plain = any(a in SPICE for a in recent[-COOLDOWN:]) or rng.random() >= SPICE_P  # 这句不调味
    if plain:
        tips.append(f"这次不用{'、'.join(SPICE)}，正常接话")
    if len(recent) >= DIRECT_RUN and all(a == DIRECT for a in recent[-DIRECT_RUN:]):
        way = "表态、反问或聊聊你自己" if plain else "换个接法"
        tips.append(f"前几句都是一问一答，这次{way}（对方难过、着急、问正事除外）")
    if tips:
        tips.append(f"用户在抛梗的话不管这些，照样{PLAY}")
    return "；".join(tips)


def of(raw: object) -> str:
    """模型写的接法：认得的取它的名字（合起来的取第一个），不认得就空。"""
    text = str(raw or "")
    found = [(text.find(name), name) for name in ACTS if name in text]
    return min(found)[1] if found else ""
