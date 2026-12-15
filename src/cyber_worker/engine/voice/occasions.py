"""场合（register）：同一个人在私聊、群聊、评论、发帖、朋友圈里写法不一样。

每个场合一份写法规格：写之前放进提示词（rules），写完按它决定拆不拆条、放不放错字（发出前加工），
查 AI 味时也按它放宽（发帖可以分段列点，私聊不行）。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Occasion:
    key: str
    name: str
    rules: str            # 写之前给模型的写法要求（一段话，不带例句：本地模型会照抄例句）
    split: bool = True    # 发出前拆成几条连着发
    typos: bool = True    # 发出前偶尔打错一处
    lists: bool = False   # 可以分点、列清单
    tags: bool = False    # 可以带 #话题
    max_chars: int = 0    # 正文最多几个字（0 = 按人格的话量）
    title: bool = False   # 有标题（小红书这类帖子）
    media: bool = False   # 可以配图、配视频（也可以只发图 / 视频不配字）


CHAT = Occasion("chat", "私聊", "像手机上随手回朋友：短句、口语，一句一个意思，想到哪说到哪；"
                "不客套、不总结对方的话、不铺垫，不每句都带表情。", lists=True)
GROUP = Occasion("group", "群聊", "像在群里插一句：比私聊更短，接着大家正聊的说，不@所有人、不长篇大论；"
                 "别人已经说过的不重复。", lists=True)
COMMENT = Occasion("comment", "评论", "像刷到内容顺手评论一句：说具体看到的那一点（一个细节、一句共鸣、一个问题），"
                   "一两句话，不夸「写得真好」这类放哪都行的话，不总结原文。", split=False, max_chars=60)
POST = Occasion("post", "发帖", "像自己发一条动态：从具体的事、看到的、想到的写起，有自己的看法和情绪；"
                "可以分段，不写成说明文，不用「总之」收尾。", split=False, typos=False, lists=True, tags=True,
                max_chars=1000, title=True, media=True)
MOMENTS = Occasion("moments", "朋友圈", "像发朋友圈配一句话：一两句，留白，可以只说心情或一个细节，"
                   "不解释照片里有什么，不写成广告；图或视频自己够说话时可以不配字。", split=False, typos=False,
                   max_chars=140, media=True)

ALL = {o.key: o for o in (CHAT, GROUP, COMMENT, POST, MOMENTS)}


WRITTEN = ("comment", "post", "moments")  # 不是回消息、是自己写的一条（评论、发帖、朋友圈）


def of(key: str) -> Occasion:
    return ALL.get(key, CHAT)
