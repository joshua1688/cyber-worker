"""AI 腔的特征（AI writing tells）：一眼看出是模型写的那些句式和用词。程序先按清单找，命中了才请模型改。

清单按人读出来的感觉分类，每类带一句改法（改写时告诉模型），只收中文聊天、评论、动态里常见的。
数字、链接、引号书名号里的原话不算（那是引用，不是它自己写的）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from cyber_worker.engine.voice.occasions import CHAT, Occasion


@dataclass(frozen=True)
class Tell:
    kind: str   # 哪一类毛病
    hit: str    # 原文里命中的那段
    fix: str    # 怎么改（给模型看）


@dataclass(frozen=True)
class _Rule:
    kind: str
    pattern: re.Pattern
    fix: str
    lists_ok: bool = False  # 能分点列清单的场合（发帖）不算


def _r(kind: str, pattern: str, fix: str, lists_ok: bool = False) -> _Rule:
    return _Rule(kind, re.compile(pattern), fix, lists_ok)


RULES = (
    _r("总结收尾", r"总之|总而言之|综上所述?|总的来说|简而言之|一句话总结",
       "删掉总结那句，说完就停"),
    _r("客服式收尾", r"希望(这些|以上|我的)?(回答|建议|内容)?(能|可以|会)?(对你|对您)?有(所)?帮助|"
       r"如果(你|您)?还有(什么|其他|任何)(问题|疑问|需要)|有(任何|什么)?(问题|需要)(随时|可以)(告诉|找|问)我|随时(告诉|找|问)我",
       "删掉，朋友之间不这么收尾"),
    _r("捧场开头", r"(这|这是)?(是)?(一个)?(非常|很|特别)?好的问题|好问题|问得好|(我)?(完全|非常|十分)?理解你的(感受|心情|想法)",
       "删掉开头的客套，直接说"),
    _r("过渡套话", r"值得一提的是|值得注意的是|需要注意的是|不得不说|毫无疑问|众所周知|首先.{0,40}其次|一方面.{0,40}另一方面",
       "去掉这个过渡，直接说那件事", lists_ok=True),
    _r("对仗句式", r"不仅.{1,20}(而且|更|还|也)|不是.{1,15}而是|与其.{1,15}不如",
       "拆成大白话，一句说一个意思"),
    _r("书面公文词", r"进行(了)?(一下|一次|沟通|交流|讨论|处理|调整)|赋能|抓手|闭环|助力|打造|全方位|深入了解|"
       r"提升.{0,4}体验|无缝|至关重要|不可或缺|显著|旨在|彰显|奠定",
       "换成口语里说的词"),
    _r("破折号", r"[^\s|—][^\S\n]*—+|—+[^\S\n]*[^\s|—]", "去掉破折号，用逗号或者分成两句"),  # 表格里单独一个「—」是「没有」，不算
    _r("分点列清单", r"(^|\n)\s*([1-9][.、)）]|[-*•·]\s|[①-⑨])|第[一二三][，,：:点]",
       "不分点，挑最要紧的一两句说", lists_ok=True),
    _r("让对方二选一", r"你是想.{1,24}还是(想)?|是想.{1,16}还是(单纯|只是|纯粹)",
       "别问对方要哪种，直接顺着对方的话接一句"),
    _r("不表态", r"(没有|没|没啥)标准答案|因人而异|每个人(的情况|心里)?都不一样",
       "直接说你自己怎么看"),
    _r("空泛的夸", r"这是你应得的|很棒的开始|为你感到(高兴|骄傲|开心)|你真的(很|非常)(棒|优秀)",
       "夸具体的那件事，或者只说一句恭喜"),
    _r("客套称呼", r"亲爱的|您好|尊敬的|宝子们|家人们", "去掉，就像熟人之间说话"),
    _r("说自己是 AI", r"作为(一个|一名)?(AI|人工智能|助手|语言模型)|我(只)?是(一个)?(AI|人工智能|语言模型)",
       "不提自己是什么，就当是人在说"),
)
# 帖子里的广告腔：单用一个像真人，叠起来就是模型写的软文
HYPE = re.compile(r"绝了|yyds|YYDS|惊艳|治愈|宝藏|天花板|闭眼(入|冲)|不踩雷|一口气看完|停不下来|意犹未尽|"
                  r"值得(冲|一看|一试|一去)|真的绝|会谢|氛围感|入口即化|肥而不腻|颜值(超)?高|氛围感拉满|拉满|狠狠|爱了爱了|直接封神|封神")
HYPE_MAX = 1
READER = re.compile(r"如果你.{0,20}(也|受够|喜欢|想|正在|可以|值得|不妨|试试|冲)|推荐给(所有|每一个|大家)|"
                    r"真心(安利|推荐)|强烈推荐|安利给|姐妹们|(真的)?可以冲|冲就完了|赶紧(去|冲)|适合(喜欢|想).{0,12}的(人|朋友)")
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
EMOJI_MAX = 2      # 一段话里 emoji 超过这么多算堆砌
BANG_SHARE = 0.6   # 一半以上的句子用感叹号结尾算太亢奋
_SENT = re.compile(r"[^。！？!?\n]+[。！？!?]?")
_QUOTED = re.compile(r"「[^」]*」|“[^”]*”|《[^》]*》|\"[^\"]*\"|https?://\S+")


def find(text: str, occasion: Occasion = CHAT) -> list[Tell]:
    """这段字里的 AI 腔。同一类只报一次（报第一处）。"""
    bare = _QUOTED.sub(lambda m: " " * len(m.group(0)), text)
    out = []
    for rule in RULES:
        if rule.lists_ok and occasion.lists:
            continue
        m = rule.pattern.search(bare)
        if m:
            out.append(Tell(rule.kind, text[m.start():m.end()].strip(), rule.fix))
    hype = list(dict.fromkeys(m.group(0) for m in HYPE.finditer(bare)))
    if len(hype) > HYPE_MAX:
        out.append(Tell("广告腔", "、".join(hype), "这些夸张词最多留一个，其余换成具体看到的、做了的、当时的感受"))
    m = READER.search(bare)
    if m:
        out.append(Tell("喊话读者", m.group(0), "不喊话、不推荐给谁，只说自己的事和感受"))
    emojis = EMOJI.findall(bare)
    if len(emojis) > EMOJI_MAX:
        out.append(Tell("表情堆砌", "".join(emojis), f"表情最多留 {EMOJI_MAX // 2 or 1} 个，放在最想表达情绪的地方"))
    sentences = [s for s in _SENT.findall(bare) if s.strip()]
    bangs = sum(s.rstrip().endswith(("！", "!")) for s in sentences)
    if len(sentences) >= 3 and bangs / len(sentences) >= BANG_SHARE:
        out.append(Tell("感叹号太多", "！", "大多数句子不用感叹号，最多留一个"))
    return out
